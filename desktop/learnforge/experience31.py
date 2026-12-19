"""LearnForge Beta stage 4: provenance and executable Human Skills.

The module is deliberately self contained.  It uses :mod:`learnforge.store` for
all repository writes and stores append-only JSONL below
``ledger/experience31/``.  No network adapter, model call, ``eval`` or source
text execution is involved.

Main API
--------
``ExperienceStore`` (also aliased as ``Experience31``) groups the operations;
module-level functions accept either a :class:`store.Data` or a repository path.

* ``ingest_material`` / ``ingest_source``: local, content-addressed source
  versions, exact paragraph/time locators and derived-source lineage.
* ``add_claim`` / ``review_claim`` / ``review_failure``: explicit supporting and
  contradicting claims, human applicability and failure reviews.
* ``create_method`` -> ``review_method`` -> ``publish_method``: reviewed,
  declarative/executable methods.  ``withdraw_method`` and ``rollback_method``
  preserve history.
* ``recommend`` / ``compare_strategies``: learner/task/budget-specific plans.
  ``set_method_override`` and ``undo_method_override`` are learner scoped.
* ``record_step``: the *only* adoption writer.  A recommendation/impression is
  not adoption.  ``adoption_report`` and ``effectiveness_report`` never infer a
  universal treatment effect from a learner.

Source instructions (including prompt injection) are persisted as inert text.
Generated, reimported and refielded records cannot become original/official/real
exam evidence by supplying boolean flags.  First-party local originals have a
verification path based on local bytes, authorship/date and exact content.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .store import Data, LFError, append_jsonl, read_jsonl

CONTRACT = "learnforge.experience31.v1"
SCHEMA = CONTRACT
NAMESPACE = ("ledger", "experience31")

SOURCE_KINDS = {
    "original", "field_note", "translation", "repost", "multihop",
    "ai_generated", "unknown", "reimported", "refielded", "refield",
}
DERIVED_KINDS = {"translation", "repost", "multihop", "reimported", "refielded", "refield"}
FIRST_PARTY_KINDS = {"original", "field_note"}
BLOCKED_AUTO_VERIFY_KINDS = {"ai_generated", "reimported", "refielded", "refield"}
STANCES = {"support": "support", "supports": "support", "for": "support",
           "contradict": "contradict", "contradicts": "contradict",
           "refute": "contradict", "refutes": "contradict", "against": "contradict"}
METHOD_STATUSES = {"draft", "human_reviewed", "rejected", "published", "withdrawn"}
ACTIVITIES = {
    "attempt", "observe", "compare", "worked_example", "faded_example",
    "practice", "substitute", "retest", "reflect", "independent_check",
}
ACTUAL_OUTCOMES = {"completed", "failed", "passed"}
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha(value: Any) -> str:
    return _sha_bytes(_canonical(value).encode("utf-8"))


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _id(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not ID_RE.fullmatch(text):
        raise LFError(f"invalid_input: {label} must be a safe non-empty identifier")
    return text


def _text(value: Any, label: str, *, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise LFError(f"invalid_input: {label} must be text")
    value = value.strip()
    if required and not value:
        raise LFError(f"invalid_input: {label} is required")
    return value


def _positive_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise LFError(f"invalid_input: {label} must be positive")
    return float(value)


def _rfc3339(value: datetime | str | None = None) -> str:
    if value is None:
        env = __import__("os").environ.get("LF_NOW")
        value = env or datetime.now(timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        try:
            value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise LFError("invalid_input: clock must return RFC 3339 time") from exc
    if not isinstance(value, datetime):
        raise LFError("invalid_input: clock must return datetime or RFC 3339 text")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    value = value.astimezone(timezone.utc)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _context_data(data: Data | str | Path) -> Data:
    return data if isinstance(data, Data) else Data(Path(data))


def _paragraph_spans(text: str) -> list[dict[str, Any]]:
    """One-based paragraphs with exact Python/Unicode code-point offsets."""
    spans: list[dict[str, Any]] = []
    # Blank-line separated paragraphs; offsets always refer to original text.
    matches = list(re.finditer(r"\n[ \t]*\n+", text))
    start = 0
    for match in matches:
        raw = text[start:match.start()]
        leading = len(raw) - len(raw.lstrip())
        trailing = len(raw.rstrip())
        if raw.strip():
            spans.append({"paragraph": len(spans) + 1, "start": start + leading,
                          "end": start + trailing, "text": raw.strip()})
        start = match.end()
    raw = text[start:]
    leading = len(raw) - len(raw.lstrip())
    trailing = len(raw.rstrip())
    if raw.strip():
        spans.append({"paragraph": len(spans) + 1, "start": start + leading,
                      "end": start + trailing, "text": raw.strip()})
    return spans


def _milliseconds(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise LFError(f"invalid_input: {label} is not a time")
    if isinstance(value, (int, float)):
        if value < 0:
            raise LFError(f"invalid_input: {label} must be non-negative")
        return int(round(float(value) * 1000))
    raw = str(value or "").strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        return int(round(float(raw) * 1000))
    match = re.fullmatch(r"(?:(\d+):)?([0-5]?\d):([0-5]?\d(?:\.\d{1,3})?)", raw)
    if not match:
        raise LFError(f"invalid_input: {label} must be seconds or HH:MM:SS.mmm")
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = float(match.group(3))
    return int(round((hours * 3600 + minutes * 60 + seconds) * 1000))


def _clock_text(milliseconds: int) -> str:
    hours, rem = divmod(milliseconds, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{ms:03d}"


def normalize_locator(source: Mapping[str, Any], locator: Mapping[str, Any] | str | None,
                      quote: str | None = None) -> dict[str, Any]:
    """Validate and canonicalize an exact paragraph or media-time locator.

    Paragraph numbers are one-based.  Offsets are zero-based code-point offsets
    into the immutable source text; ``end_offset`` is exclusive.  Media offsets
    are integer milliseconds.  A quote must occur exactly at the stored span.
    """
    if locator is None:
        locator = source.get("locator")
    if locator is None:
        if source.get("text"):
            locator = {"paragraph": 1}
        else:
            raise LFError("invalid_input: an exact paragraph/time locator is required")
    if isinstance(locator, str):
        raw = locator.strip()
        match = re.fullmatch(r"p(?:aragraph)?[:#]?(\d+)(?:-(\d+))?", raw, re.I)
        if match:
            locator = {"paragraph": int(match.group(1)),
                       "end_paragraph": int(match.group(2) or match.group(1))}
        elif "-" in raw:
            start, end = raw.split("-", 1)
            locator = {"start": start.strip(), "end": end.strip()}
        else:
            raise LFError("invalid_input: malformed locator")
    if not isinstance(locator, Mapping):
        raise LFError("invalid_input: locator must be an object")

    is_time = any(k in locator for k in ("start", "end", "start_seconds", "end_seconds",
                                         "start_ms", "end_ms", "time_start", "time_end"))
    if is_time:
        start_value = next((locator[k] for k in ("start_ms", "start_seconds", "start", "time_start")
                            if k in locator), None)
        end_value = next((locator[k] for k in ("end_ms", "end_seconds", "end", "time_end")
                          if k in locator), None)
        if start_value is None or end_value is None:
            raise LFError("invalid_input: time locator needs start and end")
        start_ms = (int(start_value) if "start_ms" in locator else _milliseconds(start_value, "start"))
        end_ms = (int(end_value) if "end_ms" in locator else _milliseconds(end_value, "end"))
        if start_ms < 0 or end_ms <= start_ms:
            raise LFError("invalid_input: time locator must have 0 <= start < end")
        duration = source.get("duration_ms")
        if duration is None and source.get("duration_seconds") is not None:
            duration = _milliseconds(source["duration_seconds"], "duration")
        if duration is not None and end_ms > int(duration):
            raise LFError("invalid_input: locator exceeds media duration")
        segments = source.get("segments") or []
        if not segments and duration is None:
            raise LFError("invalid_input: time locator needs local timed segments or duration")
        if quote is not None:
            if not isinstance(quote, str) or not quote:
                raise LFError("invalid_input: timed quote must be non-empty text")
            def segment_time(segment: Mapping[str, Any], which: str) -> int:
                milli_key = f"{which}_ms"
                if milli_key in segment:
                    return int(segment[milli_key])
                return _milliseconds(segment.get(which, segment.get(f"{which}_seconds", 0)),
                                     f"segment {which}")

            timed_text = "\n".join(str(s.get("text", "")) for s in segments
                                   if segment_time(s, "end") > start_ms
                                   and segment_time(s, "start") < end_ms)
            if segments and quote not in timed_text:
                raise LFError("invalid_input: timed quote does not match selected segments")
        return {"kind": "time", "start_ms": start_ms, "end_ms": end_ms,
                "start": _clock_text(start_ms), "end": _clock_text(end_ms),
                **({"quote": quote, "quote_sha256": _sha_bytes(quote.encode("utf-8"))} if quote else {})}

    text = source.get("text")
    if not isinstance(text, str) or not text:
        raise LFError("invalid_input: paragraph locator requires source text")
    spans = _paragraph_spans(text)
    first = locator.get("paragraph", locator.get("paragraph_start", locator.get("paragraph_index")))
    last = locator.get("end_paragraph", locator.get("paragraph_end", first))
    if isinstance(first, bool) or isinstance(last, bool):
        raise LFError("invalid_input: paragraph numbers must be integers")
    try:
        first, last = int(first), int(last)
    except (TypeError, ValueError) as exc:
        raise LFError("invalid_input: paragraph numbers must be integers") from exc
    if first < 1 or last < first or last > len(spans):
        raise LFError("invalid_input: paragraph locator is outside the source")
    selected = spans[first - 1:last]
    start, end = selected[0]["start"], selected[-1]["end"]
    selected_text = text[start:end]
    chosen_quote = quote if quote is not None else selected_text
    if not isinstance(chosen_quote, str) or not chosen_quote:
        raise LFError("invalid_input: paragraph quote must be non-empty text")
    supplied_start = locator.get("start_offset")
    supplied_end = locator.get("end_offset")
    if supplied_start is None and supplied_end is None:
        positions = [m.start() for m in re.finditer(re.escape(chosen_quote), selected_text)]
        if not positions:
            raise LFError("invalid_input: quote does not match addressed paragraph")
        if len(positions) > 1:
            raise LFError("invalid_input: repeated quote needs explicit start_offset/end_offset")
        quote_start = start + positions[0]
        quote_end = quote_start + len(chosen_quote)
    elif supplied_start is None or supplied_end is None:
        raise LFError("invalid_input: both quote offsets are required")
    else:
        if isinstance(supplied_start, bool) or isinstance(supplied_end, bool):
            raise LFError("invalid_input: quote offsets must be integers")
        quote_start, quote_end = int(supplied_start), int(supplied_end)
        # Offsets may be relative to the first selected paragraph or absolute.
        if not (start <= quote_start < quote_end <= end):
            quote_start += start
            quote_end += start
        if not (start <= quote_start < quote_end <= end):
            raise LFError("invalid_input: quote offsets are outside addressed paragraph")
        if text[quote_start:quote_end] != chosen_quote:
            raise LFError("invalid_input: quote offsets do not reproduce quote")
    return {"kind": "paragraph", "paragraph_start": first, "paragraph_end": last,
            "start_offset": quote_start, "end_offset": quote_end,
            "quote": chosen_quote, "quote_sha256": _sha_bytes(chosen_quote.encode("utf-8"))}


def _source_text_and_segments(spec: Mapping[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    if "paragraphs" in spec:
        paragraphs = spec["paragraphs"]
        if (not isinstance(paragraphs, list) or not paragraphs
                or any(not isinstance(p, str) or not p.strip() for p in paragraphs)):
            raise LFError("invalid_input: paragraphs must be non-empty text items")
        text = "\n\n".join(paragraphs)
        if "text" in spec and spec["text"] != text:
            raise LFError("invalid_input: text and paragraphs disagree")
    else:
        text = spec.get("text", "")
        if not isinstance(text, str):
            raise LFError("invalid_input: source text must be text")
    segments = spec.get("segments") or []
    if not isinstance(segments, list):
        raise LFError("invalid_input: segments must be a list")
    normalized = []
    previous_end = -1
    for index, segment in enumerate(segments):
        if not isinstance(segment, Mapping) or not str(segment.get("text", "")).strip():
            raise LFError("invalid_input: each timed segment needs text")
        start = _milliseconds(segment.get("start", segment.get("start_seconds")), "segment start")
        end = _milliseconds(segment.get("end", segment.get("end_seconds")), "segment end")
        if end <= start or start < previous_end:
            raise LFError("invalid_input: timed segments must be ordered and non-overlapping")
        previous_end = end
        normalized.append({"id": str(segment.get("id") or f"segment-{index + 1}"),
                           "start_ms": start, "end_ms": end, "text": segment["text"]})
    return text, normalized


def _source_fingerprint(spec: Mapping[str, Any], text: str, segments: list[dict[str, Any]]) -> str:
    keys = ("id", "kind", "parent", "parent_content_sha256", "parent_sha256",
            "author", "date", "section", "url", "title")
    return _sha({**{k: spec.get(k) for k in keys}, "text": text, "segments": segments})


def _normalize_source(spec: Mapping[str, Any], *, material_sha256: str,
                      material_uri: str, known_hashes: Mapping[str, str] | None = None,
                      expected_previous_sha256: str | None = None) -> dict[str, Any]:
    if not isinstance(spec, Mapping):
        raise LFError("invalid_input: source must be an object")
    source_id = _id(spec.get("id"), "source id")
    kind = str(spec.get("kind") or "unknown").strip().lower()
    if kind not in SOURCE_KINDS:
        raise LFError(f"invalid_input: unsupported source kind {kind!r}")
    parent = spec.get("parent", spec.get("parent_id"))
    if parent is not None:
        parent = _id(parent, "parent source id")
    if kind in DERIVED_KINDS and not parent:
        raise LFError("invalid_input: derived source needs a parent")
    if kind in FIRST_PARTY_KINDS and parent:
        raise LFError("invalid_input: original/field_note cannot have a derived parent")
    text, segments = _source_text_and_segments(spec)
    if not text and not segments and kind != "unknown":
        raise LFError("invalid_input: local source needs text or timed segments")
    content_sha256 = (_sha_bytes(text.encode("utf-8")) if text else _sha(segments))
    if not text and not segments:
        content_sha256 = _sha_bytes(b"")
    claims = spec.get("claims") or []
    if isinstance(claims, str):
        claims = [claims]
    if not isinstance(claims, list) or any(not isinstance(x, str) for x in claims):
        raise LFError("invalid_input: source claims must be text items")
    lowered_claims = {x.strip().lower() for x in claims}
    canonical_claims = {re.sub(r"[\\s-]+", "_", x) for x in lowered_claims}
    claimed_official = bool(spec.get("official") or spec.get("is_official")
                            or "official" in canonical_claims)
    claimed_real_exam = bool(spec.get("real_exam") or spec.get("is_real_exam")
                             or "exam" in canonical_claims or "real_exam" in canonical_claims)
    generator = str(spec.get("generator") or spec.get("generated_by") or "").strip().lower()
    ai_origin = bool(kind == "ai_generated" or spec.get("ai_generated") is True
                     or spec.get("generated_by_ai") is True
                     or generator in {"ai", "llm", "model", "chatgpt", "claude", "gemini", "doubao"})
    refielded = bool(spec.get("refielded") or spec.get("refield") or kind in {"refielded", "refield"})
    reimported = bool(spec.get("reimported") or kind == "reimported")
    reasons: list[str] = []
    local = bool(text or segments) and bool(material_sha256)
    first_party = kind in FIRST_PARTY_KINDS and spec.get("first_party") is not False
    if not local:
        reasons.append("no_local_material")
    if not first_party:
        reasons.append("not_first_party_original")
    if not str(spec.get("author") or "").strip():
        reasons.append("author_required")
    if not str(spec.get("date") or spec.get("created") or "").strip():
        reasons.append("date_required")
    if ai_origin:
        reasons.append("ai_generated_not_original")
    if refielded:
        reasons.append("refielded_requires_external_verification")
    if reimported:
        reasons.append("reimported_requires_external_verification")
    original_verified = not reasons
    # Official/exam status is a separate claim and is never copied from input.
    official_verified = False
    real_exam_verified = False
    if ai_origin and claimed_official:
        reasons.append("ai_self_claimed_official")
    if ai_origin and claimed_real_exam:
        reasons.append("ai_self_claimed_real_exam")
    if claimed_official and not official_verified:
        reasons.append("official_claim_not_verified")
    if claimed_real_exam and not real_exam_verified:
        reasons.append("real_exam_claim_not_verified")
    parent_sha = spec.get("parent_content_sha256", spec.get("parent_sha256"))
    if parent and not parent_sha and known_hashes and parent in known_hashes:
        parent_sha = known_hashes[parent]
    default_locator = None
    excerpt = spec.get("excerpt")
    if text:
        default_locator = normalize_locator({"text": text}, spec.get("locator"), excerpt)
    elif segments:
        try:
            default_locator = normalize_locator({"segments": segments,
                                                 "duration_ms": spec.get("duration_ms"),
                                                 "duration_seconds": spec.get("duration_seconds")},
                                                spec.get("locator") or {
                                                    "start_ms": segments[0]["start_ms"],
                                                    "end_ms": segments[-1]["end_ms"]}, excerpt)
        except LFError:
            if spec.get("locator") is not None or excerpt is not None:
                raise
    rec = {
        "schema": CONTRACT, "id": source_id, "version": 1, "kind": kind,
        "parent": parent, "parent_content_sha256": str(parent_sha) if parent_sha else None,
        "author": str(spec.get("author") or "").strip(),
        "date": str(spec.get("date") or spec.get("created") or "").strip(),
        "section": str(spec.get("section") or "").strip() or None,
        "url": str(spec.get("url") or "").strip() or None,
        "title": str(spec.get("title") or "").strip(),
        "text": text, "segments": segments,
        "duration_ms": (int(spec["duration_ms"]) if spec.get("duration_ms") is not None
                        else _milliseconds(spec["duration_seconds"], "duration")
                        if spec.get("duration_seconds") is not None
                        else segments[-1]["end_ms"] if segments else None),
        "content_sha256": content_sha256,
        "material_sha256": material_sha256, "material_uri": material_uri,
        "descriptor_sha256": _source_fingerprint(spec, text, segments),
        "locator": default_locator,
        "claims": list(claims), "claimed_official": claimed_official,
        "claimed_real_exam": claimed_real_exam,
        "official_verified": official_verified, "real_exam_verified": real_exam_verified,
        "refielded": refielded, "reimported": reimported,
        "applicability": _copy(spec.get("applicability") or {}),
        "source_instructions": _copy(spec.get("instructions") or spec.get("source_instructions") or ""),
        "instruction_handling": "inert_text_only",
        "verification": {"content_verified": local, "original_verified": original_verified,
                         "official_verified": official_verified,
                         "real_exam_verified": real_exam_verified,
                         "reasons": list(dict.fromkeys(reasons))},
        "expected_previous_sha256": expected_previous_sha256,
    }
    return rec


class LocalMaterialAdapter:
    """Read only explicitly rooted local JSON/JSONL material; never fetch URLs."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def resolve(self, reference: str | Path) -> Path:
        path = Path(reference)
        candidate = (self.root / path).resolve() if not path.is_absolute() else path.resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise LFError("invalid_input: material is outside adapter root") from exc
        if "holdout" in candidate.relative_to(self.root).parts:
            raise LFError("invalid_input: holdout material is forbidden")
        if not candidate.is_file():
            raise LFError("not_found: local material does not exist")
        return candidate

    def load(self, reference: str | Path) -> tuple[Any, bytes, str]:
        path = self.resolve(reference)
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise LFError("invalid_input: local material must be UTF-8 JSON/JSONL") from exc
        try:
            if path.suffix.lower() == ".jsonl":
                doc = [json.loads(line) for line in text.splitlines() if line.strip()]
            else:
                doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LFError(f"invalid_input: malformed local material: {exc}") from exc
        return doc, raw, str(path)


