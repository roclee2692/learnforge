"""LearnForge 3.1 Beta stage-5 evidence, artifact and timing primitives.

The module deliberately uses only the Python standard library and the existing
:mod:`learnforge.store` persistence helpers.  JSONL files are authoritative;
content blobs and exports are derived/addressed data, never bearer capability
tokens.  In particular, knowing a SHA-256 digest does not make an artifact
visible to another owner.

The public facade is :class:`EvidenceSystem`.  The smaller stores can also be
used independently: :class:`ArtifactStore`, :class:`EvidenceStore`,
:class:`GermanEvidence`, and :class:`TimingLedger`.
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import math
import re
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator

from .store import Data, LFError, append_jsonl, atomic_write_bytes, atomic_write_text, file_lock, read_jsonl

SCHEMA = "learnforge.beta.stage5.v1"
ARTIFACT_SCHEMA = "learnforge.beta.artifacts.v1"
EVIDENCE_SOURCES = (
    "learner_self_report",
    "external_comment",
    "model_suggestion",
    "deterministic_verification",
    "unknown",
)
PHASES = ("practice", "immediate_correction", "delayed_retest", "transfer")
TIMING_KINDS = ("research", "wait", "practice")
GERMAN_DIMENSIONS = ("spelling", "listening", "expression", "pronunciation")
MEDIA_MODES = ("playable_recording", "synthetic_only", "silent")
DEFAULT_MAX_ATTACHMENT = 16 * 1024 * 1024
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


# ---------------------------------------------------------------------------
# Errors and small validation helpers

class EvidenceError(LFError):
    """Actionable domain error with a stable Beta code and specific reason."""

    def __init__(self, reason: str, message: str, action: str, *, code: str = "invalid_input", **details):
        self.reason = reason
        self.code = code
        self.action = action
        self.details = details
        super().__init__(f"{message} {action}".strip())

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "reason": self.reason,
            "message": str(self),
            "action": self.action,
            "retryable": False,
            "details": copy.deepcopy(self.details),
        }


ArtifactError = EvidenceError
Stage5Error = EvidenceError


def _fail(reason: str, message: str, action: str, *, code: str = "invalid_input", **details):
    raise EvidenceError(reason, message, action, code=code, **details)


def _owner(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        _fail("invalid_owner", "Owner must be a non-empty string of at most 128 characters.",
              "Pass the explicit learner/owner ID.")
    return value.strip()


def _identifier(value: str, field: str = "id") -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        _fail("invalid_identifier", f"{field} must match {_ID.pattern}.",
              "Use 1-128 letters, digits, dot, underscore, colon or hyphen.", field=field)
    return value


def _canonical(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        _fail("invalid_json", f"Value is not finite JSON data: {exc}.",
              "Remove non-JSON objects, NaN and infinity.")


def _digest(value) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _datetime(value, field: str = "at") -> datetime:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            result = datetime.fromisoformat(text)
        except ValueError as exc:
            _fail("invalid_timestamp", f"{field} is not an RFC 3339 timestamp: {exc}.",
                  "Use an ISO/RFC 3339 timestamp with an explicit offset.", field=field)
    else:
        _fail("invalid_timestamp", f"{field} must be an RFC 3339 string or datetime.",
              "Supply a timezone-aware timestamp.", field=field)
    if result.tzinfo is None or result.utcoffset() is None:
        _fail("timezone_required", f"{field} has no timezone offset.",
              "Recover the timezone explicitly; a naive timestamp cannot prove elapsed time.", field=field)
    try:
        return result.astimezone(timezone.utc)
    except (OverflowError, ValueError) as exc:
        _fail("invalid_timestamp", f"{field} cannot be normalized to UTC: {exc}.",
              "Use a valid RFC 3339 timestamp.", field=field)


def _lenient_datetime(value) -> datetime | None:
    try:
        return _datetime(value)
    except EvidenceError:
        return None


def _iso(value) -> str:
    return _datetime(value).isoformat(timespec="microseconds")


def _source(value: str) -> str:
    aliases = {
        "self": "learner_self_report", "self_report": "learner_self_report",
        "learner": "learner_self_report", "learner_self_report": "learner_self_report",
        "comment": "external_comment", "external": "external_comment",
        "external_comment": "external_comment",
        "model": "model_suggestion", "suggestion": "model_suggestion",
        "model_suggestion": "model_suggestion",
        "deterministic": "deterministic_verification", "verified": "deterministic_verification",
        "verification": "deterministic_verification",
        "deterministic_verification": "deterministic_verification",
        "unknown": "unknown",
    }
    if not isinstance(value, str) or value not in aliases:
        _fail("unknown_evidence_source", f"Unknown evidence source {value!r}.",
              f"Choose one of {', '.join(EVIDENCE_SOURCES)}; unknown claims remain unverified.")
    return aliases[value]


def _score_correct(score, correct) -> tuple[float | None, bool | None]:
    if score is not None:
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1:
            _fail("invalid_score", "Score must be a finite number in [0, 1].",
                  "Submit a raw response or a verified normalized score.")
        score = float(score)
        if correct is None:
            correct = score >= 1.0
    if correct is not None and not isinstance(correct, bool):
        _fail("invalid_verdict", "correct must be a boolean or null.",
              "Do not encode an unknown verdict as true or false.")
    return score, correct


def _read_rows(path: Path, what: str) -> list[dict]:
    try:
        return read_jsonl(path)
    except (LFError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        _fail("corrupt_store", f"The {what} ledger is damaged or unreadable: {exc}.",
              "Preserve the file, run JSONL repair/quarantine, then rebuild the projection.",
              code="quarantined", path=str(path))


def _safe_id_ref(value) -> tuple[str, int | None]:
    if isinstance(value, dict):
        aid = value.get("artifact_id", value.get("id"))
        version = value.get("version")
    elif isinstance(value, str):
        aid, sep, ver = value.rpartition("@")
        if not sep:
            aid, version = value, None
        else:
            try:
                version = int(ver)
            except ValueError:
                _fail("invalid_artifact_reference", f"Bad artifact reference {value!r}.",
                      "Use artifact_id@positive_integer_version.")
    else:
        _fail("invalid_artifact_reference", "Artifact reference must be a string or object.",
              "Use {'artifact_id': ..., 'version': ...}.")
    _identifier(aid, "artifact_id")
    if version is not None and (isinstance(version, bool) or not isinstance(version, int) or version < 1):
        _fail("invalid_artifact_reference", "Artifact version must be a positive integer.",
              "Select an existing immutable version.")
    return aid, version


# ---------------------------------------------------------------------------
# Controlled time

class ControlledClock:
    """Thread-safe injectable UTC clock; advancing never changes stored offsets."""

    def __init__(self, start=None):
        self._lock = threading.RLock()
        self._now = _datetime(start or datetime.now(timezone.utc), "clock.start")

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def __call__(self) -> datetime:
        return self.now()

    def set(self, value) -> datetime:
        with self._lock:
            self._now = _datetime(value, "clock.set")
            return self._now

    def advance(self, delta: timedelta | None = None, **kwargs) -> datetime:
        if delta is not None and kwargs:
            _fail("invalid_clock_delta", "Pass either delta or timedelta keywords, not both.",
                  "For example: clock.advance(days=7).")
        if delta is None:
            try:
                delta = timedelta(**kwargs)
            except TypeError as exc:
                _fail("invalid_clock_delta", str(exc), "Use valid timedelta keyword arguments.")
        if not isinstance(delta, timedelta):
            _fail("invalid_clock_delta", "delta must be a timedelta.", "Use a real elapsed-time interval.")
        with self._lock:
            self._now += delta
            return self._now

    def isoformat(self) -> str:
        return _iso(self.now())


class _SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


def _clock_now(clock) -> datetime:
    if clock is None:
        return datetime.now(timezone.utc)
    value = clock.now() if hasattr(clock, "now") else clock()
    return _datetime(value, "clock.now")


def _data_root(value) -> tuple[Data, Path]:
    data = value if isinstance(value, Data) else Data(Path(value).expanduser().resolve())
    return data, Path(data.root).expanduser().resolve()


def _within(path: Path, roots: Iterable[Path]) -> bool:
    for root in roots:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            pass
    return False


# ---------------------------------------------------------------------------
# Owner-scoped immutable artifacts

class ArtifactStore:
    """Versioned text/file artifacts persisted as events and SHA-256 blobs.

    A blob may be shared physically by equal content from several owners.  It is
    readable only through an owner+artifact+version projection; there is no API
    which authorizes by digest alone.
    """

    def __init__(self, root, *, attachment_roots: Iterable[Path] | None = None,
                 max_attachment_bytes: int = DEFAULT_MAX_ATTACHMENT, clock=None):
        self.data, self.root = _data_root(root)
        if isinstance(max_attachment_bytes, bool) or not isinstance(max_attachment_bytes, int) or max_attachment_bytes < 1:
            _fail("invalid_size_limit", "max_attachment_bytes must be a positive integer.",
                  "Choose an explicit byte limit.")
        self.max_attachment_bytes = max_attachment_bytes
        self.clock = clock
        self.path = self.data.p("ledger", "beta31", "artifacts.jsonl")
        self.lock = self.data.p("ledger", "beta31", "artifacts.lock")
        self.blob_root = self.data.p("artifacts", "beta31", "blobs")
        roots = [self.root] if attachment_roots is None else [Path(p).expanduser().resolve() for p in attachment_roots]
        if self.root not in roots:
            roots.append(self.root)
        self.attachment_roots = tuple(roots)

    def _now(self) -> datetime:
        return _clock_now(self.clock)

    def _blob_path(self, digest: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
            _fail("corrupt_artifact", "Artifact has an invalid SHA-256 digest.",
                  "Quarantine and reimport the original attachment.", code="quarantined")
        return self.data.p("artifacts", "beta31", "blobs", digest[:2], digest)

    def _external_path(self, path, reason="out_of_scope_attachment") -> Path:
        try:
            resolved = Path(path).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            _fail("attachment_missing", f"Attachment cannot be resolved: {exc}.",
                  "Restore the local file or choose an existing attachment.", code="not_found")
        if "holdout" in resolved.parts or not _within(resolved, self.attachment_roots):
            _fail(reason, f"Path {resolved} is outside the owned repository/attachment roots.",
                  "Copy the file into an authorized attachment directory or explicitly configure that root.",
                  code="not_found" if reason == "out_of_scope_reference" else "invalid_input")
        return resolved

    def _load(self) -> list[dict]:
        return _read_rows(self.path, "artifact")

    def _state(self, rows: list[dict] | None = None) -> dict:
        state: dict[str, dict] = {}
        for event in self._load() if rows is None else rows:
            kind = event.get("event")
            record = event.get("record")
            if not isinstance(record, dict):
                _fail("corrupt_artifact", "Artifact event has no record object.",
                      "Quarantine the malformed event and reimport a validated bundle.", code="quarantined")
            aid = record.get("artifact_id")
            if not isinstance(aid, str):
                _fail("corrupt_artifact", "Artifact event has no artifact_id.",
                      "Repair the reference before rebuilding.", code="quarantined")
            entry = state.setdefault(aid, {"owner": record.get("owner"), "versions": {}, "withdrawn": None,
                                           "reviews": [], "references": []})
            if entry["owner"] != record.get("owner"):
                _fail("corrupt_artifact", f"Artifact {aid} changes owner in the event stream.",
                      "Quarantine the conflicting event; owner identity is immutable.", code="quarantined")
            if kind == "version":
                version = record.get("version")
                if version in entry["versions"]:
                    old = entry["versions"][version]
                    if _canonical(old) != _canonical(record):
                        _fail("duplicate_version", f"Artifact {aid} version {version} has conflicting records.",
                              "Choose the valid original and quarantine the duplicate.", code="conflict")
                entry["versions"][version] = copy.deepcopy(record)
            elif kind == "withdraw":
                entry["withdrawn"] = copy.deepcopy(record)
            elif kind == "review":
                entry["reviews"].append(copy.deepcopy(record))
            elif kind == "reference":
                entry["references"].append(copy.deepcopy(record))
            else:
                _fail("corrupt_artifact", f"Unknown artifact event {kind!r}.",
                      "Use a newer reader or quarantine the unsupported event.", code="quarantined")
        return state

    @staticmethod
    def _visible(state: dict, owner: str, artifact_id: str) -> dict:
        entry = state.get(artifact_id)
        if entry is None or entry.get("owner") != owner:
            _fail("artifact_not_found", f"Artifact {artifact_id!r} is not visible to this owner.",
                  "Check the ID/owner or explicitly create/import an owned artifact; a content hash grants no access.",
                  code="not_found")
        return entry

    @staticmethod
    def _withdrawn(entry: dict) -> None:
        if entry.get("withdrawn"):
            _fail("artifact_withdrawn", "The artifact has been withdrawn.",
                  "Create a new artifact; do not resurrect or replace historical versions.", code="conflict")

    def _write_blob(self, raw: bytes) -> tuple[str, Path]:
        if len(raw) > self.max_attachment_bytes:
            _fail("attachment_oversize", f"Attachment is {len(raw)} bytes; limit is {self.max_attachment_bytes}.",
                  "Reduce/compress the file or explicitly raise the configured limit.",
                  size=len(raw), limit=self.max_attachment_bytes)
        digest = _sha(raw)
        path = self._blob_path(digest)
        if path.exists():
            old = path.read_bytes()
            if _sha(old) != digest:
                _fail("corrupt_attachment", f"Existing blob {digest} fails its content check.",
                      "Quarantine the corrupt blob and restore the verified original.", code="quarantined")
            return digest, path
        atomic_write_bytes(path, raw)
        return digest, path

    def _read_source(self, path) -> tuple[bytes, str]:
        source = self._external_path(path)
        if not source.is_file():
            _fail("attachment_missing", f"Attachment {source} is not a regular file.",
                  "Choose a local regular file.", code="not_found")
        try:
            size = source.stat().st_size
            if size > self.max_attachment_bytes:
                _fail("attachment_oversize", f"Attachment is {size} bytes; limit is {self.max_attachment_bytes}.",
                      "Reduce/compress the file or explicitly raise the configured limit.", size=size,
                      limit=self.max_attachment_bytes)
            raw = source.read_bytes()
        except EvidenceError:
            raise
        except OSError as exc:
            _fail("attachment_missing", f"Attachment could not be read: {exc}.",
                  "Restore the file and retry.", code="not_found")
        if len(raw) != size:
            _fail("attachment_changed", "Attachment changed while it was being read.",
                  "Retry with a stable local file.", code="conflict")
        return raw, source.name

    def _normalize_references(self, owner: str, references, state: dict) -> list[dict]:
        if references is None:
            return []
        if not isinstance(references, (list, tuple)):
            _fail("invalid_artifact_reference", "references must be a list.",
                  "List explicit artifact_id/version references in the same owner scope.")
        result = []
        seen = set()
        for value in references:
            aid, version = _safe_id_ref(value)
            target = state.get(aid)
            if target is None or target.get("owner") != owner:
                _fail("out_of_scope_reference", f"Referenced artifact {aid!r} is outside owner {owner!r}'s scope.",
                      "Reference an owned visible version or remove the reference.", code="not_found")
            if target.get("withdrawn"):
                _fail("out_of_scope_reference", f"Referenced artifact {aid!r} is withdrawn.",
                      "Choose an active owned artifact.", code="conflict")
            if version is None:
                version = max(target["versions"])
            if version not in target["versions"]:
                _fail("reference_version_missing", f"Referenced artifact {aid!r} has no version {version}.",
                      "Read its current versions and repair the reference.", code="not_found")
            key = (aid, version)
            if key in seen:
                _fail("duplicate_reference", f"Reference {aid}@{version} occurs more than once.",
                      "Remove the duplicate reference.", code="conflict")
            seen.add(key)
            result.append({"artifact_id": aid, "version": version,
                           "version_id": target["versions"][version]["version_id"],
                           "sha256": target["versions"][version]["sha256"]})
        return result

    def _create(self, owner: str, *, raw: bytes, kind: str, title: str, name: str | None,
                mime_type: str | None, artifact_id: str | None, references, metadata, scope,
                request_id: str | None, client: str, at=None) -> dict:
        owner = _owner(owner)
        if kind not in ("text", "file"):
            _fail("invalid_artifact_kind", "Artifact kind must be text or file.", "Use create_text or create_file.")
        if metadata is not None and not isinstance(metadata, dict):
            _fail("invalid_metadata", "metadata must be a JSON object.", "Pass a dictionary.")
        if scope is not None and (not isinstance(scope, (list, tuple)) or not all(isinstance(x, str) and x for x in scope)):
            _fail("invalid_scope", "scope must be a list of non-empty strings.",
                  "Declare capability/concept scope explicitly.")
        if request_id is not None:
            _identifier(request_id, "request_id")
        _identifier(client, "client")
        aid = _identifier(artifact_id or _new_id("art"), "artifact_id")
        ts = _iso(at if at is not None else self._now())
        basis = {"owner": owner, "artifact_id": aid, "kind": kind, "title": str(title or ""),
                 "name": name, "mime_type": mime_type, "metadata": metadata or {}, "scope": list(scope or []),
                 "references_input": references, "content_sha256": _sha(raw),
                 "at": _iso(at) if at is not None else None}
        request_digest = _digest(basis)
        with file_lock(self.lock):
            rows = self._load()
            state = self._state(rows)
            if request_id is not None:
                for event in rows:
                    rec = event.get("record", {})
                    if (rec.get("owner") == owner and rec.get("client") == client and
                            rec.get("request_id") == request_id and rec.get("operation") == "create"):
                        if rec.get("request_digest") != request_digest:
                            _fail("request_conflict", "Artifact request ID was reused with different content.",
                                  "Read the original receipt or choose a new request ID.", code="conflict",
                                  original_digest=rec.get("request_digest"), request_digest=request_digest)
                        return {**copy.deepcopy(rec), "idempotent": True}
            if aid in state:
                _fail("duplicate_artifact", f"Artifact ID {aid!r} already exists.",
                      "Use a new ID, replace its content as a new version, or reimport with duplicate handling.",
                      code="conflict", artifact_id=aid)
            refs = self._normalize_references(owner, references, state)
            digest, _ = self._write_blob(raw)
            record = {
                "artifact_id": aid, "version": 1, "version_id": f"{aid}@1", "owner": owner,
                "kind": kind, "title": str(title or ""), "name": name,
                "mime_type": mime_type or ("text/plain; charset=utf-8" if kind == "text" else "application/octet-stream"),
                "sha256": digest, "size": len(raw), "created_at": ts, "supersedes": None,
                "status": "active", "metadata": copy.deepcopy(metadata or {}), "scope": list(scope or []),
                "client": client, "request_id": request_id, "request_digest": request_digest,
                "operation": "create",
            }
            append_jsonl(self.path, {"event": "version", "at": ts, "record": record})
            for ref in refs:
                rr = {"id": _new_id("ref"), "artifact_id": aid, "version": 1,
                      "version_id": record["version_id"], "owner": owner, "target": ref, "created_at": ts}
                append_jsonl(self.path, {"event": "reference", "at": ts, "record": rr})
            return copy.deepcopy(record)

    def create_text(self, owner: str, text: str, **kwargs) -> dict:
        if not isinstance(text, str):
            _fail("invalid_text", "Text artifact content must be a string.", "Pass UTF-8 text, not bytes.")
        fields = {k: kwargs.pop(k, None) for k in ("artifact_id", "references", "metadata", "scope", "request_id", "at")}
        title = kwargs.pop("title", "")
        mime_type = kwargs.pop("mime_type", "text/plain; charset=utf-8")
        client = kwargs.pop("client", "local")
        if kwargs:
            _fail("unknown_argument", f"Unknown create_text arguments: {', '.join(kwargs)}.",
                  "Use the documented artifact fields.")
        return self._create(owner, raw=text.encode("utf-8"), kind="text", title=title, name=None,
                            mime_type=mime_type, artifact_id=fields["artifact_id"], references=fields["references"],
                            metadata=fields["metadata"], scope=fields["scope"], request_id=fields["request_id"],
                            client=client, at=fields["at"])

    def create_file(self, owner: str, path, **kwargs) -> dict:
        raw, source_name = self._read_source(path)
        fields = {k: kwargs.pop(k, None) for k in ("artifact_id", "references", "metadata", "scope", "request_id", "at")}
        title = kwargs.pop("title", "")
        mime_type = kwargs.pop("mime_type", None)
        name = kwargs.pop("name", source_name)
        client = kwargs.pop("client", "local")
        if kwargs:
            _fail("unknown_argument", f"Unknown create_file arguments: {', '.join(kwargs)}.",
                  "Use the documented artifact fields.")
        return self._create(owner, raw=raw, kind="file", title=title, name=name, mime_type=mime_type,
                            artifact_id=fields["artifact_id"], references=fields["references"], metadata=fields["metadata"],
                            scope=fields["scope"], request_id=fields["request_id"], client=client, at=fields["at"])

    # Natural aliases used by integrations.
    add_text = create_text
    add_file = create_file

    def create(self, owner: str, *, text: str | None = None, path=None, **kwargs) -> dict:
        if (text is None) == (path is None):
            _fail("invalid_artifact_content", "Provide exactly one of text or path.",
                  "Use create_text or create_file for unambiguous content.")
        return self.create_text(owner, text, **kwargs) if text is not None else self.create_file(owner, path, **kwargs)

    def _replace(self, owner: str, artifact_id: str, *, raw: bytes, kind: str, title: str | None = None,
                 name: str | None = None, mime_type: str | None = None, expected_version: int | None = None,
                 references=None, metadata: dict | None = None, request_id: str | None = None,
                 client: str = "local", at=None) -> dict:
        owner, artifact_id = _owner(owner), _identifier(artifact_id, "artifact_id")
        _identifier(client, "client")
        if expected_version is not None and (isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 1):
            _fail("invalid_version", "expected_version must be a positive integer.", "Read the current version first.")
        if request_id is not None:
            _identifier(request_id, "request_id")
        ts = _iso(at if at is not None else self._now())
        basis = {"operation": "replace", "owner": owner, "artifact_id": artifact_id, "kind": kind,
                 "sha256": _sha(raw), "title": title, "name": name, "mime_type": mime_type,
                 "expected_version": expected_version, "references": references, "metadata": metadata,
                 "request_id": request_id, "client": client, "at": _iso(at) if at is not None else None}
        rdigest = _digest(basis)
        with file_lock(self.lock):
            rows = self._load()
            state = self._state(rows)
            if request_id is not None:
                for event in rows:
                    rec = event.get("record", {})
                    if (rec.get("owner") == owner and rec.get("client") == client and rec.get("request_id") == request_id
                            and rec.get("operation") == "replace"):
                        if rec.get("request_digest") != rdigest:
                            _fail("request_conflict", "Replacement request ID was reused with different content.",
                                  "Read current state and use a new request ID.", code="conflict")
                        return {**copy.deepcopy(rec), "idempotent": True}
            entry = self._visible(state, owner, artifact_id)
            self._withdrawn(entry)
            current_n = max(entry["versions"])
            if expected_version is not None and expected_version != current_n:
                _fail("stale_version", f"Expected version {expected_version}, current is {current_n}.",
                      "Preview the current version and explicitly replace that revision.", code="conflict",
                      expected=expected_version, current=current_n)
            current = entry["versions"][current_n]
            if kind != current["kind"]:
                _fail("artifact_kind_change", "Replacement cannot change text/file kind.",
                      "Create a new artifact for a different representation.", code="conflict")
            n = current_n + 1
            refs_input = references if references is not None else [r["target"] for r in entry["references"]
                                                                       if r.get("version") == current_n]
            refs = self._normalize_references(owner, refs_input, state)
            digest, _ = self._write_blob(raw)
            record = {
                "artifact_id": artifact_id, "version": n, "version_id": f"{artifact_id}@{n}", "owner": owner,
                "kind": kind, "title": current["title"] if title is None else str(title),
                "name": current.get("name") if name is None else name,
                "mime_type": current.get("mime_type") if mime_type is None else mime_type,
                "sha256": digest, "size": len(raw), "created_at": ts, "supersedes": current["version_id"],
                "status": "active", "metadata": copy.deepcopy(current.get("metadata", {}) if metadata is None else metadata),
                "scope": list(current.get("scope", [])), "client": client, "request_id": request_id,
                "request_digest": rdigest, "operation": "replace",
            }
            append_jsonl(self.path, {"event": "version", "at": ts, "record": record})
            for ref in refs:
                rr = {"id": _new_id("ref"), "artifact_id": artifact_id, "version": n,
                      "version_id": record["version_id"], "owner": owner, "target": ref, "created_at": ts}
                append_jsonl(self.path, {"event": "reference", "at": ts, "record": rr})
            return copy.deepcopy(record)

    def replace_text(self, owner: str, artifact_id: str, text: str, **kwargs) -> dict:
        if not isinstance(text, str):
            _fail("invalid_text", "Replacement text must be a string.", "Pass UTF-8 text.")
        return self._replace(owner, artifact_id, raw=text.encode("utf-8"), kind="text", **kwargs)

    def replace_file(self, owner: str, artifact_id: str, path, **kwargs) -> dict:
        raw, source_name = self._read_source(path)
        kwargs.setdefault("name", source_name)
        return self._replace(owner, artifact_id, raw=raw, kind="file", **kwargs)

    def replace(self, owner: str, artifact_id: str, *, text: str | None = None, path=None, **kwargs) -> dict:
        if (text is None) == (path is None):
            _fail("invalid_artifact_content", "Provide exactly one of text or path.", "Choose one replacement payload.")
        return (self.replace_text(owner, artifact_id, text, **kwargs) if text is not None
                else self.replace_file(owner, artifact_id, path, **kwargs))

    def get_version(self, owner: str, artifact_id: str, version: int) -> dict:
        owner, artifact_id = _owner(owner), _identifier(artifact_id, "artifact_id")
        entry = self._visible(self._state(), owner, artifact_id)
        if isinstance(version, bool) or not isinstance(version, int) or version not in entry["versions"]:
            _fail("artifact_version_missing", f"Artifact {artifact_id!r} has no visible version {version}.",
                  "List versions and select an existing immutable version.", code="not_found")
        record = copy.deepcopy(entry["versions"][version])
        if entry.get("withdrawn"):
            record["status"] = "withdrawn"
            record["withdrawn_at"] = entry["withdrawn"].get("created_at")
        record["reviews"] = [copy.deepcopy(r) for r in entry["reviews"]
                             if r.get("artifact_id") == artifact_id and r.get("version") == version]
        record["references"] = [copy.deepcopy(r["target"]) for r in entry["references"]
                                if r.get("artifact_id") == artifact_id and r.get("version") == version]
        return record

    def get(self, owner: str, artifact_id: str, version: int | None = None) -> dict:
        if version is not None:
            return self.get_version(owner, artifact_id, version)
        owner, artifact_id = _owner(owner), _identifier(artifact_id, "artifact_id")
        entry = self._visible(self._state(), owner, artifact_id)
        return self.get_version(owner, artifact_id, max(entry["versions"]))

    def versions(self, owner: str, artifact_id: str) -> list[dict]:
        owner, artifact_id = _owner(owner), _identifier(artifact_id, "artifact_id")
        entry = self._visible(self._state(), owner, artifact_id)
        return [self.get_version(owner, artifact_id, n) for n in sorted(entry["versions"])]

    list_versions = versions

    def list(self, owner: str, *, include_withdrawn: bool = True) -> list[dict]:
        owner = _owner(owner)
        state = self._state()
        result = []
        for aid, entry in state.items():
            if entry.get("owner") != owner or (entry.get("withdrawn") and not include_withdrawn):
                continue
            result.append(self.get_version(owner, aid, max(entry["versions"])))
        return sorted(result, key=lambda r: (r["created_at"], r["artifact_id"]))

    def _content(self, owner: str, artifact_id: str, version: int | None) -> tuple[dict, bytes]:
        record = self.get(owner, artifact_id, version)
        path = self._blob_path(record["sha256"])
        if not path.is_file():
            _fail("attachment_missing", f"Stored attachment {record['sha256']} is missing.",
                  "Restore it from a verified export/reimport; the artifact remains unpreviewable.", code="not_found",
                  artifact_id=artifact_id, version=record["version"], sha256=record["sha256"])
        try:
            raw = path.read_bytes()
        except OSError as exc:
            _fail("attachment_missing", f"Stored attachment cannot be read: {exc}.",
                  "Restore a readable verified attachment.", code="not_found")
        if len(raw) != record["size"] or _sha(raw) != record["sha256"]:
            _fail("corrupt_attachment", f"Attachment {record['sha256']} fails size or SHA-256 verification.",
                  "Quarantine the blob and restore the original; do not treat its preview as evidence.", code="quarantined",
                  artifact_id=artifact_id, version=record["version"])
        return record, raw

    def read_bytes(self, owner: str, artifact_id: str, version: int | None = None) -> bytes:
        return self._content(owner, artifact_id, version)[1]

    read = read_bytes

    def preview(self, owner: str, artifact_id: str, version: int | None = None, *, max_chars: int = 2000) -> dict:
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 0:
            _fail("invalid_preview_limit", "max_chars must be a non-negative integer.", "Choose a preview character limit.")
        record, raw = self._content(owner, artifact_id, version)
        out = {k: copy.deepcopy(v) for k, v in record.items()}
        if record["kind"] == "text":
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                _fail("corrupt_attachment", f"Text artifact is not valid UTF-8: {exc}.",
                      "Restore the original UTF-8 text artifact.", code="quarantined")
            out.update(text=text[:max_chars], truncated=len(text) > max_chars, preview_kind="text")
        else:
            out.update(preview_kind="uninterpreted_file", media_decoded=False,
                       note="Bytes verified only; no image/audio/content analysis was performed.")
        return out

    def review(self, owner: str, artifact_id: str, version: int, *, source="external_comment",
               comment: str = "", verdict=None, review_id: str | None = None, at=None, details=None) -> dict:
        owner, artifact_id = _owner(owner), _identifier(artifact_id, "artifact_id")
        source = _source(source)
        if not isinstance(comment, str):
            _fail("invalid_review", "Review comment must be text.", "Supply an explicit evidence comment.")
        if verdict is not None and not isinstance(verdict, bool):
            _fail("invalid_review", "Review verdict must be boolean or null.", "Do not invent a review verdict.")
        rid = _identifier(review_id or _new_id("review"), "review_id")
        ts = _iso(at if at is not None else self._now())
        with file_lock(self.lock):
            state = self._state()
            entry = self._visible(state, owner, artifact_id)
            if version not in entry["versions"]:
                _fail("artifact_version_missing", "Cannot review a missing version.", "Select an immutable existing version.",
                      code="not_found")
            if any(r.get("id") == rid for r in entry["reviews"]):
                _fail("duplicate_review", f"Review {rid!r} already exists.",
                      "Read the existing review; never move it to a replacement version.", code="conflict")
            target = entry["versions"][version]
            rec = {"id": rid, "artifact_id": artifact_id, "version": version,
                   "version_id": target["version_id"], "artifact_sha256": target["sha256"], "owner": owner,
                   "source": source, "comment": comment, "verdict": verdict,
                   "details": copy.deepcopy(details or {}), "created_at": ts}
            append_jsonl(self.path, {"event": "review", "at": ts, "record": rec})
            return copy.deepcopy(rec)

    add_review = review

    def reviews(self, owner: str, artifact_id: str, version: int | None = None) -> list[dict]:
        record = self.get(owner, artifact_id, version)
        return record["reviews"] if version is not None else [
            copy.deepcopy(r) for n in self.versions(owner, artifact_id) for r in n["reviews"]]

    def reference(self, owner: str, source_artifact: str, target, *, source_version: int | None = None,
                  reference_id: str | None = None, at=None) -> dict:
        owner = _owner(owner)
        source_artifact = _identifier(source_artifact, "source_artifact")
        rid = _identifier(reference_id or _new_id("ref"), "reference_id")
        ts = _iso(at if at is not None else self._now())
        with file_lock(self.lock):
            state = self._state()
            entry = self._visible(state, owner, source_artifact)
            self._withdrawn(entry)
            sv = source_version if source_version is not None else max(entry["versions"])
            if sv not in entry["versions"]:
                _fail("artifact_version_missing", "Source version does not exist.", "Select an existing source version.",
                      code="not_found")
            refs = self._normalize_references(owner, [target], state)
            existing = entry["references"]
            if any(r.get("id") == rid for r in existing):
                _fail("duplicate_reference", f"Reference ID {rid!r} already exists.", "Choose a new reference ID.",
                      code="conflict")
            if any(r.get("version") == sv and r.get("target", {}).get("artifact_id") == refs[0]["artifact_id"]
                   and r.get("target", {}).get("version") == refs[0]["version"] for r in existing):
                _fail("duplicate_reference", "This exact versioned reference already exists.",
                      "Reuse the existing reference rather than appending it twice.", code="conflict")
            rec = {"id": rid, "artifact_id": source_artifact, "version": sv,
                   "version_id": entry["versions"][sv]["version_id"], "owner": owner,
                   "target": refs[0], "created_at": ts}
            append_jsonl(self.path, {"event": "reference", "at": ts, "record": rec})
            return copy.deepcopy(rec)

    add_reference = reference

    def withdraw(self, owner: str, artifact_id: str, *, reason: str = "", at=None) -> dict:
        owner, artifact_id = _owner(owner), _identifier(artifact_id, "artifact_id")
        ts = _iso(at if at is not None else self._now())
        with file_lock(self.lock):
            state = self._state()
            entry = self._visible(state, owner, artifact_id)
            if entry.get("withdrawn"):
                return {**copy.deepcopy(entry["withdrawn"]), "idempotent": True}
            rec = {"artifact_id": artifact_id, "version": max(entry["versions"]), "owner": owner,
                   "reason": str(reason or ""), "created_at": ts}
            append_jsonl(self.path, {"event": "withdraw", "at": ts, "record": rec})
            return copy.deepcopy(rec)

    def _export_closure(self, state: dict, owner: str, artifact_ids) -> set[str]:
        if artifact_ids is None:
            selected = {aid for aid, e in state.items() if e.get("owner") == owner}
        else:
            if isinstance(artifact_ids, str):
                artifact_ids = [artifact_ids]
            selected = set()
            for aid in artifact_ids:
                aid = _identifier(aid, "artifact_id")
                self._visible(state, owner, aid)
                selected.add(aid)
        closure = set(selected)
        todo = list(selected)
        while todo:
            aid = todo.pop()
            for ref in state[aid]["references"]:
                target = ref["target"]["artifact_id"]
                target_entry = state.get(target)
                if target_entry is None or target_entry.get("owner") != owner:
                    _fail("out_of_scope_reference", "Export encountered an out-of-scope reference.",
                          "Repair the reference before export.", code="not_found")
                if target not in closure:
                    closure.add(target)
                    todo.append(target)
        return closure

    def export(self, owner: str, artifact_ids=None, path=None, *, include_reviews: bool = True) -> dict:
        owner = _owner(owner)
        state = self._state()
        closure = self._export_closure(state, owner, artifact_ids)
        artifacts, withdrawals, references, reviews = [], [], [], []
        blobs: dict[str, bytes] = {}
        for aid in sorted(closure):
            entry = state[aid]
            for n in sorted(entry["versions"]):
                rec = copy.deepcopy(entry["versions"][n])
                # Request IDs are local idempotency state, not exported authority.
                rec.pop("request_id", None)
                rec.pop("request_digest", None)
                artifacts.append(rec)
                _, raw = self._content(owner, aid, n)
                old = blobs.get(rec["sha256"])
                if old is not None and old != raw:
                    _fail("corrupt_attachment", "Two exported blobs disagree for one digest.",
                          "Quarantine the corrupt content before export.", code="quarantined")
                blobs[rec["sha256"]] = raw
            if entry["withdrawn"]:
                withdrawals.append(copy.deepcopy(entry["withdrawn"]))
            references.extend(copy.deepcopy(r) for r in entry["references"] if r["artifact_id"] in closure)
            if include_reviews:
                reviews.extend(copy.deepcopy(r) for r in entry["reviews"] if r["artifact_id"] in closure)
        attachments = [{"sha256": digest, "size": len(raw), "base64": base64.b64encode(raw).decode("ascii")}
                       for digest, raw in sorted(blobs.items())]
        bundle = {"schema": ARTIFACT_SCHEMA, "owner": owner, "artifacts": artifacts,
                  "withdrawals": withdrawals, "references": references, "reviews": reviews,
                  "attachments": attachments}
        bundle["manifest_sha256"] = _digest({k: v for k, v in bundle.items() if k != "manifest_sha256"})
        if path is not None:
            candidate = Path(path).expanduser()
            try:
                parent = candidate.parent.resolve(strict=True)
            except OSError as exc:
                _fail("out_of_scope_export", f"Export parent cannot be resolved: {exc}.",
                      "Choose an existing directory inside an authorized root.")
            destination = parent / candidate.name
            if "holdout" in destination.parts or not _within(destination, self.attachment_roots):
                _fail("out_of_scope_export", "Export path is outside owned repository/attachment roots.",
                      "Choose a file inside the selected repository or an authorized attachment root.")
            atomic_write_text(destination, json.dumps(bundle, ensure_ascii=False, sort_keys=True) + "\n")
        return bundle

    def export_bundle(self, owner: str, path, artifact_ids=None, *, include_reviews: bool = True) -> dict:
        """Export and atomically create/replace a bundle inside an allowed root."""
        return self.export(owner, artifact_ids, path=path, include_reviews=include_reviews)

    def reimport(self, bundle, *, owner: str | None = None, on_duplicate: str = "skip") -> dict:
        if isinstance(bundle, (str, Path)):
            source = self._external_path(bundle)
            try:
                bundle = json.loads(source.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                _fail("corrupt_bundle", f"Artifact bundle is unreadable: {exc}.",
                      "Restore a valid JSON export before importing.", code="quarantined")
        if not isinstance(bundle, dict) or bundle.get("schema") != ARTIFACT_SCHEMA:
            _fail("corrupt_bundle", "Bundle schema is missing or unsupported.",
                  "Use a learnforge.beta.artifacts.v1 export; do not re-label foreign content.", code="quarantined")
        bundle_owner = _owner(bundle.get("owner"))
        if owner is not None and _owner(owner) != bundle_owner:
            _fail("out_of_scope_reference", "Reimport cannot silently transfer an artifact to another owner.",
                  "Import as the exported owner, or create a separate explicitly owned artifact.", code="not_found")
        if on_duplicate not in ("skip", "error"):
            _fail("invalid_duplicate_policy", "on_duplicate must be skip or error.", "Choose an explicit duplicate policy.")
        expected_manifest = bundle.get("manifest_sha256")
        actual_manifest = _digest({k: v for k, v in bundle.items() if k != "manifest_sha256"})
        if expected_manifest != actual_manifest:
            _fail("corrupt_bundle", "Bundle manifest digest does not match its contents.",
                  "Do not import; restore an untampered export.", code="quarantined",
                  expected=expected_manifest, actual=actual_manifest)
        for key in ("artifacts", "withdrawals", "references", "reviews", "attachments"):
            if not isinstance(bundle.get(key), list):
                _fail("corrupt_bundle", f"Bundle field {key} must be a list.", "Restore a complete valid export.",
                      code="quarantined")
        # Decode and verify every blob before writing any event or new blob.
        decoded: dict[str, bytes] = {}
        for att in bundle["attachments"]:
            if not isinstance(att, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(att.get("sha256", ""))):
                _fail("corrupt_attachment", "Bundle attachment has an invalid digest.",
                      "Re-export the original with SHA-256 metadata.", code="quarantined")
            digest = att["sha256"]
            if digest in decoded:
                _fail("duplicate_attachment", f"Attachment {digest} occurs twice in the bundle.",
                      "Remove duplicate attachment entries and verify the manifest.", code="conflict")
            try:
                raw = base64.b64decode(att.get("base64", ""), validate=True)
            except (binascii.Error, ValueError) as exc:
                _fail("corrupt_attachment", f"Attachment {digest} is not valid base64: {exc}.",
                      "Restore the original attachment bytes.", code="quarantined")
            if len(raw) > self.max_attachment_bytes:
                _fail("attachment_oversize", f"Imported attachment is {len(raw)} bytes; limit is {self.max_attachment_bytes}.",
                      "Reduce the attachment or explicitly raise the import limit.", size=len(raw),
                      limit=self.max_attachment_bytes)
            if att.get("size") != len(raw) or _sha(raw) != digest:
                _fail("corrupt_attachment", f"Imported attachment {digest} fails size/hash verification.",
                      "Do not import; restore verified original bytes.", code="quarantined")
            decoded[digest] = raw
        seen_artifacts = set()
        versions_by_artifact: dict[str, list[dict]] = defaultdict(list)
        for rec in bundle["artifacts"]:
            if not isinstance(rec, dict):
                _fail("corrupt_bundle", "Artifact entry is not an object.", "Restore a valid export.", code="quarantined")
            aid, version = rec.get("artifact_id"), rec.get("version")
            _identifier(aid, "artifact_id")
            if rec.get("owner") != bundle_owner or rec.get("kind") not in ("text", "file"):
                _fail("out_of_scope_reference", "Bundle contains an owner/kind mismatch.",
                      "Import only the original owner's validated artifacts.", code="not_found")
            key = (aid, version)
            if type(version) is not int or version < 1:
                _fail("corrupt_bundle", f"Artifact {aid!r} has a non-positive/non-integer version.",
                      "Restore sequential positive integer versions.", code="quarantined")
            if key in seen_artifacts:
                _fail("duplicate_artifact", f"Bundle repeats {aid}@{version}.",
                      "Remove the duplicate and recalculate the export manifest.", code="conflict")
            seen_artifacts.add(key)
            if rec.get("version_id") != f"{aid}@{version}" or type(rec.get("size")) is not int or rec["size"] < 0:
                _fail("corrupt_bundle", f"Artifact {aid}@{version} has inconsistent version metadata.",
                      "Restore a valid immutable version record.", code="quarantined")
            digest = rec.get("sha256")
            if digest not in decoded:
                # A digest is not a bearer capability.  Even if another owner's
                # equal blob occupies the content-addressed path, an import
                # without bytes cannot create a new owner-visible link.
                _fail("attachment_missing", f"Artifact {aid}@{version} is missing attachment {digest}.",
                      "Include verified attachment bytes; an existing hash alone grants no access.", code="not_found")
            if len(decoded[digest]) != rec["size"]:
                _fail("corrupt_attachment", f"Artifact {aid}@{version} size does not match its attachment.",
                      "Restore matching immutable metadata and bytes.", code="quarantined")
            versions_by_artifact[aid].append(rec)
        for aid, versions in versions_by_artifact.items():
            numbers = sorted(v["version"] for v in versions)
            if numbers != list(range(1, len(numbers) + 1)):
                _fail("corrupt_bundle", f"Artifact {aid} versions are not a complete sequence from 1.",
                      "Export all immutable versions before import.", code="quarantined")
        # Every reference must point into this import or an already visible owned artifact.
        with file_lock(self.lock):
            state = self._state()
            for coll in ("references", "reviews", "withdrawals"):
                seen_records = set()
                seen_targets = set()
                for rec in bundle[coll]:
                    if not isinstance(rec, dict) or rec.get("owner") != bundle_owner or rec.get("artifact_id") not in versions_by_artifact:
                        _fail("out_of_scope_reference", f"Bundle {coll} entry has an invalid owner/source scope.",
                              "Export the complete owner-scoped dependency closure.", code="not_found")
                    unique = ((rec.get("artifact_id"), rec.get("id")) if coll != "withdrawals"
                              else (rec.get("artifact_id"), "withdrawal"))
                    if unique in seen_records:
                        _fail("duplicate_" + ("review" if coll == "reviews" else "reference" if coll == "references" else "withdrawal"),
                              f"Bundle contains a duplicate {coll} entry.",
                              "Remove duplicate events and recalculate the manifest.", code="conflict")
                    seen_records.add(unique)
                    if coll == "references":
                        target = rec.get("target") or {}
                        target_key = (rec.get("artifact_id"), rec.get("version"), target.get("artifact_id"), target.get("version"))
                        if target_key in seen_targets:
                            _fail("duplicate_reference", "Bundle repeats a versioned reference target.",
                                  "Remove the duplicate reference before import.", code="conflict")
                        seen_targets.add(target_key)
            for ref in bundle["references"]:
                target = ref.get("target")
                aid, version = _safe_id_ref(target)
                target_rec = next((r for r in versions_by_artifact.get(aid, []) if r["version"] == version), None)
                if target_rec is None:
                    target_entry = state.get(aid)
                    if target_entry is None or target_entry.get("owner") != bundle_owner or version not in target_entry["versions"]:
                        _fail("out_of_scope_reference", f"Reference target {aid}@{version} is outside the import scope.",
                              "Include the target artifact/version in the export or restore it first.", code="not_found")
                    target_rec = target_entry["versions"][version]
                if target.get("sha256") != target_rec.get("sha256") or target.get("version_id") != target_rec.get("version_id"):
                    _fail("out_of_scope_reference", "Reference target identity/hash does not match its version.",
                          "Repair the reference from the actual immutable target.", code="conflict")
            # Review targets must remain pinned to the exact exported version and bytes.
            artifacts_by_key = {(r["artifact_id"], r["version"]): r for r in bundle["artifacts"]}
            for review in bundle["reviews"]:
                key = (review.get("artifact_id"), review.get("version"))
                target = artifacts_by_key.get(key)
                if target is None or review.get("artifact_sha256") != target.get("sha256") or review.get("version_id") != target.get("version_id"):
                    _fail("corrupt_bundle", "A review is not bound to its exported artifact version.",
                          "Do not move historical reviews to replacement versions.", code="quarantined")
            conflicts = []
            for aid, versions in versions_by_artifact.items():
                if aid in state:
                    if state[aid].get("owner") != bundle_owner:
                        _fail("duplicate_artifact", f"Artifact ID {aid} already belongs to another owner.",
                              "Choose a new explicitly owned artifact ID; shared content does not share access.", code="conflict")
                    for rec in versions:
                        old = state[aid]["versions"].get(rec["version"])
                        if old is None or _canonical({k: v for k, v in old.items() if k not in ("request_id", "request_digest")}) != _canonical({k: v for k, v in rec.items() if k not in ("request_id", "request_digest")}):
                            _fail("duplicate_artifact", f"Artifact {aid}@{rec['version']} conflicts with an existing version.",
                                  "Keep both histories distinct; do not overwrite an immutable version.", code="conflict")
                        conflicts.append(f"{aid}@{rec['version']}")
            if conflicts and on_duplicate == "error":
                _fail("duplicate_artifact", "Bundle contains already imported versions.",
                      "Use on_duplicate='skip' for idempotent reimport or import into an empty repository.",
                      code="conflict", duplicates=conflicts)
            if len(conflicts) == len(bundle["artifacts"]):
                return {"schema": ARTIFACT_SCHEMA, "owner": bundle_owner, "imported": [], "duplicates": conflicts,
                        "idempotent": True}
            if conflicts:
                _fail("duplicate_artifact", "Bundle only partially matches existing artifact history.",
                      "Use a clean destination or resolve the duplicate/conflicting versions first.", code="conflict",
                      duplicates=conflicts)
            for digest, raw in decoded.items():
                self._write_blob(raw)
            ts = _iso(self._now())
            imported = []
            for coll, event_kind in (("artifacts", "version"), ("withdrawals", "withdraw"),
                                     ("references", "reference"), ("reviews", "review")):
                for original in bundle[coll]:
                    rec = copy.deepcopy(original)
                    append_jsonl(self.path, {"event": event_kind, "at": rec.get("created_at", ts), "record": rec})
                    if coll == "artifacts":
                        imported.append(rec["version_id"])
            return {"schema": ARTIFACT_SCHEMA, "owner": bundle_owner, "imported": imported,
                    "duplicates": [], "idempotent": False}

    import_bundle = reimport

    def timeline(self, owner: str) -> list[dict]:
        owner = _owner(owner)
        return [{"at": e.get("at"), "domain": "artifact", "event": e.get("event"),
                 "artifact_id": e.get("record", {}).get("artifact_id"),
                 "version": e.get("record", {}).get("version"), "owner": owner}
                for e in self._load() if e.get("record", {}).get("owner") == owner]


# ---------------------------------------------------------------------------
# Evidence, task gating, photography and German

class EvidenceStore:
    """Append-only task/evidence timeline with conservative independence gates."""

    def __init__(self, root, *, clock=None, artifact_store: ArtifactStore | None = None,
                 retest_delay: timedelta = timedelta(days=7), retest_window: timedelta = timedelta(days=2)):
        self.data, self.root = _data_root(root)
        self.clock = clock
        self.artifacts = artifact_store
        self.retest_delay = retest_delay
        self.retest_window = retest_window
        self.path = self.data.p("ledger", "beta31", "evidence.jsonl")
        self.lock = self.data.p("ledger", "beta31", "evidence.lock")

    def _now(self) -> datetime:
        return _clock_now(self.clock)

    def _load(self) -> list[dict]:
        return _read_rows(self.path, "evidence")

    def _tasks(self, rows=None) -> dict[tuple[str, str], dict]:
        tasks = {}
        for event in self._load() if rows is None else rows:
            rec = event.get("record")
            if not isinstance(rec, dict):
                continue
            key = (rec.get("owner"), rec.get("task_id"))
            if event.get("event") == "task_registered":
                tasks[key] = copy.deepcopy(rec)
            elif event.get("event") == "task_withdrawn" and key in tasks:
                tasks[key]["withdrawn"] = copy.deepcopy(rec)
        return tasks

    def register_task(self, owner: str, task_id: str, capability: str, *, phase: str = "practice",
                      not_before=None, due_at=None, independent: bool = False, unfamiliar: bool = False,
                      series_id: str | None = None, artifact_ref=None, metadata=None, at=None) -> dict:
        owner, task_id = _owner(owner), _identifier(task_id, "task_id")
        if not isinstance(capability, str) or not capability.strip():
            _fail("invalid_capability", "capability must be a non-empty string.", "Name the skill being evidenced.")
        if phase not in PHASES:
            _fail("invalid_evidence_phase", f"phase must be one of {PHASES}.", "Choose the actual assessment phase.")
        created = _datetime(at if at is not None else self._now(), "created_at")
        if phase == "delayed_retest" and not_before is None:
            not_before = created + self.retest_delay
        if phase == "delayed_retest" and due_at is None and not_before is not None:
            due_at = _datetime(not_before, "not_before") + self.retest_window
        nb = _iso(not_before) if not_before is not None else None
        due = _iso(due_at) if due_at is not None else None
        if nb and due and _datetime(due) < _datetime(nb):
            _fail("invalid_schedule", "due_at is before not_before.", "Repair the retest window before registration.")
        if not isinstance(independent, bool) or not isinstance(unfamiliar, bool):
            _fail("invalid_independence", "independent and unfamiliar must be explicit booleans.",
                  "Do not infer independence or unfamiliarity from a successful answer.")
        ref = self._validate_artifact_ref(owner, artifact_ref) if artifact_ref is not None else None
        rec = {"id": _new_id("task"), "owner": owner, "task_id": task_id, "capability": capability.strip(),
               "phase": phase, "created_at": _iso(created), "not_before": nb, "due_at": due,
               "independent": independent, "unfamiliar": unfamiliar, "series_id": series_id or capability.strip(),
               "artifact_ref": ref, "metadata": copy.deepcopy(metadata or {}), "status": "active"}
        rec["request_digest"] = _digest({k: v for k, v in rec.items() if k not in ("id", "created_at")})
        with file_lock(self.lock):
            tasks = self._tasks()
            old = tasks.get((owner, task_id))
            if old:
                if old.get("request_digest") != rec["request_digest"]:
                    _fail("duplicate_task", f"Task {task_id!r} already exists with different registration.",
                          "Read the existing task or choose a new task ID.", code="conflict")
                return {**copy.deepcopy(old), "idempotent": True}
            append_jsonl(self.path, {"event": "task_registered", "at": rec["created_at"], "record": rec})
            return copy.deepcopy(rec)

    create_task = register_task
    schedule_task = register_task

    def immediate_correction(self, owner: str, task_id: str, capability: str, **kwargs) -> dict:
        kwargs["phase"] = "immediate_correction"
        return self.register_task(owner, task_id, capability, **kwargs)

    def delayed_retest(self, owner: str, task_id: str, capability: str, **kwargs) -> dict:
        kwargs["phase"] = "delayed_retest"
        kwargs.setdefault("independent", True)
        return self.register_task(owner, task_id, capability, **kwargs)

    def unfamiliar_transfer(self, owner: str, task_id: str, capability: str, **kwargs) -> dict:
        kwargs["phase"] = "transfer"
        kwargs.setdefault("independent", True)
        kwargs.setdefault("unfamiliar", True)
        return self.register_task(owner, task_id, capability, **kwargs)

    def withdraw_task(self, owner: str, task_id: str, *, reason: str = "", at=None) -> dict:
        owner, task_id = _owner(owner), _identifier(task_id, "task_id")
        ts = _iso(at if at is not None else self._now())
        with file_lock(self.lock):
            task = self._tasks().get((owner, task_id))
            if task is None:
                _fail("task_not_found", f"Task {task_id!r} is not visible.", "Check owner and task ID.", code="not_found")
            if task.get("withdrawn"):
                return {**copy.deepcopy(task["withdrawn"]), "idempotent": True}
            rec = {"id": _new_id("withdrawal"), "owner": owner, "task_id": task_id, "created_at": ts,
                   "reason": str(reason or "")}
            append_jsonl(self.path, {"event": "task_withdrawn", "at": ts, "record": rec})
            return copy.deepcopy(rec)

    def _validate_artifact_ref(self, owner: str, value) -> dict:
        if self.artifacts is None:
            _fail("artifact_scope_unavailable", "No ArtifactStore is attached for reference validation.",
                  "Attach an ArtifactStore or omit artifact_ref; never accept an unchecked reference.",
                  code="out_of_scope_reference")
        aid, version = _safe_id_ref(value)
        rec = self.artifacts.get(owner, aid, version)
        if rec.get("status") == "withdrawn":
            _fail("out_of_scope_reference", "A withdrawn artifact cannot support new evidence.",
                  "Create a new active artifact and reference its immutable version.", code="conflict")
        return {"artifact_id": aid, "version": rec["version"], "version_id": rec["version_id"],
                "sha256": rec["sha256"]}

    def submit(self, owner: str, task_id: str, submission_id: str, *,
               source="deterministic_verification", correct=None, score=None, answer=None,
               hints_used: int = 0, at=None, client="local", details=None, early_practice: bool = False,
               timezone_recovered: bool = False, artifact_ref=None) -> dict:
        owner, task_id = _owner(owner), _identifier(task_id, "task_id")
        submission_id, client = _identifier(submission_id, "submission_id"), _identifier(client, "client")
        source = _source(source)
        score, correct = _score_correct(score, correct)
        if source == "deterministic_verification" and correct is None:
            _fail("missing_verdict", "Deterministic verification needs correct or score.",
                  "Provide the actual verifier outcome; unknown remains unknown.")
        if isinstance(hints_used, bool) or not isinstance(hints_used, int) or not 0 <= hints_used <= 100:
            _fail("invalid_hints", "hints_used must be an integer from 0 to 100.", "Record hints actually used.")
        if not isinstance(early_practice, bool) or not isinstance(timezone_recovered, bool):
            _fail("invalid_recovery_flag", "early_practice and timezone_recovered must be booleans.",
                  "Use explicit recovery metadata, never a success assertion.")
        observed = _iso(at if at is not None else self._now())
        ref = self._validate_artifact_ref(owner, artifact_ref) if artifact_ref is not None else None
        base = {"owner": owner, "task_id": task_id, "submission_id": submission_id, "source": source,
                "correct": correct, "score": score, "answer": answer, "hints_used": hints_used,
                "observed_at": observed, "client": client, "details": details or {},
                "early_practice_declared": early_practice, "timezone_recovered": timezone_recovered,
                "artifact_ref": ref}
        rdigest = _digest({**base, "observed_at": observed if at is not None else None})
        with file_lock(self.lock):
            rows = self._load()
            tasks = self._tasks(rows)
            task = tasks.get((owner, task_id))
            submissions = [e["record"] for e in rows if e.get("event") == "submission" and isinstance(e.get("record"), dict)]
            old = next((r for r in submissions if r.get("owner") == owner and r.get("task_id") == task_id
                        and r.get("submission_id") == submission_id), None)
            if old is not None:
                if old.get("request_digest") != rdigest:
                    _fail("duplicate_submission", "Submission ID was reused with different canonical content.",
                          "Read the original receipt or choose a new submission ID; do not count another attempt.",
                          code="conflict", original_digest=old.get("request_digest"), request_digest=rdigest)
                return {**copy.deepcopy(old), "idempotent": True}
            if task is None:
                _fail("task_not_found", f"Task {task_id!r} is not visible.", "Register the task before submitting.",
                      code="not_found")
            if task.get("withdrawn"):
                _fail("task_withdrawn", "A withdrawn task cannot produce new evidence.",
                      "Preserve historical facts and schedule a new task if appropriate.", code="conflict")
            reasons: list[str] = []
            when = _datetime(observed)
            created = _lenient_datetime(task.get("created_at"))
            nb = _lenient_datetime(task.get("not_before"))
            due = _lenient_datetime(task.get("due_at"))
            early = early_practice or bool(nb and when < nb)
            if created is None or (task.get("not_before") and nb is None) or (task.get("due_at") and due is None):
                reasons.append("unknown_timing")
            if created and when < created:
                reasons.append("backdated")
            if early:
                reasons.append("early_practice")
            if due and when > due:
                reasons.append("overdue")
            if hints_used:
                reasons.append("hints_used")
            if timezone_recovered:
                reasons.append("timezone_recovered_untrusted")
            if source != "deterministic_verification":
                reasons.append("not_deterministic_verification")
            if correct is not True:
                reasons.append("not_successful")
            if task["phase"] == "delayed_retest" and not task.get("independent"):
                reasons.append("not_independent")
            if task["phase"] == "transfer":
                if not task.get("independent"):
                    reasons.append("not_independent")
                if not task.get("unfamiliar"):
                    reasons.append("unfamiliarity_not_established")
            # Earlier practice interrupts a delayed retest's independence.
            # Transfer is different: ordinary prior learning is expected, while
            # the new item must still be explicitly unfamiliar and independent.
            if task["phase"] in ("delayed_retest", "transfer"):
                if task["phase"] == "delayed_retest":
                    prior_practice = [r for r in submissions if r.get("owner") == owner
                                      and r.get("task_id") != task_id and r.get("phase") == "practice"
                                      and r.get("series_id") == task.get("series_id")
                                      and (_lenient_datetime(r.get("observed_at")) or datetime.max.replace(tzinfo=timezone.utc)) <= when]
                    if prior_practice:
                        reasons.append("intervening_practice")
                if any(r.get("task_id") == task_id and "early_practice" in r.get("assessment", {}).get("reasons", [])
                       for r in submissions):
                    if "early_practice" not in reasons:
                        reasons.append("early_practice")
            # Preserve order while deduplicating reasons.
            reasons = list(dict.fromkeys(reasons))
            immediate_ok = task["phase"] in ("practice", "immediate_correction")
            retention_phase = task["phase"] in ("delayed_retest", "transfer")
            unassisted = not reasons
            rec = dict(base)
            rec.update({"id": _new_id("evidence"), "phase": task["phase"], "capability": task["capability"],
                        "series_id": task["series_id"], "request_digest": rdigest,
                        "assessment": {
                            "unassisted_success": unassisted,
                            "credit_eligible": bool(unassisted and retention_phase),
                            "supports": [task["phase"]] if unassisted else [],
                            "attended": True,
                            "timing_known": "unknown_timing" not in reasons,
                            "reasons": reasons,
                            "denominator": "unique_deterministic_submissions_with_known_time",
                            "immediate_only": immediate_ok,
                        }})
            append_jsonl(self.path, {"event": "submission", "at": observed, "record": rec},
                         idempotency_key=f"{_sha(str(self.root).encode())}:{owner}:{client}:submission:{task_id}:{submission_id}")
            return copy.deepcopy(rec)

    record_submission = submit

    def record_fact(self, owner: str, *, source="unknown", capability: str = "unknown", fact=None,
                    at=None, event="observation", domain="generic", request_id: str | None = None,
                    client="local") -> dict:
        """Record a standalone claim/fact without turning it into verification."""
        owner = _owner(owner)
        source = _source(source)
        if not isinstance(fact, dict):
            _fail("invalid_fact", "fact must be a JSON object.", "Record observed fields explicitly.")
        _identifier(client, "client")
        if request_id is not None:
            _identifier(request_id, "request_id")
        ts = _iso(at if at is not None else self._now())
        rec = {"id": _new_id("fact"), "owner": owner, "source": source, "capability": capability,
               "fact": copy.deepcopy(fact), "domain": domain, "created_at": ts, "client": client,
               "request_id": request_id, "operation": event}
        rec["request_digest"] = _digest({k: v for k, v in rec.items() if k not in ("id", "created_at", "request_digest")})
        with file_lock(self.lock):
            if request_id is not None:
                for e in self._load():
                    old = e.get("record", {})
                    if (e.get("event") == event and old.get("owner") == owner and old.get("client") == client
                            and old.get("request_id") == request_id):
                        if old.get("request_digest") != rec["request_digest"]:
                            _fail("request_conflict", "Fact request ID was reused with different content.",
                                  "Read the original fact or use a new request ID.", code="conflict")
                        return {**copy.deepcopy(old), "idempotent": True}
            append_jsonl(self.path, {"event": event, "at": ts, "record": rec})
            return copy.deepcopy(rec)

    record = record_fact

    def task_fact(self, owner: str, task_id: str, *, at=None) -> dict:
        owner, task_id = _owner(owner), _identifier(task_id, "task_id")
        rows = self._load()
        task = self._tasks(rows).get((owner, task_id))
        if task is None:
            _fail("task_not_found", "Task is not visible.", "Check owner and task ID.", code="not_found")
        submissions = [e["record"] for e in rows if e.get("event") == "submission"
                       and e.get("record", {}).get("owner") == owner and e.get("record", {}).get("task_id") == task_id]
        now = _datetime(at if at is not None else self._now())
        if task.get("withdrawn"):
            fact = "withdrawn"
        elif any(_lenient_datetime(r.get("observed_at")) is None for r in submissions):
            fact = "unknown"
        elif submissions:
            fact = "attended"
        else:
            nb, due = _lenient_datetime(task.get("not_before")), _lenient_datetime(task.get("due_at"))
            if (task.get("not_before") and nb is None) or (task.get("due_at") and due is None):
                fact = "unknown"
            elif due and now > due:
                fact = "not_attended"
            elif nb and now < nb:
                fact = "not_due"
            elif task.get("not_before") is None and task.get("due_at") is None and task["phase"] in ("delayed_retest", "transfer"):
                fact = "unknown"
            else:
                fact = "scheduled"
        return {"owner": owner, "task_id": task_id, "capability": task["capability"], "phase": task["phase"],
                "fact": fact, "score": None, "unassisted_success": None if fact != "attended" else any(
                    r.get("assessment", {}).get("unassisted_success") for r in submissions),
                "reason": "No attendance is not a failure; not-due/unknown are not zero scores."}

    def timeline(self, owner: str, *, capability: str | None = None, include_facts: bool = True, at=None) -> list[dict]:
        owner = _owner(owner)
        rows = self._load()
        out = []
        tasks = self._tasks(rows)
        for event in rows:
            rec = event.get("record", {})
            if rec.get("owner") != owner:
                continue
            if capability is not None and rec.get("capability") != capability and rec.get("fact", {}).get("capability") != capability:
                # Photography/German records store capability inside fact.
                if rec.get("capability") != capability:
                    continue
            out.append({"at": event.get("at"), "domain": rec.get("domain", "evidence"),
                        "event": event.get("event"), "record": copy.deepcopy(rec)})
        if include_facts:
            now = at if at is not None else self._now()
            for (task_owner, task_id), task in tasks.items():
                if task_owner == owner and (capability is None or task.get("capability") == capability):
                    fact = self.task_fact(owner, task_id, at=now)
                    out.append({"at": _iso(now), "domain": "evidence", "event": "task_fact", "record": fact})
        out.sort(key=lambda e: (_lenient_datetime(e.get("at")) or datetime.max.replace(tzinfo=timezone.utc),
                                str(e.get("event")), str(e.get("record", {}).get("id", ""))))
        return out

    def summary(self, owner: str, *, capability: str | None = None, at=None) -> dict:
        owner = _owner(owner)
        now = _datetime(at if at is not None else self._now())
        rows = self._load()
        tasks = self._tasks(rows)
        submissions = [e["record"] for e in rows if e.get("event") == "submission"
                       and e.get("record", {}).get("owner") == owner
                       and (capability is None or e["record"].get("capability") == capability)]
        by_phase = {p: {"attended": 0, "denominator": 0, "unassisted_successes": 0,
                        "credit_eligible": 0, "rate": None, "excluded_claims": 0} for p in PHASES}
        for rec in submissions:
            bucket = by_phase[rec["phase"]]
            bucket["attended"] += 1
            known = rec.get("assessment", {}).get("timing_known") is True
            deterministic = rec.get("source") == "deterministic_verification"
            if known and deterministic:
                bucket["denominator"] += 1
                if rec.get("assessment", {}).get("unassisted_success"):
                    bucket["unassisted_successes"] += 1
                if rec.get("assessment", {}).get("credit_eligible"):
                    bucket["credit_eligible"] += 1
            else:
                bucket["excluded_claims"] += 1
        for bucket in by_phase.values():
            if bucket["denominator"]:
                bucket["rate"] = bucket["unassisted_successes"] / bucket["denominator"]
        facts = {"not_due": 0, "not_attended": 0, "unknown": 0, "withdrawn": 0, "scheduled": 0, "attended": 0}
        for (task_owner, task_id), task in tasks.items():
            if task_owner == owner and (capability is None or task.get("capability") == capability):
                facts[self.task_fact(owner, task_id, at=now)["fact"]] += 1
        return {"schema": SCHEMA, "owner": owner, "capability": capability, "phases": by_phase,
                "facts": facts, "denominator_unit": "unique deterministic submissions with known absolute time",
                "not_due_is_failure": False, "not_attended_is_failure": False, "unknown_is_failure": False,
                "note": "Self-reports, comments and model suggestions remain claims and never enter verified denominators."}

    # ---- Photography: prediction -> compare -> reflective boundary -> next condition

    def photography_prediction(self, owner: str, workflow_id: str, prediction: str, *, artifact_ref=None,
                               source="learner_self_report", at=None) -> dict:
        if not isinstance(prediction, str) or not prediction.strip():
            _fail("missing_prediction", "A photography prediction must be written before comparison.",
                  "Record what you expect to see and why.")
        source = _source(source)
        if source == "deterministic_verification":
            _fail("unsupported_photography_verification", "Prediction cannot be deterministic image verification.",
                  "Record it as learner self-report or model suggestion; this engine has not read the image.")
        ref = self._validate_artifact_ref(owner, artifact_ref) if artifact_ref is not None else None
        return self.record_fact(owner, source=source, capability="photography.prediction", event="photography_prediction",
                                domain="photography", at=at, fact={"workflow_id": _identifier(workflow_id, "workflow_id"),
                                "prediction": prediction.strip(), "artifact_ref": ref,
                                "engine_image_analysis": "not_performed", "image_read": False})

    def _photo_steps(self, owner: str, workflow_id: str) -> list[dict]:
        return [e["record"] for e in self._load() if e.get("record", {}).get("owner") == owner
                and e.get("record", {}).get("domain") == "photography"
                and e.get("record", {}).get("fact", {}).get("workflow_id") == workflow_id]

    def photography_compare(self, owner: str, workflow_id: str, comparison: str, *, photo_artifact=None,
                            source="learner_self_report", at=None, externally_reviewed: bool = False) -> dict:
        if not isinstance(comparison, str) or not comparison.strip():
            _fail("missing_comparison", "Comparison must describe observed agreement/difference.",
                  "Compare the actual observation with the earlier prediction.")
        if not any(e.get("fact", {}).get("prediction") for e in self._photo_steps(owner, workflow_id)):
            _fail("prediction_required", "Comparison arrived before a durable prediction.",
                  "Record prediction first; do not backfill it after seeing the result.", code="conflict")
        source = _source(source)
        if source == "deterministic_verification" and not externally_reviewed:
            _fail("unread_image_analysis", "This primitive did not read or analyze the image.",
                  "Supply an identified external/deterministic review or record a learner observation.",
                  code="media_unavailable")
        ref = self._validate_artifact_ref(owner, photo_artifact) if photo_artifact is not None else None
        return self.record_fact(owner, source=source, capability="photography.comparison", event="photography_comparison",
                                domain="photography", at=at, fact={"workflow_id": workflow_id, "comparison": comparison.strip(),
                                "photo_artifact": ref, "engine_image_analysis": "not_performed", "image_read": False,
                                "externally_reviewed": bool(externally_reviewed),
                                "photo_status": "attached_unread_by_engine" if ref else "no_attachment"})

    def photography_boundary(self, owner: str, workflow_id: str, boundary: str, *, at=None) -> dict:
        if not isinstance(boundary, str) or not boundary.strip():
            _fail("missing_reflective_boundary", "Reflective boundary cannot be empty.",
                  "State what this photograph/comparison can and cannot establish.")
        steps = self._photo_steps(owner, workflow_id)
        if not any(e.get("fact", {}).get("comparison") for e in steps):
            _fail("comparison_required", "Reflective boundary requires a comparison.", "Record comparison first.",
                  code="conflict")
        return self.record_fact(owner, source="learner_self_report", capability="photography.reflective_boundary",
                                event="photography_boundary", domain="photography", at=at,
                                fact={"workflow_id": workflow_id, "boundary": boundary.strip(),
                                      "limits_evidence": True, "engine_image_analysis": "not_performed"})

    def photography_next_condition(self, owner: str, workflow_id: str, next_condition: str, *, at=None) -> dict:
        if not isinstance(next_condition, str) or not next_condition.strip():
            _fail("missing_next_condition", "Next condition cannot be empty.",
                  "Name the next manipulated condition; this is a plan, not transfer evidence.")
        steps = self._photo_steps(owner, workflow_id)
        if not any(e.get("fact", {}).get("boundary") for e in steps):
            _fail("boundary_required", "Next condition requires a reflective boundary.",
                  "Record the limits of this observation before designing the next condition.", code="conflict")
        return self.record_fact(owner, source="model_suggestion", capability="photography.next_condition",
                                event="photography_next_condition", domain="photography", at=at,
                                fact={"workflow_id": workflow_id, "next_condition": next_condition.strip(),
                                      "transfer_verified": False, "requires_new_evidence": True,
                                      "engine_image_analysis": "not_performed"})

    def photography_workflow(self, owner: str, workflow_id: str, *, prediction: str, comparison: str,
                             boundary: str, next_condition: str, photo_artifact=None) -> dict:
        for value in (prediction, comparison, boundary, next_condition):
            if not isinstance(value, str) or not value.strip():
                _fail("incomplete_photography_workflow", "All four photography steps require non-empty text.",
                      "Provide prediction, comparison, reflective boundary and next condition.")
        self.photography_prediction(owner, workflow_id, prediction)
        self.photography_compare(owner, workflow_id, comparison, photo_artifact=photo_artifact)
        self.photography_boundary(owner, workflow_id, boundary)
        self.photography_next_condition(owner, workflow_id, next_condition)
        return {"workflow_id": workflow_id, "steps": self._photo_steps(owner, workflow_id),
                "engine_image_analysis": "not_performed", "image_analysis": None,
                "transfer_verified": False}

    def photography(self, owner: str, workflow_id: str) -> "PhotographyWorkflow":
        return PhotographyWorkflow(self, owner, workflow_id)


class PhotographyWorkflow:
    """Small state-machine facade over an :class:`EvidenceStore`."""

    def __init__(self, store: EvidenceStore, owner: str, workflow_id: str):
        self.store, self.owner, self.workflow_id = store, _owner(owner), _identifier(workflow_id, "workflow_id")

    def predict(self, prediction: str, **kwargs) -> dict:
        return self.store.photography_prediction(self.owner, self.workflow_id, prediction, **kwargs)

    def compare(self, comparison: str, **kwargs) -> dict:
        return self.store.photography_compare(self.owner, self.workflow_id, comparison, **kwargs)

    def reflect(self, boundary: str, **kwargs) -> dict:
        return self.store.photography_boundary(self.owner, self.workflow_id, boundary, **kwargs)

    boundary = reflect

    def next_condition(self, condition: str, **kwargs) -> dict:
        return self.store.photography_next_condition(self.owner, self.workflow_id, condition, **kwargs)

    def steps(self) -> list[dict]:
        return self.store._photo_steps(self.owner, self.workflow_id)

    def status(self) -> dict:
        names = ["prediction", "comparison", "boundary", "next_condition"]
        present = {key for step in self.steps() for key in names if step.get("fact", {}).get(key)}
        return {"workflow_id": self.workflow_id, "complete": all(k in present for k in names),
                "completed_steps": [k for k in names if k in present],
                "engine_image_analysis": "not_performed", "image_analysis": None,
                "transfer_verified": False}


class GermanEvidence:
    """Separate spelling/listening/expression/pronunciation evidence projections."""

    def __init__(self, evidence: EvidenceStore, artifacts: ArtifactStore | None = None):
        self.evidence = evidence
        self.artifacts = artifacts or evidence.artifacts

    def record(self, owner: str, dimension: str, submission_id: str, *, source="learner_self_report",
               text: str | None = None, correct=None, score=None, media_mode="silent", artifact_ref=None,
               playback_verified: bool = False, synthetic: bool | None = None, verifier: str | None = None,
               at=None, details=None) -> dict:
        owner = _owner(owner)
        if dimension not in GERMAN_DIMENSIONS:
            _fail("invalid_german_dimension", f"dimension must be one of {GERMAN_DIMENSIONS}.",
                  "Record each capability separately; do not aggregate unlike evidence.")
        submission_id = _identifier(submission_id, "submission_id")
        source = _source(source)
        score, correct = _score_correct(score, correct)
        if media_mode not in MEDIA_MODES:
            _fail("invalid_media_mode", f"media_mode must be one of {MEDIA_MODES}.",
                  "Declare playable_recording, synthetic_only or silent explicitly.", code="media_unavailable")
        if not isinstance(playback_verified, bool):
            _fail("invalid_playback_claim", "playback_verified must be boolean.",
                  "Do not infer playback from a filename or MIME type.", code="media_unavailable")
        ref = self.evidence._validate_artifact_ref(owner, artifact_ref) if artifact_ref is not None else None
        playable = media_mode == "playable_recording"
        if playable and (ref is None or not playback_verified):
            _fail("playable_recording_required", "Playable recording mode needs an owned attachment and verified playback.",
                  "Attach a real local recording and confirm playback, or use synthetic_only/silent.",
                  code="media_unavailable")
        if media_mode != "playable_recording" and ref is not None and media_mode == "silent":
            _fail("silent_media_conflict", "Silent mode cannot also claim an audio attachment.",
                  "Use playable_recording or synthetic_only as appropriate.", code="media_unavailable")
        if synthetic is not None and synthetic != (media_mode == "synthetic_only"):
            _fail("media_mode_conflict", "synthetic flag disagrees with media_mode.",
                  "Use the explicit media mode as the source of truth.", code="media_unavailable")
        # Pronunciation can never be scored from TTS, silence or self-assessment.
        if dimension == "pronunciation" and source == "deterministic_verification":
            if not playable or not verifier:
                _fail("pronunciation_not_verifiable", "Deterministic pronunciation scoring needs a playable real recording and named verifier.",
                      "Otherwise record self-report/external comment with score unknown.", code="media_unavailable")
        claimed_score, claimed_correct = score, correct
        reliable = source == "deterministic_verification" and correct is not None
        if dimension == "pronunciation" and not playable:
            reliable = False
        if dimension == "listening" and media_mode == "silent":
            reliable = False
        verified_score = score if reliable else None
        verified_correct = correct if reliable else None
        status = ("verified" if reliable else
                  "self_reported" if source == "learner_self_report" else
                  "commented" if source == "external_comment" else
                  "suggested" if source == "model_suggestion" else "unproven")
        limitations = []
        if media_mode == "synthetic_only":
            limitations.append("synthetic_audio_is_not_learner_pronunciation")
        if media_mode == "silent":
            limitations.append("no_audio_evidence")
        if source != "deterministic_verification":
            limitations.append("claim_not_deterministic_verification")
        fact = {"dimension": dimension, "submission_id": submission_id, "text": text,
                "media": {"mode": media_mode, "playable": playable, "synthetic_only": media_mode == "synthetic_only",
                          "artifact_ref": ref, "playback_verified": playback_verified},
                "source": source, "claimed_score": claimed_score, "claimed_correct": claimed_correct,
                "score": verified_score, "correct": verified_correct, "verification_status": status,
                "capability_proven": reliable, "verifier": verifier, "details": copy.deepcopy(details or {}),
                "limitations": limitations, "recovered_media": []}
        base = {"owner": owner, "dimension": dimension, "submission_id": submission_id, "fact": fact,
                "at": _iso(at if at is not None else self.evidence._now())}
        rdigest = _digest({**base, "at": base["at"] if at is not None else None})
        with file_lock(self.evidence.lock):
            rows = self.evidence._load()
            old = next((e["record"] for e in rows if e.get("event") == "german_evidence"
                        and e.get("record", {}).get("owner") == owner
                        and e.get("record", {}).get("fact", {}).get("submission_id") == submission_id), None)
            if old:
                if old.get("request_digest") != rdigest:
                    _fail("duplicate_submission", "German submission ID was reused with different content.",
                          "Read the original evidence or choose a new submission ID.", code="conflict")
                return {**copy.deepcopy(old), "idempotent": True}
            rec = {"id": _new_id("german"), "owner": owner, "domain": "german",
                   "capability": f"german.{dimension}", "source": source, "fact": fact,
                   "created_at": base["at"], "request_digest": rdigest, "client": "local", "request_id": None}
            append_jsonl(self.evidence.path, {"event": "german_evidence", "at": base["at"], "record": rec})
            return copy.deepcopy(rec)

    def record_spelling(self, owner: str, submission_id: str, expected: str, given: str, **kwargs) -> dict:
        if not isinstance(expected, str) or not isinstance(given, str):
            _fail("invalid_spelling_evidence", "expected and given must be strings.", "Submit both original responses.")
        return self.record(owner, "spelling", submission_id, source="deterministic_verification",
                           text=given, correct=expected == given, score=1.0 if expected == given else 0.0,
                           verifier="exact_utf8_spelling_comparison", details={"expected_length": len(expected)}, **kwargs)

    def recover_media(self, owner: str, evidence_id: str, artifact_ref, *, playback_verified: bool = False,
                      mode="playable_recording", at=None) -> dict:
        """Fill missing media only; never upgrade verification or invent a score."""
        owner = _owner(owner)
        if mode != "playable_recording":
            _fail("invalid_recovery_mode", "Media recovery must supply a real playable recording.",
                  "Synthetic/silent recovery leaves media unavailable.", code="media_unavailable")
        if not playback_verified:
            _fail("playback_not_verified", "Recovered media has no verified playback.",
                  "Play the restored recording or leave the capability unproven.", code="media_unavailable")
        ref = self.evidence._validate_artifact_ref(owner, artifact_ref)
        with file_lock(self.evidence.lock):
            rows = self.evidence._load()
            originals = [e["record"] for e in rows if e.get("event") == "german_evidence"
                         and e.get("record", {}).get("id") == evidence_id and e.get("record", {}).get("owner") == owner]
            if not originals:
                _fail("evidence_not_found", "Original German evidence is not visible.",
                      "Check owner/evidence ID; recovery cannot create a new capability.", code="not_found")
            original = originals[0]
            fact = original["fact"]
            if fact.get("dimension") not in ("listening", "pronunciation"):
                _fail("out_of_scope_recovery", "Media recovery only applies to listening/pronunciation.",
                      "Do not use media recovery to rewrite spelling or expression evidence.", code="conflict")
            if fact.get("capability_proven") or fact.get("verification_status") == "verified" or fact["media"].get("playable"):
                return {"id": evidence_id, "owner": owner, "filled": [], "no_op": True,
                        "verification_unchanged": True, "capability_proven": fact.get("capability_proven", False),
                        "reason": "Recovery only fills unproven missing media; existing verified evidence is untouched."}
            already_recovered = next((e["record"] for e in rows if e.get("event") == "german_media_recovery"
                                      and e.get("record", {}).get("owner") == owner
                                      and e.get("record", {}).get("fact", {}).get("target_evidence_id") == evidence_id), None)
            if already_recovered is not None:
                return {"id": evidence_id, "owner": owner, "filled": [], "no_op": True,
                        "verification_unchanged": True, "capability_proven": fact.get("capability_proven", False),
                        "recovery_id": already_recovered.get("id"),
                        "reason": "Missing media was already filled; verification remains unchanged."}
            ts = _iso(at if at is not None else self.evidence._now())
            rec = {"id": _new_id("media-recovery"), "owner": owner, "domain": "german",
                   "capability": original["capability"], "source": "unknown", "created_at": ts,
                   "fact": {"target_evidence_id": evidence_id, "dimension": fact["dimension"],
                            "media": {"mode": mode, "playable": True, "synthetic_only": False,
                                      "artifact_ref": ref, "playback_verified": True},
                            "fills": ["media_availability"], "verification_status": fact["verification_status"],
                            "score": fact.get("score"), "correct": fact.get("correct"),
                            "capability_proven": fact.get("capability_proven", False),
                            "verification_unchanged": True, "new_score_invented": False}}
            append_jsonl(self.evidence.path, {"event": "german_media_recovery", "at": ts, "record": rec})
            return copy.deepcopy(rec)

    def summary(self, owner: str) -> dict:
        owner = _owner(owner)
        records = {}
        recoveries = []
        for event in self.evidence._load():
            rec = event.get("record", {})
            if rec.get("owner") != owner:
                continue
            if event.get("event") == "german_evidence":
                records[rec["id"]] = copy.deepcopy(rec)
            elif event.get("event") == "german_media_recovery":
                recoveries.append(rec)
        for recovery in recoveries:
            target = records.get(recovery.get("fact", {}).get("target_evidence_id"))
            if target is None:
                continue
            # The write path prevents upgrades; keep this replay guard for old/corrupt data.
            if not target["fact"].get("capability_proven") and not target["fact"]["media"].get("playable"):
                target["fact"]["media"] = copy.deepcopy(recovery["fact"]["media"])
                target["fact"].setdefault("recovered_media", []).append(recovery["id"])
        by_dimension = {}
        for dimension in GERMAN_DIMENSIONS:
            candidates = [r for r in records.values() if r["fact"]["dimension"] == dimension]
            candidates.sort(key=lambda r: r["created_at"])
            latest = candidates[-1] if candidates else None
            by_dimension[dimension] = latest["fact"] if latest else {
                "dimension": dimension, "verification_status": "unknown", "capability_proven": False,
                "score": None, "correct": None, "fact": "unknown"}
        return {"owner": owner, "dimensions": by_dimension, "aggregated_score": None,
                "note": "German capabilities remain separate; recovered media does not prove a capability."}


# ---------------------------------------------------------------------------
# Interval timing

def _subtract(intervals: list[tuple[datetime, datetime]], cuts: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    result = intervals
    for cs, ce in cuts:
        next_result = []
        for start, end in result:
            if ce <= start or cs >= end:
                next_result.append((start, end))
                continue
            if start < cs:
                next_result.append((start, min(cs, end)))
            if ce < end:
                next_result.append((max(ce, start), end))
        result = [(s, e) for s, e in next_result if s < e]
    return result


def merge_intervals(intervals: Iterable) -> list[dict]:
    """Normalize and merge absolute-time intervals; overlaps are counted once."""
    normalized = []
    for value in intervals:
        try:
            start, end = value[0], value[1]
        except (TypeError, IndexError, KeyError):
            _fail("invalid_interval", "Each interval needs start and end.", "Pass (start, end) pairs.")
        start, end = _datetime(start, "segment.start"), _datetime(end, "segment.end")
        if end < start:
            _fail("invalid_interval", "Segment ends before it starts.", "Repair start/end timestamps.")
        if end > start:
            normalized.append((start, end))
    if not normalized:
        return []
    normalized.sort()
    merged = [normalized[0]]
    for start, end in normalized[1:]:
        old_start, old_end = merged[-1]
        if start <= old_end:
            merged[-1] = (old_start, max(old_end, end))
        else:
            merged.append((start, end))
    return [{"start": _iso(s), "end": _iso(e), "seconds": (e - s).total_seconds()} for s, e in merged]


def _seconds(intervals) -> float:
    return round(sum((e - s).total_seconds() for s, e in intervals), 6)


class TimingLedger:
    """Research/wait/practice intervals with pause subtraction and overlap union.

    Offline segments are explicit valid work intervals and de-duplicate through
    the same union when synchronized.  Pause/background intervals subtract only
    from the same client's activity, so another actively working client remains
    counted.  ``learning_seconds`` is always the comparable denominator:
    union(research, practice), excluding waiting and inactive presence.
    """

    def __init__(self, root, *, clock=None):
        self.data, self.root = _data_root(root)
        self.clock = clock
        self.path = self.data.p("ledger", "beta31", "timing.jsonl")
        self.lock = self.data.p("ledger", "beta31", "timing.lock")

    def _now(self) -> datetime:
        return _clock_now(self.clock)

    def _load(self) -> list[dict]:
        return _read_rows(self.path, "timing")

    def record_segment(self, owner: str, segment_id: str, kind: str, start, end, *, client="local",
                       task_id: str | None = None, state="active", details=None) -> dict:
        owner, segment_id, client = _owner(owner), _identifier(segment_id, "segment_id"), _identifier(client, "client")
        if kind not in TIMING_KINDS:
            _fail("invalid_timing_kind", f"kind must be one of {TIMING_KINDS}.", "Record research, wait or practice.")
        if state not in ("active", "pause", "background", "offline"):
            _fail("invalid_presence", "state must be active, pause, background or offline.",
                  "Offline active work is valid; pause/background is excluded.")
        if task_id is not None:
            task_id = _identifier(task_id, "task_id")
        start, end = _datetime(start, "start"), _datetime(end, "end")
        if end < start:
            _fail("invalid_interval", "Segment ends before it starts.", "Repair timestamps before persistence.")
        rec = {"id": segment_id, "owner": owner, "client": client, "kind": kind, "task_id": task_id,
               "start": _iso(start), "end": _iso(end), "state": state, "countable": state in ("active", "offline"),
               "details": copy.deepcopy(details or {})}
        rec["request_digest"] = _digest(rec)
        with file_lock(self.lock):
            old = next((e["record"] for e in self._load() if e.get("event") == "segment"
                        and e.get("record", {}).get("owner") == owner and e.get("record", {}).get("client") == client
                        and e.get("record", {}).get("id") == segment_id), None)
            if old:
                if old.get("request_digest") != rec["request_digest"]:
                    _fail("duplicate_segment", "Timing segment ID was reused with different content.",
                          "Read the original segment or choose a new segment ID.", code="conflict",
                          original_digest=old.get("request_digest"), request_digest=rec["request_digest"])
                return {**copy.deepcopy(old), "idempotent": True}
            append_jsonl(self.path, {"event": "segment", "at": rec["end"], "record": rec},
                         idempotency_key=f"{_sha(str(self.root).encode())}:{owner}:{client}:segment:{segment_id}")
            return copy.deepcopy(rec)

    add_segment = record_segment

    def start_segment(self, owner: str, segment_id: str, kind: str, *, client="local", task_id=None,
                      state="active", start=None, details=None) -> dict:
        owner, segment_id, client = _owner(owner), _identifier(segment_id, "segment_id"), _identifier(client, "client")
        if kind not in TIMING_KINDS or state not in ("active", "pause", "background", "offline"):
            _fail("invalid_segment", "Invalid timing kind or presence state.", "Use documented timing values.")
        ts = _iso(start if start is not None else self._now())
        rec = {"id": segment_id, "owner": owner, "client": client, "kind": kind, "task_id": task_id,
               "start": ts, "state": state, "details": copy.deepcopy(details or {})}
        rec["request_digest"] = _digest({**rec, "start": _iso(start) if start is not None else None})
        with file_lock(self.lock):
            old = next((e["record"] for e in self._load() if e.get("event") == "segment_open"
                        and e.get("record", {}).get("owner") == owner and e.get("record", {}).get("client") == client
                        and e.get("record", {}).get("id") == segment_id), None)
            if old:
                if old.get("request_digest") != rec["request_digest"]:
                    _fail("duplicate_segment", "Open segment ID was reused with different content.",
                          "Stop/reuse the original segment or choose a new ID.", code="conflict")
                return {**copy.deepcopy(old), "idempotent": True}
            append_jsonl(self.path, {"event": "segment_open", "at": ts, "record": rec})
            return copy.deepcopy(rec)

    def stop_segment(self, owner: str, segment_id: str, *, client="local", end=None) -> dict:
        owner, segment_id, client = _owner(owner), _identifier(segment_id, "segment_id"), _identifier(client, "client")
        ts = _iso(end if end is not None else self._now())
        with file_lock(self.lock):
            rows = self._load()
            opened = next((e["record"] for e in rows if e.get("event") == "segment_open"
                           and e.get("record", {}).get("owner") == owner and e.get("record", {}).get("client") == client
                           and e.get("record", {}).get("id") == segment_id), None)
            if opened is None:
                _fail("segment_not_found", "Open segment is not visible.", "Start the segment before stopping it.",
                      code="not_found")
            old = next((e["record"] for e in rows if e.get("event") == "segment_close"
                        and e.get("record", {}).get("owner") == owner and e.get("record", {}).get("client") == client
                        and e.get("record", {}).get("id") == segment_id), None)
            if old:
                if end is None:
                    return {**copy.deepcopy(old), "idempotent": True}
                if old.get("end") != ts:
                    _fail("duplicate_segment_close", "Segment was already stopped at another timestamp.",
                          "Keep the original close or explicitly correct it in a new segment.", code="conflict")
                return {**copy.deepcopy(old), "idempotent": True}
            if _datetime(ts) < _datetime(opened["start"]):
                _fail("invalid_interval", "Segment close precedes its start.", "Repair the controlled clock/timestamp.")
            rec = {"id": segment_id, "owner": owner, "client": client, "end": ts}
            append_jsonl(self.path, {"event": "segment_close", "at": ts, "record": rec})
            return copy.deepcopy(rec)

    def _segments(self, owner: str, at=None) -> tuple[list[dict], list[dict]]:
        opens = {}
        segments = []
        for event in self._load():
            rec = event.get("record", {})
            if rec.get("owner") != owner:
                continue
            key = (rec.get("client"), rec.get("id"))
            if event.get("event") == "segment":
                segments.append(copy.deepcopy(rec))
            elif event.get("event") == "segment_open":
                opens[key] = copy.deepcopy(rec)
            elif event.get("event") == "segment_close" and key in opens:
                rec = {**opens[key], "end": rec["end"], "countable": opens[key]["state"] in ("active", "offline")}
                segments.append(rec)
        closed_keys = {(s.get("client"), s.get("id")) for s in segments}
        now = _datetime(at if at is not None else self._now())
        unknown = []
        for key, rec in opens.items():
            if key not in closed_keys:
                if now < _datetime(rec["start"]):
                    unknown.append({**rec, "issue": "open_starts_after_observation"})
                else:
                    segments.append({**rec, "end": _iso(now), "countable": rec["state"] in ("active", "offline"),
                                     "open": True})
        return segments, unknown

    def summary(self, owner: str, *, task_id=None, at=None, start=None, end=None) -> dict:
        owner = _owner(owner)
        now = _datetime(at if at is not None else self._now())
        lower = _datetime(start, "window.start") if start is not None else None
        upper = _datetime(end, "window.end") if end is not None else now
        if lower and upper < lower:
            _fail("invalid_window", "Timing summary end precedes start.", "Choose a valid observation window.")
        segments, unknown = self._segments(owner, at=now)
        active_by_client: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        cuts_by_client: dict[str, list] = defaultdict(list)
        selected = []
        for rec in segments:
            if task_id is not None and rec.get("task_id") != task_id:
                continue
            s, e = _lenient_datetime(rec.get("start")), _lenient_datetime(rec.get("end"))
            if s is None or e is None or e < s:
                unknown.append({**rec, "issue": "invalid_or_unknown_interval"})
                continue
            if lower and e <= lower or upper and s >= upper:
                continue
            if lower:
                s = max(s, lower)
            if upper:
                e = min(e, upper)
            if s >= e:
                continue
            selected.append((rec, s, e))
            if rec.get("state") in ("pause", "background") or rec.get("countable") is False:
                cuts_by_client[rec.get("client", "local")].append((s, e))
            else:
                active_by_client[rec.get("client", "local")][rec["kind"]].append((s, e))
        by_kind = {kind: [] for kind in TIMING_KINDS}
        union_all = []
        for client, kinds in active_by_client.items():
            client_all = []
            for kind in TIMING_KINDS:
                clipped = _subtract(kinds[kind], cuts_by_client[client])
                by_kind[kind].extend(clipped)
                client_all.extend(clipped)
            union_all.extend(client_all)
        # Merge category and total intervals independently: neither same-kind nor
        # cross-client/cross-kind overlap can inflate totals.
        def merged(raw):
            return [(_datetime(x["start"]), _datetime(x["end"])) for x in merge_intervals(raw)]
        kind_intervals = {k: merged(v) for k, v in by_kind.items()}
        observed = merged(union_all)
        learning = merged(kind_intervals["research"] + kind_intervals["practice"])
        pause_raw = [(s, e) for rec, s, e in selected if rec.get("state") == "pause"]
        background_raw = [(s, e) for rec, s, e in selected if rec.get("state") == "background"]
        has_any = bool(selected)
        result = {"schema": SCHEMA, "owner": owner, "task_id": task_id,
                  "fact": "observed" if has_any else "unknown",
                  "research_seconds": _seconds(kind_intervals["research"]) if has_any else None,
                  "wait_seconds": _seconds(kind_intervals["wait"]) if has_any else None,
                  "practice_seconds": _seconds(kind_intervals["practice"]) if has_any else None,
                  "observed_seconds": _seconds(observed) if has_any else None,
                  "learning_seconds": _seconds(learning) if has_any else None,
                  "denominator_seconds": _seconds(learning) if has_any else None,
                  "denominator": "union(research, practice) after same-client pause/background subtraction",
                  "paused_seconds": _seconds(merged(pause_raw)) if has_any else None,
                  "background_seconds": _seconds(merged(background_raw)) if has_any else None,
                  "segments": len(selected), "clients": sorted({rec.get("client", "local") for rec, _, _ in selected}),
                  "offline_segments": sum(rec.get("state") == "offline" for rec, _, _ in selected),
                  "open_segments": sum(bool(rec.get("open")) for rec, _, _ in selected),
                  "unknown_intervals": len(unknown), "unknown_fact": bool(unknown),
                  "coverage": "partial" if unknown or any(rec.get("open") for rec, _, _ in selected) else
                              ("observed" if has_any else "unknown")}
        result["practice_share"] = (result["practice_seconds"] / result["learning_seconds"]
                                     if result["learning_seconds"] else None)
        result["intervals"] = {kind: [{"start": _iso(s), "end": _iso(e), "seconds": (e - s).total_seconds()}
                                      for s, e in intervals] for kind, intervals in kind_intervals.items()}
        result["learning_intervals"] = [{"start": _iso(s), "end": _iso(e), "seconds": (e - s).total_seconds()}
                                        for s, e in learning]
        return result

    def timeline(self, owner: str) -> list[dict]:
        owner = _owner(owner)
        return [{"at": e.get("at"), "domain": "timing", "event": e.get("event"),
                 "record": copy.deepcopy(e.get("record", {}))}
                for e in self._load() if e.get("record", {}).get("owner") == owner]


# ---------------------------------------------------------------------------
# Integrated facade and convenience functions

class EvidenceSystem:
    """One owner-scoped timeline over artifacts, evidence, German and timing."""

    def __init__(self, root, *, clock=None, attachment_roots=None,
                 max_attachment_bytes: int = DEFAULT_MAX_ATTACHMENT):
        self.clock = clock if clock is not None else _SystemClock()
        self.artifacts = ArtifactStore(root, attachment_roots=attachment_roots,
                                       max_attachment_bytes=max_attachment_bytes, clock=self.clock)
        self.evidence = EvidenceStore(root, clock=self.clock, artifact_store=self.artifacts)
        self.german = GermanEvidence(self.evidence, self.artifacts)
        self.timing = TimingLedger(root, clock=self.clock)

    def timeline(self, owner: str, *, at=None, include_facts: bool = True) -> list[dict]:
        owner = _owner(owner)
        rows = (self.artifacts.timeline(owner) + self.evidence.timeline(owner, include_facts=include_facts, at=at)
                + self.timing.timeline(owner))
        rows.sort(key=lambda e: (_lenient_datetime(e.get("at")) or datetime.max.replace(tzinfo=timezone.utc),
                                 str(e.get("domain")), str(e.get("event"))))
        return rows

    def summary(self, owner: str, *, at=None) -> dict:
        return {"schema": SCHEMA, "owner": _owner(owner), "evidence": self.evidence.summary(owner, at=at),
                "german": self.german.summary(owner), "timing": self.timing.summary(owner, at=at),
                "artifacts": len(self.artifacts.list(owner))}


Stage5System = EvidenceSystem
BetaEvidence = EvidenceSystem
EvidenceLedger = EvidenceStore
Timeline = EvidenceSystem


def create_text_artifact(root, owner: str, text: str, **kwargs) -> dict:
    return ArtifactStore(root).create_text(owner, text, **kwargs)


def create_file_artifact(root, owner: str, path, **kwargs) -> dict:
    return ArtifactStore(root).create_file(owner, path, **kwargs)


def record_evidence(root, owner: str, task_id: str, submission_id: str, **kwargs) -> dict:
    clock = kwargs.pop("clock", None)
    return EvidenceStore(root, clock=clock).submit(owner, task_id, submission_id, **kwargs)


def summarize_timing(root, owner: str, **kwargs) -> dict:
    clock = kwargs.pop("clock", None)
    return TimingLedger(root, clock=clock).summary(owner, **kwargs)


__all__ = [
    "ARTIFACT_SCHEMA", "SCHEMA", "EVIDENCE_SOURCES", "PHASES", "TIMING_KINDS", "GERMAN_DIMENSIONS", "MEDIA_MODES",
    "EvidenceError", "ArtifactError", "Stage5Error", "ControlledClock", "ArtifactStore", "EvidenceStore",
    "EvidenceLedger", "PhotographyWorkflow", "GermanEvidence", "TimingLedger", "EvidenceSystem", "Stage5System",
    "BetaEvidence", "Timeline", "merge_intervals", "create_text_artifact", "create_file_artifact",
    "record_evidence", "summarize_timing",
]