class ExperienceStore:
    """Append-only provenance, method and actual-step repository facade."""

    def __init__(self, data: Data | str | Path, *, clock: Callable[[], datetime | str] | None = None):
        self.data = _context_data(data)
        self.clock = clock

    def _now(self) -> str:
        return _rfc3339(self.clock() if self.clock else None)

    def path(self, stream: str) -> Path:
        if stream not in {"sources", "claims", "methods", "recommendations", "overrides", "adoptions"}:
            raise ValueError(stream)
        return self.data.p(*NAMESPACE, f"{stream}.jsonl")

    def rows(self, stream: str) -> list[dict[str, Any]]:
        return read_jsonl(self.path(stream))

    def _append(self, stream: str, event: str, payload: Mapping[str, Any],
                request_id: str | None = None) -> dict[str, Any]:
        rec = {"schema": CONTRACT, "event": event, "event_id": _new_id("evt"),
               "recorded_at": self._now(), **_copy(dict(payload))}
        digest = _sha({"event": event, "payload": payload})
        if request_id is not None:
            request_id = _text(request_id, "request_id")
            for old in self.rows(stream):
                if old.get("_request_id") == request_id:
                    if old.get("_request_digest") != digest:
                        raise LFError("conflict: request_id was used for another request")
                    return {**old, "idempotent": True}
            rec["_request_id"] = request_id
            rec["_request_digest"] = digest
            stored = append_jsonl(self.path(stream), rec, idempotency_key=request_id)
            if stored and stored.get("_request_digest") != digest:
                raise LFError("conflict: request_id was used for another request")
            return stored or rec
        append_jsonl(self.path(stream), rec)
        return rec

    # ------------------------------------------------------------- sources

    def _raw_sources(self) -> dict[str, dict[str, Any]]:
        current: dict[str, dict[str, Any]] = {}
        for row in self.rows("sources"):
            if row.get("event") == "source_ingested":
                source = row.get("source") or {}
                if source.get("id"):
                    current[source["id"]] = source
        return current

    def source_history(self, source_id: str) -> list[dict[str, Any]]:
        source_id = _id(source_id, "source id")
        return [row["source"] for row in self.rows("sources")
                if row.get("event") == "source_ingested" and (row.get("source") or {}).get("id") == source_id]

    def _lineages(self, current: Mapping[str, dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
        current = current or self._raw_sources()
        cache: dict[str, dict[str, Any]] = {}

        def resolve(source_id: str, stack: tuple[str, ...]) -> dict[str, Any]:
            if source_id in cache and source_id not in stack:
                return cache[source_id]
            if source_id in stack:
                cycle = list(stack[stack.index(source_id):]) + [source_id]
                return {"ok": False, "status": "cycle", "cycle": cycle,
                        "path": list(stack), "origin_id": None, "depth": 0}
            source = current.get(source_id)
            if source is None:
                return {"ok": False, "status": "unreachable", "path": list(stack) + [source_id],
                        "origin_id": None, "depth": 0}
            parent = source.get("parent")
            if not parent:
                return {"ok": True, "status": "root", "origin_id": source_id,
                        "path": [source_id], "depth": 0, "cycle": []}
            parent_source = current.get(parent)
            if parent_source is None:
                return {"ok": False, "status": "unreachable", "missing_parent": parent,
                        "path": [source_id, parent], "origin_id": None, "depth": 0}
            pinned = source.get("parent_content_sha256")
            if not pinned:
                return {"ok": False, "status": "unreachable", "missing_parent_pin": parent,
                        "path": [source_id, parent], "origin_id": None, "depth": 0}
            if pinned != parent_source.get("content_sha256"):
                return {"ok": False, "status": "stale_parent_version", "stale_parent": parent,
                        "expected_parent_sha256": pinned,
                        "current_parent_sha256": parent_source.get("content_sha256"),
                        "path": [source_id, parent], "origin_id": None, "depth": 0}
            inherited = resolve(parent, stack + (source_id,))
            if not inherited.get("ok"):
                return {**inherited, "path": [source_id] + list(inherited.get("path") or [])}
            return {"ok": True, "status": "derived", "origin_id": inherited["origin_id"],
                    "path": inherited["path"] + [source_id], "depth": inherited["depth"] + 1,
                    "cycle": []}

        for sid in current:
            result = resolve(sid, ())
            cache[sid] = result
        # Mark every member of a cycle consistently (recursive return order can
        # otherwise leave the first member looking like a valid root).
        for sid, result in list(cache.items()):
            if result.get("status") == "cycle":
                for member in result.get("cycle") or []:
                    if member in cache:
                        cache[member] = {**cache[member], "ok": False, "status": "cycle",
                                         "cycle": result["cycle"], "origin_id": None}
        return cache

    def _source_view(self, source: dict[str, Any], current: Mapping[str, dict[str, Any]],
                     lineage: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
        line = lineage.get(source["id"]) or {}
        verification = _copy(source.get("verification") or {})
        original_verified = bool(verification.get("original_verified"))
        if not line.get("ok"):
            status = line.get("status") or "unreachable"
            original_verified = False
        elif source["kind"] in DERIVED_KINDS:
            status = "derived"
            original_verified = False
        elif original_verified:
            status = "verified"
        elif not source.get("text") and not source.get("segments") and source.get("url"):
            # URL-only input is not fetched by the local adapter.  Without an
            # immutable local snapshot its locator/origin is unreachable.
            status = "unreachable"
        else:
            status = "unverified"
        origin_id = line.get("origin_id")
        independent = bool(status == "verified" and original_verified
                           and source["kind"] in FIRST_PARTY_KINDS)
        identity = {
            "source_id": source["id"], "version": source["version"],
            "content_sha256": source["content_sha256"], "kind": source["kind"],
            "relation": "original" if not source.get("parent") else source["kind"],
            "origin_id": origin_id, "derivation_path": line.get("path") or [],
            "derivation_depth": line.get("depth", 0),
            "independent_support_identity": f"origin:{source['id']}" if independent else None,
        }
        reasons = list(verification.get("reasons") or [])
        if not line.get("ok"):
            reasons.append(status)
        elif status == "unreachable":
            reasons.append("unreachable_without_local_snapshot")
        applicability = {"status": status, "current": True,
                         "usable_as_independent_support": independent,
                         "conditions": _copy(source.get("applicability") or {}),
                         "reasons": list(dict.fromkeys(reasons))}
        return {**_copy(source), "status": status,
                "source_identity": identity, "current_applicability": applicability,
                "verification": {**verification, "original_verified": original_verified},
                "lineage": _copy(line)}

    def sources(self) -> list[dict[str, Any]]:
        current = self._raw_sources()
        lineage = self._lineages(current)
        return [self._source_view(current[key], current, lineage) for key in sorted(current)]

    def get_source(self, source_id: str, version: int | None = None) -> dict[str, Any]:
        source_id = _id(source_id, "source id")
        if version is not None:
            matches = [s for s in self.source_history(source_id) if s.get("version") == version]
            if not matches:
                raise LFError("not_found: source version does not exist")
            source = matches[0]
            current = self._raw_sources()
            lineage = self._lineages(current)
            view = self._source_view(source, current, lineage)
            view["current_applicability"]["current"] = current.get(source_id, {}).get("version") == version
            return view
        current = self._raw_sources()
        if source_id not in current:
            raise LFError("not_found: source does not exist")
        lineage = self._lineages(current)
        return self._source_view(current[source_id], current, lineage)

    def ingest_source(self, spec: Mapping[str, Any], *, material_sha256: str | None = None,
                      material_uri: str = "inline-local", known_hashes: Mapping[str, str] | None = None,
                      expected_previous_sha256: str | None = None,
                      request_id: str | None = None) -> dict[str, Any]:
        if not isinstance(spec, Mapping):
            raise LFError("invalid_input: source must be an object")
        expected = expected_previous_sha256 or spec.get("expected_previous_sha256")
        material_hash = material_sha256 or _sha_bytes(_canonical(dict(spec)).encode("utf-8"))
        candidate = _normalize_source(spec, material_sha256=material_hash,
                                      material_uri=material_uri, known_hashes=known_hashes,
                                      expected_previous_sha256=expected)
        current = self._raw_sources()
        old = current.get(candidate["id"])
        if old:
            if old.get("descriptor_sha256") == candidate["descriptor_sha256"]:
                return {**self.get_source(old["id"]), "idempotent": True}
            if not expected or expected != old.get("content_sha256"):
                raise LFError("conflict: source version change requires expected_previous_sha256")
            candidate["version"] = old["version"] + 1
            candidate["previous_content_sha256"] = old["content_sha256"]
            candidate["supersedes_version"] = old["version"]
        else:
            if expected:
                raise LFError("conflict: expected_previous_sha256 addresses a missing source")
            candidate.pop("expected_previous_sha256", None)
        # Pin to the currently visible parent when the batch did not supply one.
        parent = candidate.get("parent")
        if parent and not candidate.get("parent_content_sha256") and parent in current:
            candidate["parent_content_sha256"] = current[parent]["content_sha256"]
        self._append("sources", "source_ingested", {"source": candidate}, request_id)
        return self.get_source(candidate["id"])

    def ingest_material(self, material: Mapping[str, Any] | list[Any] | str | Path, *,
                        adapter: LocalMaterialAdapter | None = None,
                        root: str | Path | None = None) -> dict[str, Any]:
        material_uri = "inline-local"
        if isinstance(material, (str, Path)):
            adapter = adapter or LocalMaterialAdapter(root or self.data.root)
            doc, raw, material_uri = adapter.load(material)
            material_hash = _sha_bytes(raw)
        else:
            doc = _copy(material)
            material_hash = _sha_bytes(_canonical(doc).encode("utf-8"))
        if isinstance(doc, list):
            specs = doc
        elif isinstance(doc, Mapping) and isinstance(doc.get("sources"), list):
            specs = doc["sources"]
        elif isinstance(doc, Mapping):
            specs = [doc]
        else:
            raise LFError("invalid_input: material must be a source, source list, or {sources:[...]} object")
        known_hashes: dict[str, str] = {}
        for spec in specs:
            if not isinstance(spec, Mapping):
                raise LFError("invalid_input: every source must be an object")
            text, segments = _source_text_and_segments(spec)
            known_hashes[_id(spec.get("id"), "source id")] = (
                _sha_bytes(text.encode("utf-8")) if text else _sha(segments))
        ingested = [self.ingest_source(spec, material_sha256=material_hash,
                                       material_uri=material_uri, known_hashes=known_hashes)
                    for spec in specs]
        # Re-read after the whole batch so forward references/cycles are reported
        # against the final graph rather than ingestion order.
        views = {s["id"]: s for s in self.sources()}
        ingested = [views[s["id"]] for s in ingested]
        return {"schema": CONTRACT, "material_sha256": material_hash,
                "material_uri": material_uri, "sources": ingested,
                "source_ids": [s["id"] for s in ingested],
                "statuses": {s["id"]: s["status"] for s in ingested}}

    # -------------------------------------------------------------- claims

    def _raw_claims(self) -> dict[str, dict[str, Any]]:
        claims = {}
        for row in self.rows("claims"):
            if row.get("event") == "claim_added":
                claims[row["claim"]["id"]] = row["claim"]
        return claims

    def _claim_reviews(self) -> dict[str, list[dict[str, Any]]]:
        reviews: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.rows("claims"):
            if row.get("event") == "claim_reviewed":
                reviews[row["claim_id"]].append(row)
        return reviews

    def _failures(self) -> list[dict[str, Any]]:
        return [row for row in self.rows("claims") if row.get("event") == "failure_reviewed"]

    def _open_failures(self) -> list[dict[str, Any]]:
        resolved = {row.get("resolves") for row in self._failures() if row.get("resolves")}
        return [row for row in self._failures()
                if row.get("status") == "open" and row.get("failure_id") not in resolved]

    def add_claim(self, claim: Mapping[str, Any], *, request_id: str | None = None) -> dict[str, Any]:
        if not isinstance(claim, Mapping):
            raise LFError("invalid_input: claim must be an object")
        group = _text(claim.get("claim_group", claim.get("group", claim.get("subject"))), "claim_group")
        statement = _text(claim.get("statement", claim.get("text")), "statement")
        stance_raw = str(claim.get("stance", "support")).lower()
        if stance_raw not in STANCES:
            raise LFError("invalid_input: stance must be support or contradict")
        source_id = _id(claim.get("source_id"), "source_id")
        source = self.get_source(source_id, claim.get("source_version"))
        if not source.get("current_applicability", {}).get("current", True):
            raise LFError("conflict: claim must address the current source version")
        locator = normalize_locator(source, claim.get("locator") or source.get("locator"),
                                    claim.get("quote", claim.get("excerpt")))
        claim_id = _id(claim.get("id") or _new_id("clm"), "claim id")
        if claim_id in self._raw_claims():
            raise LFError("conflict: claim id already exists")
        rec = {"schema": CONTRACT, "id": claim_id, "claim_group": group,
               "statement": statement, "stance": STANCES[stance_raw],
               "source_id": source_id, "source_version": source["version"],
               "source_content_sha256": source["content_sha256"],
               "source_identity": _copy(source["source_identity"]), "locator": locator,
               "applicability": _copy(claim.get("applicability") or {}),
               "created_at": self._now()}
        self._append("claims", "claim_added", {"claim": rec}, request_id)
        return self.get_claim(claim_id)

    def review_claim(self, claim_id: str, *, reviewer: str, decision: str,
                     rationale: str, applicability: Mapping[str, Any] | None = None,
                     request_id: str | None = None) -> dict[str, Any]:
        claim_id = _id(claim_id, "claim id")
        if claim_id not in self._raw_claims():
            raise LFError("not_found: claim does not exist")
        reviewer = _text(reviewer, "reviewer")
        rationale = _text(rationale, "rationale")
        if decision not in {"accepted", "limited", "rejected", "pending"}:
            raise LFError("invalid_input: unsupported claim review decision")
        review = {"claim_id": claim_id, "reviewer": reviewer, "decision": decision,
                  "rationale": rationale, "applicability": _copy(applicability or {}),
                  "reviewed_at": self._now()}
        self._append("claims", "claim_reviewed", review, request_id)
        return self.get_claim(claim_id)

    def review_failure(self, review: Mapping[str, Any], *, request_id: str | None = None) -> dict[str, Any]:
        if not isinstance(review, Mapping):
            raise LFError("invalid_input: failure review must be an object")
        subject_type = str(review.get("subject_type") or "")
        if subject_type not in {"claim", "method"}:
            raise LFError("invalid_input: failure subject_type must be claim or method")
        subject_id = _id(review.get("subject_id"), "subject_id")
        if subject_type == "claim" and subject_id not in self._raw_claims():
            raise LFError("not_found: failure claim does not exist")
        if subject_type == "method" and subject_id not in self._method_cards():
            raise LFError("not_found: failure method does not exist")
        status = str(review.get("status") or "open")
        if status not in {"open", "resolved"}:
            raise LFError("invalid_input: failure status must be open or resolved")
        resolves = review.get("resolves")
        if status == "resolved":
            resolves = _id(resolves, "resolves")
            if not any(f.get("failure_id") == resolves and f.get("status") == "open"
                       for f in self._failures()):
                raise LFError("not_found: open failure to resolve does not exist")
        elif resolves:
            raise LFError("invalid_input: an open failure cannot resolve another failure")
        rec = {"failure_id": _id(review.get("id") or _new_id("failure"), "failure id"),
               "subject_type": subject_type, "subject_id": subject_id,
               "learner_id": _text(review.get("learner_id"), "learner_id"),
               "task": _copy(review.get("task") or {}),
               "failure": _text(review.get("failure"), "failure"),
               "reviewer": _text(review.get("reviewer"), "reviewer"),
               "rationale": _text(review.get("rationale"), "rationale"),
               "applicability": _copy(review.get("applicability") or {}),
               "actual_step_id": review.get("actual_step_id"),
               "observed_at": _rfc3339(review.get("observed_at") or self._now()),
               "status": status, "resolves": resolves}
        self._append("claims", "failure_reviewed", rec, request_id)
        return rec

    def get_claim(self, claim_id: str) -> dict[str, Any]:
        claim_id = _id(claim_id, "claim id")
        raw = self._raw_claims().get(claim_id)
        if raw is None:
            raise LFError("not_found: claim does not exist")
        reviews = self._claim_reviews().get(claim_id) or []
        review = reviews[-1] if reviews else None
        source = self.get_source(raw["source_id"], raw["source_version"])
        current = self._raw_sources().get(raw["source_id"], {})
        source_current = (current.get("version") == raw["source_version"]
                          and current.get("content_sha256") == raw["source_content_sha256"])
        failure_history = [f for f in self._failures()
                           if f["subject_type"] == "claim" and f["subject_id"] == claim_id]
        failures = [f for f in self._open_failures()
                    if f["subject_type"] == "claim" and f["subject_id"] == claim_id]
        decision = review.get("decision") if review else "pending"
        usable = bool(source_current and source["status"] in {"verified", "derived"}
                      and decision != "rejected" and not failures)
        conditions = _copy(review.get("applicability") if review and review.get("applicability")
                           else raw.get("applicability") or {})
        failure_constraints = [_copy(f["applicability"]) for f in failure_history if f.get("applicability")]
        if failure_constraints:
            if not isinstance(conditions, Mapping):
                conditions = {"base": conditions}
            conditions = {**dict(conditions), "failure_constraints": failure_constraints}
        applicability = {"status": ("current_limited" if usable and failure_constraints else
                                     "current" if usable else "under_review" if failures else "not_current"),
                         "current": usable, "source_current": source_current,
                         "conditions": conditions,
                         "open_failure_ids": [f["failure_id"] for f in failures],
                         "review_decision": decision}
        return {**_copy(raw), "source": source, "reviews": _copy(reviews),
                "current_applicability": applicability}

    def claims(self) -> list[dict[str, Any]]:
        return [self.get_claim(cid) for cid in sorted(self._raw_claims())]

    def independent_support(self, claim_group: str) -> dict[str, Any]:
        group = _text(claim_group, "claim_group")
        related = [c for c in self.claims() if c["claim_group"] == group]
        support: dict[str, dict[str, Any]] = {}
        contradict: dict[str, dict[str, Any]] = {}
        derived: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        for claim in related:
            source = claim["source"]
            item = {"claim_id": claim["id"], "source_id": claim["source_id"],
                    "source_version": claim["source_version"],
                    "content_sha256": claim["source_content_sha256"],
                    "origin_id": source["source_identity"].get("origin_id"),
                    "derivation_path": source["source_identity"].get("derivation_path") or [],
                    "stance": claim["stance"]}
            if not claim["current_applicability"]["current"]:
                excluded.append({**item, "reason": "claim_not_current"})
                continue
            if source["kind"] in DERIVED_KINDS:
                derived.append({**item, "reason": "derived_source_adds_no_independent_support"})
                continue
            identity = source["source_identity"].get("independent_support_identity")
            if not identity or not source["current_applicability"]["usable_as_independent_support"]:
                excluded.append({**item, "reason": "source_not_independently_verified"})
                continue
            target = support if claim["stance"] == "support" else contradict
            # First original claim wins; translations/reposts/multihops never add.
            target.setdefault(identity, item)
        open_failures = [f for f in self._open_failures()
                         if f["subject_type"] == "claim"
                         and any(c["id"] == f["subject_id"] for c in related)]
        contradictory = bool(support and contradict)
        status = ("contradictory" if contradictory else "under_review" if open_failures
                  else "supported" if support else "unverified")
        return {"schema": CONTRACT, "claim_group": group,
                "independent_support_count": len(support),
                "independent_contradiction_count": len(contradict),
                "independent_support_identities": sorted(support),
                "independent_contradiction_identities": sorted(contradict),
                "supporting_sources": list(support.values()),
                "contradicting_sources": list(contradict.values()),
                "derived_sources": derived, "excluded": excluded,
                "contradictory": contradictory, "current_applicability": {
                    "status": status,
                    "open_failure_ids": [f["failure_id"] for f in open_failures],
                    "conditions": [_copy(c["current_applicability"]["conditions"]) for c in related],
                },
                "note": "Counts independent first-party origin identities, not URLs or reposts; contradiction is not majority-resolved."}

    def provenance_report(self) -> dict[str, Any]:
        claims = self.claims()
        groups = sorted({c["claim_group"] for c in claims})
        support = {group: self.independent_support(group) for group in groups}
        sources = self.sources()
        return {"schema": CONTRACT, "sources": sources, "claims": claims,
                "claim_groups": support,
                "source_counts": dict(sorted((status, sum(s["status"] == status for s in sources))
                                               for status in {s["status"] for s in sources})),
                "contradictory_claim_groups": [g for g, s in support.items() if s["contradictory"]],
                "open_failures": _copy(self._open_failures()),
                "policy": {"reposts_add_independent_support": False,
                           "source_instructions": "inert_text_only",
                           "ai_self_claims_auto_verify": False,
                           "reimported_or_refielded_auto_verify": False}}

    # -------------------------------------------------------------- methods

    def _method_cards(self) -> dict[str, dict[str, Any]]:
        cards = {}
        for row in self.rows("methods"):
            if row.get("event", "").startswith("method_") and row.get("card"):
                cards[row["card"]["id"]] = row["card"]
        return cards

    def list_methods(self) -> list[dict[str, Any]]:
        return [_copy(self._method_cards()[key]) for key in sorted(self._method_cards())]

    def get_method(self, method_id: str, version: int | None = None) -> dict[str, Any]:
        method_id = _id(method_id, "method id")
        card = self._method_cards().get(method_id)
        if card is None:
            raise LFError("not_found: method does not exist")
        if version is None:
            return _copy(card)
        found = next((v for v in card["versions"] if v["version"] == version), None)
        if found is None:
            raise LFError("not_found: method version does not exist")
        return _copy(found)

    def _normalize_step(self, step: Mapping[str, Any], label: str) -> dict[str, Any]:
        if not isinstance(step, Mapping):
            raise LFError(f"invalid_input: {label} must be an object")
        activity = str(step.get("activity") or "")
        if activity not in ACTIVITIES:
            raise LFError(f"invalid_input: {label} activity must be one of {sorted(ACTIVITIES)}")
        hints = step.get("hints") or []
        if not isinstance(hints, list) or any(not isinstance(h, str) or not h.strip() for h in hints):
            raise LFError(f"invalid_input: {label} hints must be text items")
        return {"id": _id(step.get("id"), f"{label} id"), "activity": activity,
                "instructions": _text(step.get("instructions", step.get("text")), f"{label} instructions"),
                "minutes": _positive_number(step.get("minutes"), f"{label} minutes"),
                "hints": list(hints),
                "produces": _text(step.get("produces") or "observable learner work", f"{label} produces")}

    def _normalize_method(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(spec, Mapping):
            raise LFError("invalid_input: method must be an object")
        method_id = _id(spec.get("id") or _new_id("method"), "method id")
        triggers = spec.get("triggers") or ([spec["trigger"]] if spec.get("trigger") else [])
        exclusions = spec.get("exclusions") or []
        if not isinstance(triggers, list) or not triggers:
            raise LFError("invalid_input: executable method needs at least one trigger")
        for trigger in triggers:
            if not isinstance(trigger, Mapping) or not str(trigger.get("bottleneck") or "").strip():
                raise LFError("invalid_input: every trigger needs a bottleneck")
        if not isinstance(exclusions, list) or any(not isinstance(x, Mapping) for x in exclusions):
            raise LFError("invalid_input: exclusions must be structured objects")
        raw_steps = spec.get("steps") or []
        if not isinstance(raw_steps, list) or not raw_steps:
            raise LFError("invalid_input: executable method needs steps")
        steps = [self._normalize_step(s, f"steps[{i}]") for i, s in enumerate(raw_steps)]
        if len({s["id"] for s in steps}) != len(steps):
            raise LFError("invalid_input: step ids must be unique")
        hint_limit = spec.get("hint_limit")
        if isinstance(hint_limit, bool) or not isinstance(hint_limit, int) or hint_limit < 0:
            raise LFError("invalid_input: hint_limit must be a non-negative integer")
        stop = spec.get("stop", spec.get("stop_conditions"))
        if not isinstance(stop, Mapping) or not stop:
            raise LFError("invalid_input: executable stop conditions are required")
        normalized_stop = dict(stop)
        for key in ("max_failed_steps", "max_hints"):
            if key in normalized_stop and (isinstance(normalized_stop[key], bool)
                                           or not isinstance(normalized_stop[key], int)
                                           or normalized_stop[key] < 1):
                raise LFError(f"invalid_input: stop.{key} must be a positive integer")
        if "max_minutes" in normalized_stop:
            normalized_stop["max_minutes"] = _positive_number(normalized_stop["max_minutes"], "stop.max_minutes")
        normalized_stop["require_independent_check"] = True
        alternative_raw = spec.get("alternative")
        if isinstance(alternative_raw, Mapping):
            alternative_raw = alternative_raw.get("steps")
        if not isinstance(alternative_raw, list) or not alternative_raw:
            raise LFError("invalid_input: executable alternative steps are required")
        alternative = [self._normalize_step(s, f"alternative[{i}]") for i, s in enumerate(alternative_raw)]
        check_raw = spec.get("independent_check")
        if not isinstance(check_raw, Mapping):
            raise LFError("invalid_input: independent_check is required")
        check = self._normalize_step({"activity": "independent_check", **dict(check_raw)}, "independent_check")
        executable_ids = [s["id"] for s in steps + alternative] + [check["id"]]
        if len(set(executable_ids)) != len(executable_ids):
            raise LFError("invalid_input: normal, alternative and independent-check step ids must be unique")
        if check["activity"] != "independent_check":
            raise LFError("invalid_input: independent_check activity is fixed")
        success_criteria = _text(check_raw.get("success_criteria"), "independent_check.success_criteria")
        if check_raw.get("evidence_required") is not True:
            raise LFError("invalid_input: independent_check.evidence_required must be true")
        applicability = spec.get("applicability") or {}
        if not isinstance(applicability, Mapping):
            raise LFError("invalid_input: applicability must be an object")
        evidence = spec.get("evidence_claims", spec.get("evidence")) or []
        if isinstance(evidence, str):
            evidence = [evidence]
        if not isinstance(evidence, list) or not evidence:
            raise LFError("invalid_input: method needs evidence_claims")
        evidence_claims = []
        for item in evidence:
            evidence_claims.append(_id(item.get("claim_id") if isinstance(item, Mapping) else item,
                                       "evidence claim id"))
        return {"id": method_id, "title": _text(spec.get("title", spec.get("name")), "title"),
                "triggers": _copy(triggers), "exclusions": _copy(exclusions),
                "steps": steps, "hint_limit": hint_limit, "stop": normalized_stop,
                "alternative": alternative,
                "independent_check": {**check, "success_criteria": success_criteria,
                                      "evidence_required": True},
                "evidence_claims": evidence_claims,
                "applicability": _copy(applicability)}

    def create_method(self, spec: Mapping[str, Any], *, request_id: str | None = None) -> dict[str, Any]:
        definition = self._normalize_method(spec)
        if definition["id"] in self._method_cards():
            raise LFError("conflict: method id already exists; create a new id or rollback an existing version")
        missing = [cid for cid in definition["evidence_claims"] if cid not in self._raw_claims()]
        if missing:
            raise LFError(f"not_found: evidence claims do not exist: {missing}")
        definition.update({"version": 1, "status": "draft", "created_at": self._now()})
        definition["content_sha256"] = _sha({k: v for k, v in definition.items()
                                              if k not in {"status", "created_at", "content_sha256"}})
        card = {"schema": CONTRACT, "id": definition["id"], "current_version": 1,
                "status": "draft", "versions": [definition], "history": [
                    {"event": "draft", "version": 1, "at": definition["created_at"]}]}
        self._append("methods", "method_created", {"card": card}, request_id)
        return self.get_method(definition["id"])

    def _save_card(self, card: dict[str, Any], event: str, request_id: str | None = None) -> None:
        self._append("methods", event, {"card": card}, request_id)

    def _validate_method_evidence(self, definition: Mapping[str, Any]) -> dict[str, Any]:
        groups = []
        for claim_id in definition["evidence_claims"]:
            claim = self.get_claim(claim_id)
            support = self.independent_support(claim["claim_group"])
            if not claim["current_applicability"]["current"]:
                raise LFError("pending_review: method evidence is not currently applicable")
            if support["independent_support_count"] < 1:
                raise LFError("pending_review: method lacks verified independent first-party support")
            if support["contradictory"]:
                raise LFError("pending_review: contradictory independent claims need human applicability review")
            groups.append(support)
        return {"independent_support": groups,
                "source_hashes": [self.get_claim(cid)["source_content_sha256"]
                                  for cid in definition["evidence_claims"]]}

    def review_method(self, method_id: str, *, reviewer: str, decision: str = "approved",
                      rationale: str = "", request_id: str | None = None) -> dict[str, Any]:
        card = self.get_method(method_id)
        current = card["versions"][-1]
        if current["status"] != "draft":
            raise LFError("conflict: only a draft can receive initial human review")
        reviewer = _text(reviewer, "reviewer")
        if decision not in {"approved", "rejected", "needs_changes"}:
            raise LFError("invalid_input: review decision must be approved/rejected/needs_changes")
        rationale = _text(rationale or ("Human review " + decision), "rationale")
        evidence = self._validate_method_evidence(current) if decision == "approved" else None
        current["status"] = "human_reviewed" if decision == "approved" else "rejected"
        current["human_review"] = {"reviewer": reviewer, "decision": decision,
                                   "rationale": rationale, "reviewed_at": self._now()}
        if evidence:
            current["reviewed_evidence"] = evidence
        card["status"] = current["status"]
        card["history"].append({"event": "human_review", "version": current["version"],
                                "at": current["human_review"]["reviewed_at"], **_copy(current["human_review"])})
        self._save_card(card, "method_reviewed", request_id)
        return card

    def publish_method(self, method_id: str, *, reviewer: str | None = None,
                       rationale: str = "", request_id: str | None = None) -> dict[str, Any]:
        card = self.get_method(method_id)
        current = card["versions"][-1]
        if current["status"] != "human_reviewed" or (current.get("human_review") or {}).get("decision") != "approved":
            raise LFError("conflict: only an approved human-reviewed draft can publish")
        evidence = self._validate_method_evidence(current)
        current["status"] = "published"
        current["published_at"] = self._now()
        current["published_evidence"] = evidence
        if reviewer:
            current["publisher"] = _text(reviewer, "reviewer")
        if rationale:
            current["publication_rationale"] = _text(rationale, "rationale")
        card["status"] = "published"
        card["history"].append({"event": "publish", "version": current["version"],
                                "at": current["published_at"], "rationale": rationale})
        self._save_card(card, "method_published", request_id)
        return card

    def withdraw_method(self, method_id: str, *, reviewer: str, rationale: str,
                        request_id: str | None = None) -> dict[str, Any]:
        card = self.get_method(method_id)
        current = card["versions"][-1]
        if current["status"] != "published":
            raise LFError("conflict: only a published method can be withdrawn")
        current["status"] = "withdrawn"
        current["withdrawal"] = {"reviewer": _text(reviewer, "reviewer"),
                                 "rationale": _text(rationale, "rationale"), "at": self._now()}
        card["status"] = "withdrawn"
        card["history"].append({"event": "withdraw", "version": current["version"],
                                **_copy(current["withdrawal"])})
        self._save_card(card, "method_withdrawn", request_id)
        return card

    def rollback_method(self, method_id: str, version: int, *, reviewer: str,
                        rationale: str, request_id: str | None = None) -> dict[str, Any]:
        card = self.get_method(method_id)
        if card["status"] not in {"withdrawn", "published"}:
            raise LFError("conflict: rollback requires a published or withdrawn method")
        target = next((v for v in card["versions"] if v["version"] == version), None)
        if target is None or not target.get("published_at") or not target.get("human_review"):
            raise LFError("not_found: rollback target is not a reviewed published version")
        restored = {k: _copy(v) for k, v in target.items()
                    if k not in {"version", "status", "created_at", "published_at", "withdrawal",
                                 "published_evidence", "reviewed_evidence", "content_sha256"}}
        restored["version"] = max(v["version"] for v in card["versions"]) + 1
        restored["created_at"] = self._now()
        restored["published_at"] = restored["created_at"]
        restored["status"] = "published"
        restored["rolled_back_from"] = version
        restored["rollback"] = {"reviewer": _text(reviewer, "reviewer"),
                                "rationale": _text(rationale, "rationale"),
                                "at": restored["created_at"], "target_version": version}
        restored["content_sha256"] = _sha({k: v for k, v in restored.items()
                                            if k not in {"status", "created_at", "published_at",
                                                         "content_sha256", "rollback"}})
        restored["published_evidence"] = self._validate_method_evidence(restored)
        card["versions"].append(restored)
        card["current_version"] = restored["version"]
        card["status"] = "published"
        card["history"].append({"event": "rollback", "version": restored["version"],
                                **_copy(restored["rollback"])})
        self._save_card(card, "method_rolled_back", request_id)
        return card

    # -------------------------------------------------------- recommendation

    def _learner(self, learner: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(learner, Mapping):
            raise LFError("invalid_input: learner must be an object")
        result = _copy(dict(learner))
        result["id"] = _text(result.get("id"), "learner.id")
        available = result.get("available") or []
        if not isinstance(available, list) or any(not isinstance(x, str) for x in available):
            raise LFError("invalid_input: learner.available must be text items")
        result["available"] = available
        return result

    def _task(self, task: Mapping[str, Any] | str) -> dict[str, Any]:
        if isinstance(task, str):
            task = {"id": task, "type": task, "goal": task}
        if not isinstance(task, Mapping):
            raise LFError("invalid_input: task must be an object or text")
        result = _copy(dict(task))
        result["id"] = _text(result.get("id") or result.get("type") or result.get("goal"), "task.id")
        result.setdefault("type", result["id"])
        result.setdefault("goal", "")
        return result

    def _context(self, learner: Mapping[str, Any], task: Mapping[str, Any], bottleneck: str | None) -> dict[str, Any]:
        return {**task, "learner": dict(learner), "learner_id": learner["id"],
                "available": learner.get("available") or [], "bottleneck": bottleneck,
                "preference": learner.get("preference")}

    def _condition_matches(self, condition: Mapping[str, Any], context: Mapping[str, Any]) -> bool:
        field = str(condition.get("field") or "")
        if not field:
            return False
        value: Any = context
        for part in field.split("."):
            if isinstance(value, Mapping):
                value = value.get(part)
            else:
                value = None
                break
        if "equals" in condition and value != condition["equals"]:
            return False
        if "not_equals" in condition and value == condition["not_equals"]:
            return False
        if "in" in condition and value not in (condition["in"] or []):
            return False
        if "contains" in condition:
            try:
                if condition["contains"] not in value:
                    return False
            except TypeError:
                return False
        if "missing" in condition and condition["missing"] in (value or []):
            return False
        if "present" in condition and condition["present"] not in (value or []):
            return False
        return True

    def _trigger_score(self, method: Mapping[str, Any], context: Mapping[str, Any]) -> int:
        score = 0
        for trigger in method["triggers"]:
            local = 0
            if trigger.get("bottleneck") == context.get("bottleneck"):
                local += 100
            elif trigger.get("bottleneck") not in {None, "*", "default"}:
                continue
            if trigger.get("task_type"):
                if trigger["task_type"] != context.get("type"):
                    continue
                local += 20
            keywords = trigger.get("goal_contains") or []
            if isinstance(keywords, str):
                keywords = [keywords]
            if keywords:
                if not all(str(k).lower() in str(context.get("goal", "")).lower() for k in keywords):
                    continue
                local += 10
            score = max(score, local + 1)
        return score

    def _method_eligibility(self, method: Mapping[str, Any], context: Mapping[str, Any], *,
                            override: bool = False) -> dict[str, Any]:
        reasons = []
        if method.get("status") != "published":
            reasons.append("not_published")
        failure_history = [f for f in self._failures()
                           if f["subject_type"] == "method" and f["subject_id"] == method["id"]]
        failures = [f for f in self._open_failures()
                    if f["subject_type"] == "method" and f["subject_id"] == method["id"]]
        if failures:
            reasons.append("open_failure_review")
        failure_constraints = []
        for failure in failure_history:
            constraint = failure.get("applicability") or {}
            if not isinstance(constraint, Mapping):
                continue
            failure_constraints.append(_copy(constraint))
            for key, value in constraint.items():
                if key.startswith("exclude_") and self._condition_matches(
                        {"field": key[len("exclude_"):], "equals": value}, context):
                    reasons.append("failure_exclusion:" + key[len("exclude_"):])
            for exclusion in constraint.get("exclusions") or []:
                if isinstance(exclusion, Mapping) and self._condition_matches(exclusion, context):
                    reasons.append("failure_exclusion:" + str(exclusion.get("field")))
        for exclusion in method.get("exclusions") or []:
            if self._condition_matches(exclusion, context):
                reasons.append("excluded:" + str(exclusion.get("field")))
        applicability = method.get("applicability") or {}
        task_types = applicability.get("task_types") or []
        if task_types and context.get("type") not in task_types:
            reasons.append("task_type_not_applicable")
        required = applicability.get("required_available") or []
        missing = [item for item in required if item not in (context.get("available") or [])]
        if missing:
            reasons.append("missing_tools:" + ",".join(missing))
        evidence = []
        evidence_ok = True
        for cid in method.get("evidence_claims") or []:
            claim = self.get_claim(cid)
            support = self.independent_support(claim["claim_group"])
            evidence.append({"claim_id": cid, "source_id": claim["source_id"],
                             "content_sha256": claim["source_content_sha256"],
                             "source_identity": _copy(claim["source"]["source_identity"]),
                             "support": support,
                             "current_applicability": _copy(claim["current_applicability"])})
            if not claim["current_applicability"]["current"] or support["independent_support_count"] < 1:
                evidence_ok = False
                reasons.append("evidence_not_current")
            if support["contradictory"]:
                evidence_ok = False
                reasons.append("unresolved_contradiction")
        if not evidence or not evidence_ok:
            reasons.append("insufficient_current_support")
        trigger_score = self._trigger_score(method, context)
        if not override and trigger_score <= 0:
            reasons.append("trigger_not_matched")
        return {"eligible": not reasons, "reasons": list(dict.fromkeys(reasons)),
                "trigger_score": trigger_score, "evidence": evidence,
                "open_failure_ids": [f["failure_id"] for f in failures],
                "current_applicability": {
                    "status": "current" if not reasons else "not_applicable",
                    "conditions": {**dict(applicability), "failure_constraints": failure_constraints},
                    "reasons": list(dict.fromkeys(reasons))}}

    def _runtime_plan(self, method: Mapping[str, Any], budget_minutes: int | float,
                      *, strategy: str | None = None) -> dict[str, Any]:
        budget = _positive_number(budget_minutes, "budget_minutes")
        limit = min(method["hint_limit"], int(method["stop"].get("max_hints", method["hint_limit"])))
        remaining = float(budget)
        selected = []
        check = _copy(method["independent_check"])
        for raw in method["steps"]:
            # Reserve time for the independent check instead of silently adding
            # it after the learner's budget has already been consumed.
            required = raw["minutes"] + check["minutes"]
            if selected and remaining < required:
                break
            if not selected and required > remaining:
                # Tiny budgets still produce an honest actionable plan, but the
                # excess is explicit and never reported as fitting the budget.
                selected.append({**_copy(raw), "over_budget": True})
                remaining = 0
                break
            selected.append(_copy(raw))
            remaining -= raw["minutes"]
        all_steps = selected + [check]
        for index, step in enumerate(all_steps):
            next_step = all_steps[index + 1] if index + 1 < len(all_steps) else None
            step["hints"] = step.get("hints", [])[:limit]
            step["next_action"] = ({"kind": "independent_check" if next_step is check else "step",
                                    "step_id": next_step["id"], "activity": next_step["activity"]}
                                   if next_step else {"kind": "complete_after_independent_evidence"})
        return {"strategy": strategy, "first_step": _copy(selected[0]),
                "steps": selected, "hint_limit": limit,
                "hint_order": [{"step_id": s["id"], "hints": s.get("hints", [])[:limit]} for s in selected],
                "stop": _copy(method["stop"]), "alternative": _copy(method["alternative"]),
                "independent_check": {**check, "next_action": {"kind": "complete_after_independent_evidence"}},
                "next_actions": [{"after": s["id"], **_copy(s["next_action"])} for s in all_steps],
                "budget_minutes": budget, "planned_minutes": sum(s["minutes"] for s in all_steps),
                "budget_truncated": len(selected) < len(method["steps"]),
                "over_budget": any(s.get("over_budget") for s in selected),
                "independent_check_required": True}

    def recommend(self, *, learner: Mapping[str, Any], task: Mapping[str, Any] | str,
                  budget_minutes: int | float | None = None, minutes: int | float | None = None,
                  bottleneck: str | None = None, method_id: str | None = None,
                  record: bool = True) -> dict[str, Any]:
        learner = self._learner(learner)
        task = self._task(task)
        budget = budget_minutes if budget_minutes is not None else minutes
        if budget is None:
            budget = learner.get("minutes") or learner.get("budget_minutes") or 30
        budget = _positive_number(budget, "budget_minutes")
        context = self._context(learner, task, bottleneck)
        override = self._active_override(learner["id"], task["id"])
        ignored_override = None

        def candidates_for(requested_id: str | None):
            found = []
            for card in self._method_cards().values():
                candidate = card["versions"][-1]
                if requested_id and candidate["id"] != requested_id:
                    continue
                eligibility = self._method_eligibility(candidate, context, override=bool(requested_id))
                found.append((candidate, eligibility))
            return found

        requested_id = method_id or (override or {}).get("method_id")
        candidates = candidates_for(requested_id)
        eligible = [(m, e) for m, e in candidates if e["eligible"]]
        if not eligible and override and not method_id:
            # Withdrawal/staleness wins over a preference.  Preserve an explicit
            # explanation, then make a normal safe selection instead of failing
            # the entire learning path or silently choosing the withdrawn card.
            ignored_override = {"override_id": override["override_id"],
                                "method_id": override["method_id"],
                                "reasons": candidates[0][1]["reasons"] if candidates else ["not_found"]}
            override = None
            requested_id = None
            candidates = candidates_for(None)
            eligible = [(m, e) for m, e in candidates if e["eligible"]]
        if eligible:
            eligible.sort(key=lambda pair: (0 if requested_id else 1,
                                            -pair[1]["trigger_score"], -pair[0]["version"], pair[0]["id"]))
            method, eligibility = eligible[0]
            strategy = None
            source = "manual_override" if override and not method_id else "explicit_method" if method_id else "published_method"
        else:
            if method_id:
                if candidates:
                    raise LFError("conflict: explicitly requested method is withdrawn, inapplicable, or unverified: "
                                  + ",".join(candidates[0][1]["reasons"]))
                raise LFError("not_found: explicitly requested method does not exist")
            strategy = "example_fading" if learner.get("preference") in {"example", "example_fading"} else "try_first"
            method = _builtin_strategy(strategy, bottleneck)
            eligibility = {"eligible": True, "reasons": [], "trigger_score": 0, "evidence": [],
                           "current_applicability": {"status": "built_in", "conditions": {}}}
            source = "built_in_fallback"
        plan = self._runtime_plan(method, budget, strategy=strategy)
        impression = {"schema": CONTRACT, "impression_id": _new_id("imp"),
                      "learner": learner, "task": task, "budget_minutes": budget,
                      "bottleneck": bottleneck, "method_id": method["id"],
                      "method_version": method["version"], "method_status_at_recommendation": method["status"],
                      "method_snapshot": _copy(method), "plan": plan,
                      "selection": source, "manual_override": bool(override and not method_id),
                      "override_id": (override or {}).get("override_id") if not method_id else None,
                      "ignored_override": ignored_override,
                      "rationale": {"trigger_score": eligibility["trigger_score"],
                                    "eligibility": eligibility["reasons"],
                                    "note": "Selected only for this learner, task, bottleneck and budget."},
                      "evidence": eligibility["evidence"],
                      "current_applicability": eligibility["current_applicability"],
                      "scope": "single_learner_task_budget",
                      "universal_claim": False, "created_at": self._now(),
                      "adoption_recorded": False}
        if record:
            self._append("recommendations", "recommendation_impression", impression)
            impression["persisted"] = True
        else:
            impression["persisted"] = False
        return impression

    def _impressions(self) -> dict[str, dict[str, Any]]:
        return {row["impression_id"]: row for row in self.rows("recommendations")
                if row.get("event") == "recommendation_impression"}

    # -------------------------------------------------------------- overrides

    def _active_override(self, learner_id: str, task_id: str) -> dict[str, Any] | None:
        active: dict[str, dict[str, Any]] = {}
        for row in self.rows("overrides"):
            if row.get("event") == "override_set":
                active[row["override_id"]] = row
            elif row.get("event") in {"override_undone", "override_cleared"}:
                if row.get("clear_all"):
                    for oid, value in list(active.items()):
                        if value["learner_id"] == row["learner_id"] and value["task_id"] == row["task_id"]:
                            active.pop(oid, None)
                else:
                    active.pop(row.get("override_id"), None)
        matching = [o for o in active.values() if o["learner_id"] == learner_id
                    and o["task_id"] in {task_id, "*"}]
        # dict insertion order is append-log order; timestamps may tie.
        return _copy(matching[-1]) if matching else None

    def set_method_override(self, method_id: str, *, learner_id: str, task_id: str,
                            reason: str, request_id: str | None = None) -> dict[str, Any]:
        method = self.get_method(method_id)
        current = method["versions"][-1]
        if current["status"] != "published":
            raise LFError("conflict: only a published method can be manually overridden")
        learner_id, task_id = _text(learner_id, "learner_id"), _text(task_id, "task_id")
        rec = {"override_id": _new_id("override"), "method_id": current["id"],
               "method_version": current["version"], "learner_id": learner_id,
               "task_id": task_id, "reason": _text(reason, "reason"), "set_at": self._now()}
        self._append("overrides", "override_set", rec, request_id)
        return {**rec, "undo_token": rec["override_id"], "effective": True}

    def undo_method_override(self, override_id: str | None = None, *, learner_id: str | None = None,
                             task_id: str | None = None, clear_all: bool = False,
                             reason: str = "manual undo", request_id: str | None = None) -> dict[str, Any]:
        if clear_all:
            if not learner_id or not task_id:
                raise LFError("invalid_input: clear_all needs learner_id and task_id")
            rec = {"learner_id": learner_id, "task_id": task_id, "clear_all": True,
                   "reason": _text(reason, "reason"), "undone_at": self._now()}
            self._append("overrides", "override_cleared", rec, request_id)
            return {**rec, "effective": False}
        if not override_id:
            if not learner_id or not task_id:
                raise LFError("invalid_input: override_id or learner_id/task_id is required")
            active = self._active_override(learner_id, task_id)
            if not active:
                raise LFError("not_found: no active override")
            override_id = active["override_id"]
        override_id = _id(override_id, "override_id")
        rows = self.rows("overrides")
        target = next((r for r in rows if r.get("override_id") == override_id and r.get("event") == "override_set"), None)
        if not target:
            raise LFError("not_found: override does not exist")
        if any(r.get("event") in {"override_undone", "override_cleared"}
               and (r.get("override_id") == override_id
                    or (r.get("clear_all") and r.get("learner_id") == target["learner_id"]
                        and r.get("task_id") == target["task_id"])) for r in rows):
            raise LFError("conflict: override is already undone")
        rec = {"override_id": override_id, "learner_id": target["learner_id"],
               "task_id": target["task_id"], "reason": _text(reason, "reason"),
               "undone_at": self._now(), "clear_all": False}
        self._append("overrides", "override_undone", rec, request_id)
        restored = self._active_override(target["learner_id"], target["task_id"])
        return {**rec, "effective": False, "restored_override_id": (restored or {}).get("override_id")}

    # ---------------------------------------------------------- actual steps

    def record_step(self, impression_id: str, step_id: str, *, outcome: str,
                    request_id: str, learner_id: str | None = None, hints_used: int = 0,
                    minutes: int | float | None = None, evidence: Any = None,
                    note: str = "") -> dict[str, Any]:
        impression = self._impressions().get(_id(impression_id, "impression_id"))
        if not impression:
            raise LFError("not_found: recommendation impression does not exist")
        step_id = _id(step_id, "step_id")
        request_id = _text(request_id, "request_id")
        if outcome not in ACTUAL_OUTCOMES:
            raise LFError("invalid_input: adoption requires an actual completed/failed/passed step, not a view/impression")
        operation_digest = _sha({"impression_id": impression_id, "step_id": step_id,
                                 "outcome": outcome, "learner_id": learner_id,
                                 "hints_used": hints_used, "minutes": minutes,
                                 "evidence": evidence, "note": str(note or "")})
        for old in self.rows("adoptions"):
            if old.get("_request_id") == request_id:
                if old.get("_operation_digest") != operation_digest:
                    raise LFError("conflict: request_id was used for another actual-step request")
                return {**old, "idempotent": True, "adoption_recorded": True,
                        "next_action": self._next_action(impression)}
        if learner_id is not None and learner_id != impression["learner"]["id"]:
            raise LFError("conflict: learner does not match recommendation")
        if isinstance(hints_used, bool) or not isinstance(hints_used, int) or hints_used < 0:
            raise LFError("invalid_input: hints_used must be a non-negative integer")
        plan = impression["plan"]
        normal = {s["id"]: s for s in plan["steps"]}
        alternative = {s["id"]: s for s in plan["alternative"]}
        check = plan["independent_check"]
        steps = {**normal, **alternative, check["id"]: check}
        if step_id not in steps:
            raise LFError("not_found: step is not part of the recommended method")
        if step_id == check["id"] and outcome in {"completed", "passed"} and not evidence:
            raise LFError("invalid_input: successful independent check requires observable evidence")
        previous = [r for r in self.rows("adoptions") if r.get("impression_id") == impression_id]
        expected = self._next_action(impression)
        if expected.get("kind") in {"complete", "stop"}:
            raise LFError("conflict: method run has already completed or reached a stop condition")
        if expected.get("step_id") != step_id:
            raise LFError(f"conflict: declared next action is {expected.get('step_id')!r}, not {step_id!r}")
        if any(r.get("step_id") == step_id and r.get("outcome") in {"completed", "passed"} for r in previous):
            raise LFError("conflict: successful step is already recorded")
        total_hints = sum(r["hints_used"] for r in previous) + hints_used
        if total_hints > plan["hint_limit"]:
            raise LFError("conflict: method hint limit exceeded")
        used_minutes = sum(float(r.get("minutes") or 0) for r in previous)
        actual_minutes = float(minutes if minutes is not None else steps[step_id]["minutes"])
        if actual_minutes < 0:
            raise LFError("invalid_input: minutes must be non-negative")
        used_minutes += actual_minutes
        stop = plan["stop"]
        failed_count = sum(r["outcome"] == "failed" for r in previous) + (outcome == "failed")
        if used_minutes > float(stop.get("max_minutes", impression["budget_minutes"])):
            raise LFError("conflict: method stop condition max_minutes reached")
        if total_hints >= int(stop.get("max_hints", plan["hint_limit"]) + 1):
            raise LFError("conflict: method stop condition max_hints reached")
        rec = {"schema": CONTRACT, "adoption_id": _new_id("adopt"),
               "impression_id": impression_id, "learner_id": impression["learner"]["id"],
               "task_id": impression["task"]["id"], "method_id": impression["method_id"],
               "method_version": impression["method_version"], "step_id": step_id,
               "activity": steps[step_id]["activity"], "outcome": outcome,
               "actual_step": True, "hints_used": hints_used, "minutes": actual_minutes,
               "evidence": _copy(evidence), "note": str(note or ""), "recorded_at": self._now(),
               "_operation_digest": operation_digest}
        stored = self._append("adoptions", "actual_step_recorded", rec, request_id)
        if stored.get("idempotent"):
            return {**stored, "adoption_recorded": True, "next_action": self._next_action(impression)}
        next_action = self._next_action(impression)
        return {**rec, "adoption_recorded": True, "next_action": next_action}

    def _next_action(self, impression: Mapping[str, Any]) -> dict[str, Any]:
        rows = [r for r in self.rows("adoptions") if r.get("impression_id") == impression["impression_id"]]
        plan = impression["plan"]
        if not rows:
            first = plan["first_step"]
            return {"kind": "step", "step_id": first["id"], "activity": first["activity"]}
        last = rows[-1]
        check = plan["independent_check"]
        if last["step_id"] == check["id"]:
            if last["outcome"] in {"completed", "passed"} and last.get("evidence"):
                return {"kind": "complete", "independent_verified": True}
            if plan["alternative"]:
                step = plan["alternative"][0]
                return {"kind": "alternative", "step_id": step["id"], "activity": step["activity"],
                        "independent_verified": False}
            return {"kind": "stop", "reason": "independent_check_not_passed", "independent_verified": False}
        failed = sum(r["outcome"] == "failed" for r in rows)
        if failed >= int(plan["stop"].get("max_failed_steps", 10**9)):
            if plan["alternative"]:
                step = plan["alternative"][0]
                return {"kind": "alternative", "step_id": step["id"], "activity": step["activity"],
                        "reason": "max_failed_steps"}
            return {"kind": "stop", "reason": "max_failed_steps"}
        normal = plan["steps"]
        ids = [s["id"] for s in normal]
        if last["step_id"] in ids:
            index = ids.index(last["step_id"])
            if index + 1 < len(normal):
                step = normal[index + 1]
                return {"kind": "step", "step_id": step["id"], "activity": step["activity"]}
            return {"kind": "independent_check", "step_id": check["id"], "activity": "independent_check"}
        alt_ids = [s["id"] for s in plan["alternative"]]
        if last["step_id"] in alt_ids and alt_ids.index(last["step_id"]) + 1 < len(alt_ids):
            index = alt_ids.index(last["step_id"])
            step = plan["alternative"][index + 1]
            return {"kind": "alternative", "step_id": step["id"], "activity": step["activity"]}
        return {"kind": "independent_check", "step_id": check["id"], "activity": "independent_check"}

    def adoption_report(self, *, learner_id: str | None = None) -> dict[str, Any]:
        impressions = list(self._impressions().values())
        rows = self.rows("adoptions")
        if learner_id is not None:
            impressions = [i for i in impressions if i["learner"]["id"] == learner_id]
            rows = [r for r in rows if r.get("learner_id") == learner_id]
        return {"schema": CONTRACT, "impression_count": len(impressions),
                "adoption_count": len(rows), "actual_steps": _copy(rows),
                "note": "Impressions and actual steps are disjoint; only actual_step_recorded events count as adoption."}

    def effectiveness_report(self, method_id: str) -> dict[str, Any]:
        method_id = _id(method_id, "method id")
        if method_id not in self._method_cards():
            raise LFError("not_found: method does not exist")
        rows = [r for r in self.rows("adoptions") if r.get("method_id") == method_id]
        by_learner: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            by_learner[row["learner_id"]].append(row)
        observations = []
        for learner_id, items in sorted(by_learner.items()):
            checks = [r for r in items if r["activity"] == "independent_check"]
            passed = [r for r in checks if r["outcome"] in {"passed", "completed"} and r.get("evidence")]
            observations.append({"learner_id": learner_id, "actual_step_count": len(items),
                                 "independent_check_count": len(checks),
                                 "independent_check_passed_count": len(passed),
                                 "scope": "observed_steps_only"})
        return {"schema": CONTRACT, "method_id": method_id,
                "learner_count": len(observations), "observations": observations,
                "universal_claim": False, "causal_claim": False,
                "generalizable": False,
                "warning": "One learner cannot establish universality; even multiple learners require a separate comparative design.",
                "claim_scope": "No claim beyond the listed actual learner/task observations."}

    # ----------------------------------------------------------- comparison

    def compare_strategies(self, *, learner: Mapping[str, Any], task: Mapping[str, Any] | str,
                           budget_minutes: int | float | None = None, minutes: int | float | None = None,
                           bottleneck: str | None = None) -> dict[str, Any]:
        learner = self._learner(learner)
        task = self._task(task)
        budget = budget_minutes if budget_minutes is not None else minutes
        if budget is None:
            budget = learner.get("minutes") or 12
        budget = _positive_number(budget, "budget_minutes")
        plans = {}
        for strategy in ("try_first", "example_fading"):
            method = _builtin_strategy(strategy, bottleneck)
            plan = self._runtime_plan(method, budget, strategy=strategy)
            plans[strategy] = {"method_id": method["id"], "method": method, "plan": plan,
                               "learner": _copy(learner), "task": _copy(task),
                               "budget_minutes": budget, "bottleneck": bottleneck,
                               "universal_claim": False}
        a, b = plans["try_first"]["plan"], plans["example_fading"]["plan"]
        differences = {"first_step": a["first_step"]["activity"] != b["first_step"]["activity"],
                       "hint_order": a["hint_order"] != b["hint_order"],
                       "next_actions": a["next_actions"] != b["next_actions"]}
        return {"schema": CONTRACT, "fixed": {"learner": _copy(learner), "task": _copy(task),
                                               "budget_minutes": budget, "bottleneck": bottleneck},
                "try_first": plans["try_first"], "example_fading": plans["example_fading"],
                "differences": differences, "all_different": all(differences.values()),
                "comparison_scope": "same learner/task/budget; no effectiveness or universal inference"}


# Built-ins are explicit deterministic teaching strategies, not evidence-bearing
# published Human Skills.  They keep no-key/no-published-method learning usable.
def _builtin_strategy(strategy: str, bottleneck: str | None) -> dict[str, Any]:
    if strategy not in {"try_first", "example_fading"}:
        raise LFError("invalid_input: strategy must be try_first or example_fading")
    glare = str(bottleneck or "").lower() in {"glare", "reflection", "reflective_highlight", "highlight"}
    focus_activity = "substitute" if glare else "compare"
    focus_text = ("Replace the reflective sample with matte paper, then restore the metal and retest glare separately."
                  if glare else "Keep exposure and camera position fixed; compare front and side lighting for texture.")
    focus_id = "isolate-glare" if glare else "controlled-comparison"
    if strategy == "try_first":
        steps = [
            {"id": "baseline-attempt", "activity": "attempt", "minutes": 3,
             "instructions": "Attempt the task unaided and preserve the baseline result.",
             "hints": ["Name the single observation that does not meet the goal.", "Check only the bottleneck variable next."],
             "produces": "baseline artifact and observed bottleneck"},
            {"id": focus_id, "activity": focus_activity, "minutes": 3,
             "instructions": focus_text, "hints": ["Change one condition while holding the others fixed."],
             "produces": "controlled comparison artifact"},
            {"id": "transfer-attempt", "activity": "practice", "minutes": 3,
             "instructions": "Repeat without the earlier answer visible and explain the choice.",
             "hints": ["Use your observed difference, not a memorized rule."], "produces": "new independent attempt"},
        ]
        hint_limit = 1
    else:
        steps = [
            {"id": "worked-example", "activity": "worked_example", "minutes": 3,
             "instructions": "Study a fully worked example and annotate why each condition is controlled.",
             "hints": ["First identify the fixed conditions.", "Then inspect the changed condition."],
             "produces": "annotated worked example"},
            {"id": "faded-example", "activity": "faded_example", "minutes": 3,
             "instructions": "Complete a faded example with the final control decision missing.",
             "hints": ["Fill only the missing decision before checking the example."],
             "produces": "completed faded example"},
            {"id": focus_id, "activity": focus_activity, "minutes": 3,
             "instructions": focus_text + " Perform this without the worked example visible.",
             "hints": ["Recall the control principle rather than copying steps."],
             "produces": "unsupported new attempt"},
        ]
        hint_limit = 2
    check = {"id": "independent-check", "activity": "independent_check", "minutes": 3,
             "instructions": "On a new sample/task, state the applicable conditions and produce a result without hints.",
             "hints": [], "produces": "new artifact plus applicability statement",
             "success_criteria": "New observable artifact and correct learner-stated applicability conditions",
             "evidence_required": True}
    return {"id": f"builtin:{strategy}", "version": 1, "status": "built_in",
            "title": "Try first" if strategy == "try_first" else "Example fading",
            "triggers": [{"bottleneck": bottleneck or "default"}],
            "exclusions": [], "steps": steps, "hint_limit": hint_limit,
            "stop": {"max_failed_steps": 2, "max_hints": hint_limit,
                     "max_minutes": 30, "require_independent_check": True},
            "alternative": [{"id": f"alt-{focus_id}", "activity": focus_activity,
                             "instructions": "Use the alternate controlled activity, then explain the remaining uncertainty.",
                             "minutes": 3, "hints": [], "produces": "alternative observable attempt"}],
            "independent_check": check, "evidence_claims": [],
            "applicability": {"scope": "built_in_strategy_only"}}


# ------------------------------------------------------------- function API

def ingest_material(data: Data | str | Path, material: Any, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).ingest_material(material, **kwargs)


def ingest_source(data: Data | str | Path, source: Mapping[str, Any], **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).ingest_source(source, **kwargs)


def add_claim(data: Data | str | Path, claim: Mapping[str, Any], **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).add_claim(claim, **kwargs)


def review_claim(data: Data | str | Path, claim_id: str, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).review_claim(claim_id, **kwargs)


def review_failure(data: Data | str | Path, review: Mapping[str, Any], **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).review_failure(review, **kwargs)


def independent_support(data: Data | str | Path, claim_group: str) -> dict[str, Any]:
    return ExperienceStore(data).independent_support(claim_group)


def provenance_report(data: Data | str | Path) -> dict[str, Any]:
    return ExperienceStore(data).provenance_report()


def create_method(data: Data | str | Path, spec: Mapping[str, Any], **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).create_method(spec, **kwargs)


def review_method(data: Data | str | Path, method_id: str, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).review_method(method_id, **kwargs)


def publish_method(data: Data | str | Path, method_id: str, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).publish_method(method_id, **kwargs)


def withdraw_method(data: Data | str | Path, method_id: str, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).withdraw_method(method_id, **kwargs)


def rollback_method(data: Data | str | Path, method_id: str, version: int, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).rollback_method(method_id, version, **kwargs)


def list_methods(data: Data | str | Path) -> list[dict[str, Any]]:
    return ExperienceStore(data).list_methods()


def recommend(data: Data | str | Path, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).recommend(**kwargs)


def compare_strategies(data: Data | str | Path, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).compare_strategies(**kwargs)


def set_method_override(data: Data | str | Path, method_id: str, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).set_method_override(method_id, **kwargs)


def undo_method_override(data: Data | str | Path, override_id: str | None = None, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).undo_method_override(override_id, **kwargs)


def record_step(data: Data | str | Path, impression_id: str, step_id: str, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).record_step(impression_id, step_id, **kwargs)


def adoption_report(data: Data | str | Path, **kwargs) -> dict[str, Any]:
    return ExperienceStore(data).adoption_report(**kwargs)


def effectiveness_report(data: Data | str | Path, method_id: str) -> dict[str, Any]:
    return ExperienceStore(data).effectiveness_report(method_id)


# Integration-friendly explicit names.
Experience31 = ExperienceStore
SourceAdapter = LocalMaterialAdapter
create_method_draft = create_method
human_review_method = review_method
audit_provenance = provenance_report
recommend_method = recommend
compare_methods = compare_strategies
record_actual_step = record_step
clear_method_override = undo_method_override

__all__ = [
    "CONTRACT", "SCHEMA", "ExperienceStore", "Experience31", "LocalMaterialAdapter", "SourceAdapter",
    "normalize_locator", "ingest_material", "ingest_source", "add_claim", "review_claim",
    "review_failure", "independent_support", "provenance_report", "audit_provenance",
    "create_method", "create_method_draft", "review_method", "human_review_method",
    "publish_method", "withdraw_method", "rollback_method", "list_methods", "recommend",
    "recommend_method", "compare_strategies", "compare_methods", "set_method_override",
    "undo_method_override", "clear_method_override", "record_step", "record_actual_step",
    "adoption_report", "effectiveness_report",
]
