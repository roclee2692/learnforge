"""LearnForge Beta stage-7 offline synchronization primitives.

The module is deliberately transport independent.  Two :class:`SyncClient`
objects are logical clients in one repository; each has durable local drafts,
an outbox and a cursor, while the same atomic document holds the shared task
heads and event history.  A real stdio/plugin transport can export the change
objects and deliver confirmations without this module implementing DSH.

Persistence uses :mod:`learnforge.store` locks and atomic writes.  A conflicting
change never replaces a task head: it records base->local and base->remote
 diffs and remains ``conflict`` until :meth:`SyncClient.resolve_conflict` or
:meth:`SyncClient.save_as` is called.

Main API
========

``SyncClient(root, client_id, workspace_id, learner_id, goal_id, ...)``
    ``create_change``/``edit_task``, ``outbox``, ``mark_sent``, ``send_change``,
    ``flush``, ``disconnect``/``reconnect`` and ``status``.

Events and repair
    ``issue_cursor``, ``read_events``, ``ingest_events``, ``pull``, ``resync``,
    ``compact_events``, ``storage_status`` and ``repair_storage``.

Conflicts and deep text links
    ``conflicts``, ``conflict_diffs``, ``choose_conflict``, ``save_as``,
    ``create_text_link``, ``resolve_text_link`` and ``renew_text_link``.

All public records are defensive JSON-compatible copies.  Change, request,
event, cursor and link identifiers are durable and safe to retry.
"""
from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import parse_qs, urlencode, urlsplit

from .store import Data, LFError, atomic_write_text, file_lock

SCHEMA = "learnforge.beta.sync31.v1"
REPOSITORY_SCHEMA = "learnforge.beta.sync31-repository.v1"
DRAFT = "draft"
SENT_PENDING = "sent-pending-confirmation"
SAVED = "saved"
CONFLICT = "conflict"
OUTBOX_STATES = (DRAFT, SENT_PENDING, SAVED, CONFLICT)
DEFAULT_CURSOR_TTL = 15 * 60
DEFAULT_LINK_TTL = 7 * 24 * 3600
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_ACTIVE_OUTBOX = {DRAFT, SENT_PENDING, CONFLICT}
_GAP_REASONS = {"cursor_expired", "event_gap", "cursor_ahead", "invalid_cursor"}

__all__ = [
    "SCHEMA", "DRAFT", "SENT_PENDING", "SAVED", "CONFLICT", "OUTBOX_STATES",
    "SyncError", "OfflineSyncError", "ConflictError", "ControlledClock",
    "SyncClient", "OfflineClient", "SyncRepository", "OfflineSync",
]


# ---------------------------------------------------------------------------
# Actionable errors, validation, JSON and clocks

class SyncError(LFError):
    """Stable machine-readable synchronization failure with a repair action."""

    def __init__(self, reason: str, message: str, action: str, *,
                 code: str = "invalid_input", retryable: bool = False, **details):
        self.reason = reason
        self.code = code
        self.action = action
        self.retryable = bool(retryable)
        self.details = copy.deepcopy(details)
        super().__init__(f"{message} {action}".strip())

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "reason": self.reason, "message": str(self),
                "action": self.action, "repair": self.action,
                "retryable": self.retryable, "details": copy.deepcopy(self.details)}


OfflineSyncError = SyncError
ConflictError = SyncError


def _fail(reason: str, message: str, action: str, *, code: str = "invalid_input",
          retryable: bool = False, **details):
    raise SyncError(reason, message, action, code=code, retryable=retryable, **details)


def _identifier(value: Any, field: str = "id") -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        _fail("invalid_identifier", f"{field} must match {_ID.pattern}.",
              "Use 1-128 letters, digits, dot, underscore, colon or hyphen.", field=field)
    return value


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        _fail("invalid_text", f"{field} must be a string.", "Pass UTF-8 text.", field=field)
    return value


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        _fail("invalid_json", f"Value is not finite JSON data: {exc}.",
              "Use only JSON objects, arrays, strings, finite numbers, booleans and null.")
    raise AssertionError("unreachable")


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _content_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _datetime(value: Any, field: str = "at") -> datetime:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            result = datetime.fromisoformat(raw)
        except ValueError as exc:
            _fail("invalid_timestamp", f"{field} is not RFC 3339: {exc}.",
                  "Use an ISO timestamp with an explicit timezone.", field=field)
    else:
        _fail("invalid_timestamp", f"{field} must be a datetime or RFC 3339 string.",
              "Supply a timezone-aware timestamp.", field=field)
    if result.tzinfo is None or result.utcoffset() is None:
        _fail("timezone_required", f"{field} has no timezone.",
              "Use an explicit UTC offset; do not infer elapsed time from a naive value.", field=field)
    return result.astimezone(timezone.utc)


def _iso(value: Any) -> str:
    return _datetime(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _clock_now(clock: Any = None) -> datetime:
    if clock is None:
        return datetime.now(timezone.utc)
    value = clock.now() if hasattr(clock, "now") else clock()
    return _datetime(value, "clock.now")


class ControlledClock:
    """Small thread-safe injectable clock for deterministic offline tests."""

    def __init__(self, start: Any = None):
        self._lock = threading.RLock()
        self._value = _datetime(start or datetime.now(timezone.utc), "clock.start")

    def now(self) -> datetime:
        with self._lock:
            return self._value

    def __call__(self) -> datetime:
        return self.now()

    def set(self, value: Any) -> datetime:
        with self._lock:
            self._value = _datetime(value, "clock.set")
            return self._value

    def advance(self, delta: timedelta | None = None, **kwargs) -> datetime:
        if delta is not None and kwargs:
            _fail("invalid_clock_delta", "Pass delta or keyword fields, not both.",
                  "For example: clock.advance(seconds=30).")
        if delta is None:
            try:
                delta = timedelta(**kwargs)
            except TypeError as exc:
                _fail("invalid_clock_delta", str(exc), "Use valid timedelta fields.")
        if not isinstance(delta, timedelta):
            _fail("invalid_clock_delta", "delta must be a timedelta.", "Pass a real elapsed interval.")
        with self._lock:
            self._value += delta
            return self._value


# ---------------------------------------------------------------------------
# Text/JSON diffs used by the conflict UI


def _diff_ops(before: str, after: str) -> list[dict[str, Any]]:
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    out = []
    for operation, a0, a1, b0, b1 in matcher.get_opcodes():
        if operation == "equal":
            continue
        out.append({"op": operation, "base_start": a0, "base_end": a1,
                    "side_start": b0, "side_end": b1,
                    "before": before[a0:a1], "after": after[b0:b1]})
    return out


def _unified(before: str, after: str, label: str) -> str:
    return "".join(line if line.endswith("\n") else line + "\n" for line in difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"base", tofile=label, lineterm="\n"))


def _side_diff(base_text: str, side_text: str, label: str) -> dict[str, Any]:
    return {"label": label, "base_sha256": _content_digest(base_text),
            "sha256": _content_digest(side_text), "unified": _unified(base_text, side_text, label),
            "operations": _diff_ops(base_text, side_text)}


def _task_version(task: Mapping[str, Any] | None) -> int:
    return int(task.get("version", 0)) if task else 0


def _task_digest(task: Mapping[str, Any] | None) -> str | None:
    return task.get("sha256") if task else None


# ---------------------------------------------------------------------------
# Durable repository and client implementation

class SyncClient:
    """One durable logical offline client bound to an exact learning scope.

    ``root`` may be a path or :class:`store.Data`.  ``workspace_id``,
    ``learner_id`` and ``goal_id`` are mandatory, not inferred from a link.
    ``max_storage_bytes`` is a caller/device quota; rejected writes leave the
    previous document untouched.  ``cursor_ttl`` is in seconds.
    """

    def __init__(self, root: Any, client_id: str, workspace_id: str,
                 learner_id: str, goal_id: str, *, clock: Any = None,
                 cursor_ttl: int = DEFAULT_CURSOR_TTL,
                 max_storage_bytes: int | None = None):
        self.data = root if isinstance(root, Data) else Data(Path(root).expanduser().resolve())
        self.root = Path(self.data.root).expanduser().resolve()
        self.client_id = _identifier(client_id, "client_id")
        self.workspace_id = _identifier(workspace_id, "workspace_id")
        self.learner_id = _identifier(learner_id, "learner_id")
        self.goal_id = _identifier(goal_id, "goal_id")
        if isinstance(cursor_ttl, bool) or not isinstance(cursor_ttl, int) or cursor_ttl < 1:
            _fail("invalid_cursor_ttl", "cursor_ttl must be a positive integer.", "Choose a lifetime in seconds.")
        if max_storage_bytes is not None and (isinstance(max_storage_bytes, bool)
                                             or not isinstance(max_storage_bytes, int)
                                             or max_storage_bytes < 1):
            _fail("invalid_storage_quota", "max_storage_bytes must be a positive integer or null.",
                  "Set the actual available byte budget.")
        self.clock = clock
        self.cursor_ttl = cursor_ttl
        self.max_storage_bytes = max_storage_bytes
        self.directory = self.data.p("ledger", "beta31", "sync31")
        self.repository_path = self.directory / "repository.json"
        scope = {"workspace_id": self.workspace_id, "learner_id": self.learner_id, "goal_id": self.goal_id}
        self.scope_digest = _digest(scope)
        self.path = self.directory / f"scope-{self.scope_digest[:32]}.json"
        self.repository_id = self._ensure_repository()
        self._ensure_client_document()

    # ------------------------------------------------------------- persistence
    def _now(self) -> datetime:
        return _clock_now(self.clock)

    def _ensure_repository(self) -> str:
        with file_lock(self.repository_path):
            if self.repository_path.exists():
                try:
                    doc = json.loads(self.repository_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                    _fail("corrupt_store", f"Repository sync identity is unreadable: {exc}.",
                          "Restore the repository identity from a verified backup before reconnecting.",
                          code="quarantined", path=str(self.repository_path))
                if (not isinstance(doc, dict) or doc.get("schema") != REPOSITORY_SCHEMA
                        or not _ID.fullmatch(str(doc.get("repository_id", "")))):
                    _fail("corrupt_store", "Repository sync identity is invalid.",
                          "Restore a valid repository identity; do not relink another learner's data.",
                          code="quarantined", path=str(self.repository_path))
                return doc["repository_id"]
            rid = _new_id("repo")
            doc = {"schema": REPOSITORY_SCHEMA, "repository_id": rid,
                   "created_at": _iso(self._now())}
            atomic_write_text(self.repository_path, _canonical(doc) + "\n")
            return rid

    def _new_state(self) -> dict[str, Any]:
        now = _iso(self._now())
        return {
            "schema": SCHEMA, "repository_id": self.repository_id,
            "workspace_id": self.workspace_id, "learner_id": self.learner_id,
            "goal_id": self.goal_id, "created_at": now, "updated_at": now,
            "revision": 0, "tasks": {}, "changes": {}, "clients": {},
            "server_received": {}, "events": [], "next_event_seq": 1,
            "compacted_through": 0, "cursors": {}, "requests": {},
            "conflicts": {}, "links": {},
        }

    def _validate_state(self, state: Any) -> dict[str, Any]:
        if not isinstance(state, dict) or state.get("schema") != SCHEMA:
            _fail("corrupt_store", "Sync state has an unsupported or missing schema.",
                  "Preserve the file and restore/rebuild it from validated change history.",
                  code="quarantined", path=str(self.path))
        expected = {"repository_id": self.repository_id, "workspace_id": self.workspace_id,
                    "learner_id": self.learner_id, "goal_id": self.goal_id}
        for key, value in expected.items():
            if state.get(key) != value:
                _fail("scope_mismatch", f"Sync state {key} does not match this client.",
                      "Open the originally bound repository/workspace/learner/goal.", code="permission_denied",
                      field=key, expected=value, actual=state.get(key))
        for key in ("tasks", "changes", "clients", "server_received", "cursors", "requests",
                    "conflicts", "links"):
            if not isinstance(state.get(key), dict):
                _fail("corrupt_store", f"Sync state field {key} is not an object.",
                      "Restore a valid atomic snapshot before applying more events.", code="quarantined")
        if not isinstance(state.get("events"), list):
            _fail("corrupt_store", "Sync event history is not a list.",
                  "Restore a valid snapshot and then full-resync clients.", code="quarantined")
        return state

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._new_state()
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            _fail("corrupt_store", f"Sync state is unreadable: {exc}.",
                  "Restore the last atomic snapshot; pending outbox records must not be discarded.",
                  code="quarantined", path=str(self.path))
        return self._validate_state(state)

    def _encoded_state(self, state: Mapping[str, Any]) -> str:
        return json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"

    def _save(self, state: Mapping[str, Any]) -> None:
        encoded = self._encoded_state(state)
        size = len(encoded.encode("utf-8"))
        if self.max_storage_bytes is not None and size > self.max_storage_bytes:
            _fail("storage_quota", f"Sync state needs {size} bytes; quota is {self.max_storage_bytes}.",
                  "Run repair_storage to compact old events/expired links, export pending drafts, free device space, or raise the explicit quota; then retry the same change ID.",
                  code="insufficient_storage", retryable=True, required_bytes=size,
                  quota_bytes=self.max_storage_bytes, path=str(self.path))
        atomic_write_text(self.path, encoded)

    def _initial_client(self, state: Mapping[str, Any]) -> dict[str, Any]:
        local_tasks = {}
        for task_id, task in state["tasks"].items():
            local_tasks[task_id] = {"task_id": task_id, "text": task["text"],
                                    "version": task["version"], "sha256": task["sha256"],
                                    "state": SAVED, "change_id": task.get("last_change_id"),
                                    "conflict_id": None}
        return {"client_id": self.client_id, "online": True, "next_seq": 1,
                "outbox": {}, "local_tasks": local_tasks, "cursor_position": state["next_event_seq"] - 1,
                "current_cursor": None, "pending_events": {}, "seen_events": {},
                "applied_events": {}, "created_at": _iso(self._now())}

    def _ensure_client(self, state: dict[str, Any]) -> bool:
        if self.client_id not in state["clients"]:
            state["clients"][self.client_id] = self._initial_client(state)
            state["server_received"][self.client_id] = {"next_seq": 1, "pending": {}, "processed": {}}
            return True
        state["server_received"].setdefault(self.client_id,
                                             {"next_seq": 1, "pending": {}, "processed": {}})
        return False

    def _ensure_client_document(self) -> None:
        with file_lock(self.path):
            state = self._read()
            created = not self.path.exists()
            changed = self._ensure_client(state)
            if created or changed:
                self._save(state)

    def _commit(self, operation: str, mutator: Callable[[dict[str, Any]], Any], *,
                request_id: str | None = None, request_basis: Any = None) -> Any:
        """Lock + reload + validate + atomic replace; no failed in-memory truth."""
        if request_id is not None:
            request_id = _identifier(request_id, "request_id")
        request_digest = _digest({"operation": operation, "client_id": self.client_id,
                                  "basis": request_basis}) if request_id is not None else None
        with file_lock(self.path):
            state = self._read()
            self._ensure_client(state)
            request_key = f"{self.client_id}:{request_id}" if request_id is not None else None
            if request_key is not None and request_key in state["requests"]:
                old = state["requests"][request_key]
                if old.get("digest") != request_digest:
                    _fail("request_conflict", "request_id was already used for another operation or payload.",
                          "Read the original receipt or use a new request ID; do not reuse it for different text.",
                          code="conflict", request_id=request_id)
                return {**copy.deepcopy(old["response"]), "idempotent": True}
            before = copy.deepcopy(state)
            response = mutator(state)
            if not isinstance(response, dict):
                response = {"result": response}
            response = copy.deepcopy(response)
            if request_key is not None:
                state["requests"][request_key] = {"operation": operation, "digest": request_digest,
                                                  "response": copy.deepcopy(response),
                                                  "recorded_at": _iso(self._now())}
            if state != before:
                state["revision"] = int(state.get("revision", 0)) + 1
                state["updated_at"] = _iso(self._now())
                self._validate_state(state)
                self._save(state)
            return copy.deepcopy(response)

    @property
    def _client(self) -> dict[str, Any]:
        return self._read()["clients"][self.client_id]

    # ------------------------------------------------------------- views/status
    def _outbox_view(self, state: Mapping[str, Any], change_id: str) -> dict[str, Any]:
        change = state["changes"][change_id]
        entry = state["clients"][self.client_id]["outbox"][change_id]
        return {**copy.deepcopy(change), **copy.deepcopy(entry),
                "change": copy.deepcopy(change)}

    def get_change(self, change_id: str) -> dict[str, Any]:
        change_id = _identifier(change_id, "change_id")
        state = self._read()
        if change_id not in state["clients"][self.client_id]["outbox"]:
            _fail("change_not_found", f"Change {change_id!r} is not in this client's outbox.",
                  "Use the originating logical client and the original change ID.", code="not_found")
        return self._outbox_view(state, change_id)

    def outbox(self, states: Iterable[str] | str | None = None) -> list[dict[str, Any]]:
        if isinstance(states, str):
            states = [states]
        selected = set(states) if states is not None else None
        if selected is not None and not selected.issubset(set(OUTBOX_STATES)):
            _fail("invalid_outbox_state", "Unknown outbox state filter.",
                  f"Choose from {', '.join(OUTBOX_STATES)}.")
        state = self._read()
        ids = state["clients"][self.client_id]["outbox"]
        rows = [self._outbox_view(state, cid) for cid in ids
                if selected is None or ids[cid]["state"] in selected]
        return sorted(rows, key=lambda row: (row["client_seq"], row["change_id"]))

    list_outbox = outbox
    def pending_outbox(self) -> list[dict[str, Any]]:
        return self.outbox((DRAFT, SENT_PENDING, CONFLICT))

    def get_task(self, task_id: str, *, shared: bool = False) -> dict[str, Any]:
        task_id = _identifier(task_id, "task_id")
        state = self._read()
        source = state["tasks"] if shared else state["clients"][self.client_id]["local_tasks"]
        if task_id not in source:
            _fail("task_not_found", f"Task {task_id!r} does not exist in this view.",
                  "Create an offline change or pull a full snapshot first.", code="not_found", task_id=task_id)
        result = copy.deepcopy(source[task_id])
        result.setdefault("task_id", task_id)
        result["view"] = "shared" if shared else "local"
        return result

    task = get_task

    def tasks(self, *, shared: bool = False) -> list[dict[str, Any]]:
        state = self._read()
        source = state["tasks"] if shared else state["clients"][self.client_id]["local_tasks"]
        return [{**copy.deepcopy(source[task_id]), "task_id": task_id,
                 "view": "shared" if shared else "local"} for task_id in sorted(source)]

    list_tasks = tasks

    def conflicts(self, *, include_resolved: bool = True) -> list[dict[str, Any]]:
        state = self._read()
        return [copy.deepcopy(state["conflicts"][cid]) for cid in sorted(state["conflicts"])
                if include_resolved or state["conflicts"][cid]["status"] == "open"]

    list_conflicts = conflicts

    def get_conflict(self, conflict_id: str) -> dict[str, Any]:
        conflict_id = _identifier(conflict_id, "conflict_id")
        state = self._read()
        if conflict_id not in state["conflicts"]:
            _fail("conflict_not_found", f"Conflict {conflict_id!r} does not exist.",
                  "List current conflicts after reconnecting.", code="not_found")
        return copy.deepcopy(state["conflicts"][conflict_id])

    def conflict_diffs(self, conflict_id: str) -> dict[str, Any]:
        conflict = self.get_conflict(conflict_id)
        return copy.deepcopy(conflict["diffs"])

    def status(self) -> dict[str, Any]:
        state = self._read()
        client = state["clients"][self.client_id]
        counts = {name: 0 for name in OUTBOX_STATES}
        for entry in client["outbox"].values():
            counts[entry["state"]] += 1
        return {"schema": SCHEMA, "repository_id": self.repository_id,
                "workspace_id": self.workspace_id, "learner_id": self.learner_id,
                "goal_id": self.goal_id, "client_id": self.client_id,
                "online": client["online"], "connected": client["online"],
                "revision": state["revision"], "outbox_counts": counts,
                "outbox": self.outbox(), "tasks": self.tasks(),
                "open_conflicts": self.conflicts(include_resolved=False),
                "cursor_position": client["cursor_position"],
                "latest_event_seq": state["next_event_seq"] - 1,
                "pending_event_sequences": sorted(int(x) for x in client["pending_events"]),
                "storage": self.storage_status()}

    snapshot = status

    # ------------------------------------------------------------- local changes
    def create_change(self, task_id: str, text: str, *, base_version: int | None = None,
                      change_id: str | None = None, request_id: str | None = None,
                      at: Any = None) -> dict[str, Any]:
        task_id = _identifier(task_id, "task_id")
        text = _text(text, "text")
        requested_change_id = change_id
        change_id = _identifier(change_id or _new_id("change"), "change_id")
        if base_version is not None and (isinstance(base_version, bool)
                                        or not isinstance(base_version, int) or base_version < 0):
            _fail("invalid_base_version", "base_version must be a non-negative integer or null.",
                  "Use the version returned by the last local snapshot.")
        timestamp = _iso(at if at is not None else self._now())
        basis = {"task_id": task_id, "text": text, "base_version": base_version,
                 "change_id": requested_change_id, "at": timestamp if at is not None else None}

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            client = state["clients"][self.client_id]
            if change_id in state["changes"]:
                old = state["changes"][change_id]
                if old.get("client_id") != self.client_id:
                    _fail("duplicate_change", "This change ID belongs to another logical client.",
                          "Choose a globally unique change ID.", code="conflict", change_id=change_id)
                old_basis = {k: old.get(k) for k in ("task_id", "text", "base_version", "change_id")}
                new_basis = {k: basis.get(k) for k in old_basis}
                # Explicit base_version=None means the snapshot default on first creation.
                if base_version is None:
                    new_basis["base_version"] = old["base_version"]
                if _canonical(old_basis) != _canonical(new_basis):
                    _fail("duplicate_change", "Change ID was reused with different content or ancestry.",
                          "Read the existing change or choose a new change ID.", code="conflict",
                          change_id=change_id)
                return {**self._outbox_view(state, change_id), "idempotent": True}
            local = client["local_tasks"].get(task_id)
            effective_base = base_version if base_version is not None else (local["version"] if local else 0)
            if local is None:
                if effective_base != 0:
                    _fail("stale_base", "A non-zero base version requires a local task snapshot.",
                          "Full-resync and select the task version actually edited.", code="conflict")
                base_text, expected_digest = "", None
            else:
                if effective_base != local["version"]:
                    _fail("stale_base", "The edit does not name the locally visible task version.",
                          "Re-read/full-resync and rebase explicitly; never invent ancestry for an offline edit.",
                          code="conflict", expected=effective_base, local=local["version"])
                if local["state"] == SAVED or (
                        local["state"] == CONFLICT and local.get("sha256") == local.get("saved_sha256")):
                    # The first/saved side of a conflict is editing the actual
                    # shared head.  The late side instead retains its old base.
                    base_text = local["text"]
                    expected_digest = local.get("saved_sha256") or local["sha256"]
                else:
                    base_text = local.get("base_text")
                    expected_digest = local.get("saved_sha256")
                    if base_text is None:
                        _fail("stale_base", "The exact text edited offline is unavailable.",
                              "Full-resync before rebasing; the visible draft will be retained.", code="conflict")
                    if effective_base > 0 and expected_digest is None:
                        expected_digest = _content_digest(base_text)
                if expected_digest is not None and expected_digest != _content_digest(base_text):
                    _fail("corrupt_store", "Local base text and its digest disagree.",
                          "Preserve the draft, full-resync, and rebase explicitly.", code="quarantined")
            client_seq = client["next_seq"]
            client["next_seq"] += 1
            change = {"schema": SCHEMA, "change_id": change_id, "client_id": self.client_id,
                      "client_seq": client_seq, "workspace_id": self.workspace_id,
                      "learner_id": self.learner_id, "goal_id": self.goal_id,
                      "repository_id": self.repository_id, "task_id": task_id,
                      "base_version": effective_base, "base_sha256": expected_digest,
                      "base_text": base_text, "text": text, "sha256": _content_digest(text),
                      "created_at": timestamp, "outcome": DRAFT, "receipt": None}
            state["changes"][change_id] = change
            client["outbox"][change_id] = {"change_id": change_id, "task_id": task_id,
                                           "client_seq": client_seq, "state": DRAFT,
                                           "updated_at": timestamp, "sent_at": None,
                                           "confirmed_at": None, "receipt": None}
            client["local_tasks"][task_id] = {
                "task_id": task_id, "text": text, "version": effective_base,
                "sha256": _content_digest(text), "saved_sha256": expected_digest,
                "base_text": base_text, "state": DRAFT, "change_id": change_id,
                "conflict_id": None, "updated_at": timestamp,
            }
            return {**self._outbox_view(state, change_id), "idempotent": False}

        return self._commit("create_change", mutate, request_id=request_id, request_basis=basis)

    edit_task = create_change
    draft_change = create_change
    record_change = create_change

    def wire_change(self, change_id: str) -> dict[str, Any]:
        """Return the immutable transport payload; no transport is performed."""
        change = self.get_change(change_id)["change"]
        return copy.deepcopy(change)

    export_change = wire_change

    def _transition_sent(self, state: dict[str, Any], change_id: str) -> dict[str, Any]:
        client = state["clients"][self.client_id]
        if change_id not in client["outbox"]:
            _fail("change_not_found", "Cannot send an unknown change.", "Create it in this client's outbox first.",
                  code="not_found", change_id=change_id)
        entry = client["outbox"][change_id]
        if entry["state"] in (SAVED, CONFLICT):
            return {**self._outbox_view(state, change_id), "idempotent": True}
        if entry["state"] == DRAFT:
            entry.update(state=SENT_PENDING, sent_at=_iso(self._now()), updated_at=_iso(self._now()))
            local = client["local_tasks"].get(entry["task_id"])
            if local and local.get("change_id") == change_id:
                local["state"] = SENT_PENDING
        return self._outbox_view(state, change_id)

    def mark_sent(self, change_id: str) -> dict[str, Any]:
        """Persist sent-pending-confirmation without claiming server acceptance."""
        change_id = _identifier(change_id, "change_id")
        if not self._client["online"]:
            _fail("offline", "The logical client is disconnected.",
                  "Call reconnect; the durable draft remains safe and uses the same change ID.",
                  code="unavailable", retryable=True, change_id=change_id)
        return self._commit("mark_sent", lambda state: self._transition_sent(state, change_id))

    def _append_event(self, state: dict[str, Any], kind: str, change: Mapping[str, Any] | None,
                      task: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
        seq = state["next_event_seq"]
        state["next_event_seq"] += 1
        event = {"schema": SCHEMA, "seq": seq, "kind": kind, "at": _iso(self._now()),
                 "repository_id": self.repository_id, "workspace_id": self.workspace_id,
                 "learner_id": self.learner_id, "goal_id": self.goal_id,
                 "task_id": task["task_id"], "version": task["version"],
                 "sha256": task["sha256"], "text": task["text"],
                 "change_id": change.get("change_id") if change else None,
                 "client_id": change.get("client_id") if change else self.client_id,
                 "last_change_id": task.get("last_change_id"), **copy.deepcopy(extra)}
        event["event_id"] = f"event-{seq}-{_digest(event)[:20]}"
        state["events"].append(event)
        return event

    def _confirm_saved(self, state: dict[str, Any], change: dict[str, Any],
                       task: Mapping[str, Any], *, resolution: Any = None) -> None:
        client = state["clients"][change["client_id"]]
        entry = client["outbox"].get(change["change_id"])
        if entry is None:
            return
        now = _iso(self._now())
        entry.update(state=SAVED, updated_at=now, confirmed_at=now,
                     receipt={"accepted": True, "task_id": task["task_id"],
                              "version": task["version"], "sha256": task["sha256"],
                              **({"resolution": copy.deepcopy(resolution)} if resolution else {})})
        local = client["local_tasks"].get(task["task_id"])
        # A newer local draft on the same task is never overwritten by an older ACK.
        if local is None or local.get("change_id") == change["change_id"] or local.get("state") == SAVED:
            client["local_tasks"][task["task_id"]] = {
                "task_id": task["task_id"], "text": task["text"], "version": task["version"],
                "sha256": task["sha256"], "saved_sha256": task["sha256"],
                "state": SAVED, "change_id": change["change_id"], "conflict_id": None,
                **({"resolution": copy.deepcopy(resolution)} if resolution else {}),
            }

    def _confirm_conflict(self, state: dict[str, Any], change: dict[str, Any],
                          conflict: Mapping[str, Any]) -> None:
        client = state["clients"][change["client_id"]]
        entry = client["outbox"].get(change["change_id"])
        if entry is None:
            return
        now = _iso(self._now())
        entry.update(state=CONFLICT, updated_at=now, confirmed_at=now,
                     conflict_id=conflict["conflict_id"],
                     receipt={"accepted": False, "conflict": True,
                              "conflict_id": conflict["conflict_id"],
                              "shared_version": conflict["remote"]["version"]})
        local = client["local_tasks"].get(change["task_id"])
        if local is None or local.get("change_id") == change["change_id"]:
            client["local_tasks"][change["task_id"]] = {
                "task_id": change["task_id"], "text": change["text"],
                "version": change["base_version"], "sha256": change["sha256"],
                "saved_sha256": change.get("base_sha256"), "base_text": change["base_text"],
                "state": CONFLICT, "change_id": change["change_id"],
                "conflict_id": conflict["conflict_id"], "updated_at": now,
            }

    def _accept_change(self, state: dict[str, Any], change: dict[str, Any]) -> str:
        task = state["tasks"].get(change["task_id"])
        current_version = _task_version(task)
        current_digest = _task_digest(task)
        if task and change["text"] == task["text"]:
            change.update(outcome=SAVED, resulting_version=task["version"],
                          receipt={"accepted": True, "identical": True,
                                   "version": task["version"], "sha256": task["sha256"]})
            self._confirm_saved(state, change, task)
            return SAVED
        base_matches = (current_version == change["base_version"]
                        and current_digest == change.get("base_sha256")
                        and not (task and task.get("open_conflict_ids")))
        if base_matches:
            version = current_version + 1
            task = {"task_id": change["task_id"], "text": change["text"], "version": version,
                    "sha256": change["sha256"], "created_at": task["created_at"] if task else _iso(self._now()),
                    "updated_at": _iso(self._now()), "last_change_id": change["change_id"],
                    "last_client_id": change["client_id"], "state": SAVED,
                    "open_conflict_ids": [], "history": copy.deepcopy(task.get("history", [])) if task else []}
            task["history"].append({"version": version, "text": change["text"],
                                    "sha256": change["sha256"], "change_id": change["change_id"],
                                    "client_id": change["client_id"],
                                    "base_version": change["base_version"], "at": _iso(self._now())})
            state["tasks"][change["task_id"]] = task
            change.update(outcome=SAVED, resulting_version=version,
                          receipt={"accepted": True, "version": version, "sha256": change["sha256"]})
            self._append_event(state, "saved", change, task,
                               base_version=change["base_version"], client_seq=change["client_seq"])
            self._confirm_saved(state, change, task)
            return SAVED

        # A stale base is a real conflict unless both sides converged above.
        remote_text = task["text"] if task else ""
        conflict_id = _new_id("conflict")
        local_side = {"change_id": change["change_id"], "client_id": change["client_id"],
                      "client_seq": change["client_seq"], "text": change["text"],
                      "sha256": change["sha256"], "version": change["base_version"]}
        remote_side = {"change_id": task.get("last_change_id") if task else None,
                       "client_id": task.get("last_client_id") if task else None,
                       "text": remote_text, "sha256": current_digest, "version": current_version}
        conflict = {"schema": SCHEMA, "conflict_id": conflict_id, "task_id": change["task_id"],
                    "status": "open", "created_at": _iso(self._now()),
                    "base": {"version": change["base_version"], "text": change["base_text"],
                             "sha256": change.get("base_sha256")},
                    "local": local_side, "remote": remote_side,
                    "local_change_id": change["change_id"], "remote_change_id": remote_side["change_id"],
                    "diffs": {"local": _side_diff(change["base_text"], change["text"], "local"),
                              "remote": _side_diff(change["base_text"], remote_text, "remote")},
                    "actions": ["choose_local", "choose_remote", "choose_custom_text", "save_as"],
                    "resolution": None}
        state["conflicts"][conflict_id] = conflict
        change.update(outcome=CONFLICT, conflict_id=conflict_id,
                      receipt=copy.deepcopy(conflict["local"]))
        if task:
            task["state"] = CONFLICT
            task.setdefault("open_conflict_ids", []).append(conflict_id)
        self._append_event(state, "conflict", change, task or {
            "task_id": change["task_id"], "version": 0, "sha256": None, "text": "",
            "last_change_id": None}, conflict_id=conflict_id, conflict=conflict)
        self._confirm_conflict(state, change, conflict)
        return CONFLICT

    def _process_received(self, state: dict[str, Any], client_id: str, seq: int) -> str:
        receiver = state["server_received"][client_id]
        change_id = receiver["processed"].get(str(seq))
        if change_id is None:
            change_id = receiver["pending"].pop(str(seq), None)
        if change_id is None:
            # The change is already in the local durable change table.  This path
            # is used for the head of a batch not previously deferred.
            matches = [cid for cid, ch in state["changes"].items()
                       if ch["client_id"] == client_id and ch["client_seq"] == seq]
            if len(matches) != 1:
                _fail("event_gap", f"No change is available for {client_id} sequence {seq}.",
                      "Resend the missing outbox change with its original ID, then reconnect; later changes remain pending.",
                      code="conflict", retryable=True, client_id=client_id, client_seq=seq)
            change_id = matches[0]
        change = state["changes"][change_id]
        if change["outcome"] in (SAVED, CONFLICT):
            result = change["outcome"]
        else:
            result = self._accept_change(state, change)
        receiver["processed"][str(seq)] = change_id
        receiver["next_seq"] = max(receiver["next_seq"], seq + 1)
        return result

    def _transmit(self, state: dict[str, Any], change_id: str) -> dict[str, Any]:
        client = state["clients"][self.client_id]
        if change_id not in client["outbox"]:
            _fail("change_not_found", "Cannot transmit an unknown change.", "Check the originating client.",
                  code="not_found")
        self._transition_sent(state, change_id)
        entry = client["outbox"][change_id]
        if entry["state"] in (SAVED, CONFLICT):
            # A delayed duplicate ACK must not clear a newer conflict or claim
            # that the current head is the version produced by this old change.
            return {**self._outbox_view(state, change_id), "idempotent": True}
        change = state["changes"][change_id]
        if change["outcome"] in (SAVED, CONFLICT):
            if change["outcome"] == SAVED:
                self._confirm_saved(state, change, state["tasks"][change["task_id"]])
            else:
                self._confirm_conflict(state, change, state["conflicts"][change["conflict_id"]])
            return {**self._outbox_view(state, change_id), "idempotent": True}
        receiver = state["server_received"][self.client_id]
        seq = change["client_seq"]
        expected = receiver["next_seq"]
        if seq < expected and str(seq) in receiver["processed"]:
            return {**self._outbox_view(state, change_id), "idempotent": True}
        if seq > expected:
            receiver["pending"][str(seq)] = change_id
            client["outbox"][change_id]["receipt"] = {
                "accepted": None, "deferred": True, "expected_client_seq": expected,
                "received_client_seq": seq,
                "repair": "Send the missing earlier outbox changes; later events are retained, not applied past the gap."}
            return {**self._outbox_view(state, change_id), "deferred": True,
                    "expected_client_seq": expected}
        receiver["pending"][str(seq)] = change_id
        result = self._process_received(state, self.client_id, seq)
        drained = []
        while str(receiver["next_seq"]) in receiver["pending"]:
            next_seq = receiver["next_seq"]
            drained_id = receiver["pending"][str(next_seq)]
            drained_result = self._process_received(state, self.client_id, next_seq)
            drained.append({"change_id": drained_id, "state": drained_result})
        return {**self._outbox_view(state, change_id), "deferred": False,
                "drained": drained}

    def send_change(self, change_id: str, *, confirm: bool = True) -> dict[str, Any]:
        """Mark sent durably, then apply/confirm idempotently when confirm=True."""
        change_id = _identifier(change_id, "change_id")
        self.mark_sent(change_id)
        if not confirm:
            return self.get_change(change_id)
        return self._commit("transmit", lambda state: self._transmit(state, change_id))

    send = send_change

    def apply_confirmation(self, change_id: str, confirmation: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Apply a delayed/duplicated transport ACK without creating another change.

        With no argument, the durable server outcome is read (same-repository
        integration).  A supplied confirmation must match the change/task and
        can report saved, conflict, or deferred.  It cannot overwrite task text.
        """
        change_id = _identifier(change_id, "change_id")
        if confirmation is not None and not isinstance(confirmation, Mapping):
            _fail("invalid_confirmation", "confirmation must be an object.", "Pass the original server receipt.")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            change = state["changes"].get(change_id)
            if not change or change["client_id"] != self.client_id:
                _fail("change_not_found", "Confirmation addresses an unknown change.",
                      "Use the original client/change ID.", code="not_found")
            current_entry = state["clients"][self.client_id]["outbox"][change_id]
            if current_entry["state"] in (SAVED, CONFLICT):
                return {**self._outbox_view(state, change_id), "idempotent": True}
            supplied = dict(confirmation or {})
            if supplied.get("change_id") not in (None, change_id) or supplied.get("task_id") not in (None, change["task_id"]):
                _fail("confirmation_mismatch", "Confirmation does not match the change.",
                      "Discard it and retrieve the receipt for the original change ID.", code="conflict")
            if supplied.get("deferred"):
                self._transition_sent(state, change_id)
            elif change["outcome"] == SAVED:
                self._confirm_saved(state, change, state["tasks"][change["task_id"]])
            elif change["outcome"] == CONFLICT:
                self._confirm_conflict(state, change, state["conflicts"][change["conflict_id"]])
            elif supplied.get("accepted"):
                _fail("unverified_confirmation", "A bare ACK cannot create a saved outcome.",
                      "Transmit the immutable change through the repository first, then apply its receipt.", code="conflict")
            else:
                self._transition_sent(state, change_id)
            return self._outbox_view(state, change_id)

        return self._commit("apply_confirmation", mutate)

    confirm = apply_confirmation

    def flush(self) -> dict[str, Any]:
        if not self._client["online"]:
            return {"status": "offline", "sent": [], "pending": self.outbox((DRAFT, SENT_PENDING)),
                    "repair": "Call reconnect; no draft was discarded."}
        sent = []
        for row in self.outbox((DRAFT, SENT_PENDING)):
            sent.append(self.send_change(row["change_id"]))
        return {"status": "online", "sent": sent,
                "states": {name: len(self.outbox(name)) for name in OUTBOX_STATES},
                "pending": self.outbox(SENT_PENDING)}

    push = flush

    # ------------------------------------------------------------- connectivity
    def disconnect(self) -> dict[str, Any]:
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            state["clients"][self.client_id]["online"] = False
            return {"status": "offline", "online": False, "client_id": self.client_id}
        return self._commit("disconnect", mutate)

    def connect(self) -> dict[str, Any]:
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            state["clients"][self.client_id]["online"] = True
            return {"status": "online", "online": True, "client_id": self.client_id}
        return self._commit("connect", mutate)

    def reconnect(self) -> dict[str, Any]:
        self.connect()
        pushed = self.flush()
        try:
            pulled = self.pull()
            repaired = False
        except SyncError as exc:
            if exc.reason not in _GAP_REASONS:
                raise
            pulled = self.resync()
            repaired = True
        return {"status": "online", "online": True, "reconnected": True,
                "pushed": pushed, "pulled": pulled, "cursor_repaired": repaired,
                "outbox": self.outbox(), "open_conflicts": self.conflicts(include_resolved=False)}

    sync = reconnect

    # ------------------------------------------------------------- conflict choice
    def resolve_conflict(self, conflict_id: str, choice: str = "local", *,
                         text: str | None = None, new_task_id: str | None = None,
                         request_id: str | None = None) -> dict[str, Any]:
        conflict_id = _identifier(conflict_id, "conflict_id")
        if choice == "merged":
            choice = "custom"
        if choice not in ("local", "remote", "custom"):
            _fail("invalid_resolution", "choice must be local, remote or custom.",
                  "Inspect both diffs, then explicitly choose a side or provide merged text.")
        if choice == "custom":
            text = _text(text, "text")
        elif text is not None:
            _fail("invalid_resolution", "text is only valid with choice='custom'.",
                  "Choose local/remote, or explicitly request custom merged text.")
        if new_task_id is not None:
            new_task_id = _identifier(new_task_id, "new_task_id")
        basis = {"conflict_id": conflict_id, "choice": choice, "text": text, "new_task_id": new_task_id}

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            conflict = state["conflicts"].get(conflict_id)
            if conflict is None:
                _fail("conflict_not_found", "The conflict does not exist.", "List conflicts after a full resync.",
                      code="not_found")
            if conflict["status"] != "open":
                old = conflict.get("resolution") or {}
                comparable = {"choice": old.get("choice"), "text": old.get("selected_text")
                              if old.get("choice") == "custom" else text,
                              "new_task_id": old.get("saved_as_task_id")}
                requested = {"choice": choice, "text": text, "new_task_id": new_task_id}
                if old and all(comparable.get(k) == requested.get(k) for k in requested):
                    return {**copy.deepcopy(old), "conflict_id": conflict_id, "idempotent": True}
                _fail("conflict_already_resolved", "This conflict was already resolved.",
                      "Read its recorded resolution; do not apply a second silent overwrite.", code="conflict",
                      resolution=conflict.get("resolution"))
            task = state["tasks"].get(conflict["task_id"])
            remaining_open = [cid for cid in (task.get("open_conflict_ids", []) if task else [])
                              if cid != conflict_id]
            current_remote = task["text"] if task else conflict["remote"]["text"]
            selected = (conflict["local"]["text"] if choice == "local" else
                        current_remote if choice == "remote" else text)
            assert selected is not None
            now = _iso(self._now())
            saved_as_task = None
            if new_task_id is not None:
                if new_task_id in state["tasks"]:
                    _fail("task_exists", "Save-as target already exists.",
                          "Choose a new task ID; save-as never replaces an existing task.", code="conflict",
                          task_id=new_task_id)
                resolution_change = {"change_id": _new_id("resolution"), "client_id": self.client_id,
                                     "client_seq": None}
                saved_as_task = {"task_id": new_task_id, "text": selected, "version": 1,
                                 "sha256": _content_digest(selected), "created_at": now, "updated_at": now,
                                 "last_change_id": resolution_change["change_id"],
                                 "last_client_id": self.client_id, "state": SAVED,
                                 "open_conflict_ids": [], "history": [{
                                     "version": 1, "text": selected, "sha256": _content_digest(selected),
                                     "change_id": resolution_change["change_id"], "client_id": self.client_id,
                                     "base_version": 0, "at": now, "saved_as": conflict["task_id"]}]}
                state["tasks"][new_task_id] = saved_as_task
                self._append_event(state, "save_as", resolution_change, saved_as_task,
                                   conflict_id=conflict_id, source_task_id=conflict["task_id"])
                # Save-as preserves the original shared head; it resolves by
                # retaining the remote original and creating the requested copy.
                final_text = current_remote
            else:
                final_text = selected
            resulting_task = task
            if new_task_id is None and choice != "remote" and (task is None or task["text"] != final_text):
                version = _task_version(task) + 1
                resulting_task = {"task_id": conflict["task_id"], "text": final_text, "version": version,
                                  "sha256": _content_digest(final_text),
                                  "created_at": task["created_at"] if task else now, "updated_at": now,
                                  "last_change_id": conflict["local_change_id"],
                                  "last_client_id": conflict["local"]["client_id"],
                                  "state": CONFLICT if remaining_open else SAVED,
                                  "open_conflict_ids": remaining_open,
                                  "history": copy.deepcopy(task.get("history", [])) if task else []}
                resulting_task["history"].append({"version": version, "text": final_text,
                                                  "sha256": resulting_task["sha256"],
                                                  "change_id": conflict["local_change_id"],
                                                  "client_id": self.client_id,
                                                  "base_version": _task_version(task), "at": now,
                                                  "conflict_id": conflict_id})
                state["tasks"][conflict["task_id"]] = resulting_task
            elif task is not None:
                task["open_conflict_ids"] = remaining_open
                task["state"] = CONFLICT if remaining_open else SAVED
            if resulting_task is None:
                _fail("task_not_found", "The original task head is unavailable.",
                      "Use save_as to retain the selected text as a new task.", code="not_found")
            late_change = state["changes"][conflict["local_change_id"]]
            late_change["prior_outcome"] = CONFLICT
            late_change["outcome"] = SAVED
            late_change["resulting_version"] = resulting_task["version"]
            late_change["resolution"] = {"conflict_id": conflict_id, "choice": choice,
                                         "saved_as_task_id": new_task_id}
            resolution = {"conflict_id": conflict_id, "task_id": conflict["task_id"],
                          "choice": choice, "selected_text": selected, "final_text": resulting_task["text"],
                          "resulting_version": resulting_task["version"],
                          "saved_as_task_id": new_task_id, "resolved_by": self.client_id,
                          "resolved_at": now, "state": SAVED}
            conflict.update(status="resolved", resolution=copy.deepcopy(resolution), resolved_at=now)
            resolution_event = self._append_event(state, "resolution", late_change, resulting_task,
                               conflict_id=conflict_id, resolution=resolution,
                               saved_as_task_id=new_task_id)
            # Only the resolving logical client applies its local projection
            # immediately.  An offline late client retains its conflict ACK
            # until it receives this event or performs a full snapshot.
            self._apply_event(state, resolution_event)
            if saved_as_task is not None:
                local = state["clients"][self.client_id]["local_tasks"]
                local[new_task_id] = {"task_id": new_task_id, "text": saved_as_task["text"],
                                      "version": 1, "sha256": saved_as_task["sha256"],
                                      "saved_sha256": saved_as_task["sha256"], "state": SAVED,
                                      "change_id": saved_as_task["last_change_id"], "conflict_id": None,
                                      "saved_as": conflict["task_id"]}
            return {**copy.deepcopy(resolution), "idempotent": False,
                    "conflict": copy.deepcopy(conflict)}

        return self._commit("resolve_conflict", mutate, request_id=request_id, request_basis=basis)

    choose_conflict = resolve_conflict
    choose = resolve_conflict

    def save_as(self, conflict_id: str, new_task_id: str, *, choice: str = "local",
                text: str | None = None, request_id: str | None = None) -> dict[str, Any]:
        return self.resolve_conflict(conflict_id, choice, text=text, new_task_id=new_task_id,
                                     request_id=request_id)

    # ------------------------------------------------------------- event/cursor API
    def _event_batch(self, state: Mapping[str, Any], after: int, limit: int) -> dict[str, Any]:
        if isinstance(after, bool) or not isinstance(after, int) or after < 0:
            _fail("invalid_cursor", "Event position must be a non-negative integer.",
                  "Start at zero or use an issued cursor.", code="conflict")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            _fail("invalid_event_limit", "limit must be an integer in [1, 1000].", "Choose a bounded page size.")
        latest = state["next_event_seq"] - 1
        compacted = state["compacted_through"]
        if after < compacted:
            _fail("event_gap", f"Cursor position {after} precedes retained history (compacted through {compacted}).",
                  "Call resync for a full task/conflict snapshot, keep every pending outbox item, then issue a fresh cursor.",
                  code="gone", retryable=True, position=after, compacted_through=compacted,
                  oldest_available=compacted + 1, latest_event_seq=latest)
        if after > latest:
            _fail("cursor_ahead", f"Cursor position {after} is ahead of repository position {latest}.",
                  "Full-resync against this repository and replace the foreign/stale cursor.", code="conflict",
                  position=after, latest_event_seq=latest)
        candidates = sorted((e for e in state["events"] if e["seq"] > after), key=lambda e: e["seq"])
        if candidates and candidates[0]["seq"] != after + 1:
            _fail("event_gap", "The retained event stream has a gap after this cursor.",
                  "Call resync; do not advance across missing events.", code="gone", retryable=True,
                  position=after, next_available=candidates[0]["seq"])
        selected = candidates[:limit]
        expected = after + 1
        for event in selected:
            if event["seq"] != expected:
                _fail("event_gap", "The event page contains a non-contiguous sequence.",
                      "Full-resync and request a new cursor.", code="gone", retryable=True)
            expected += 1
        next_position = selected[-1]["seq"] if selected else after
        return {"events": copy.deepcopy(selected), "next_position": next_position,
                "has_more": len(candidates) > len(selected), "latest_event_seq": latest}

    def _new_cursor(self, state: dict[str, Any], position: int, *, ttl_seconds: int | None = None) -> dict[str, Any]:
        ttl = self.cursor_ttl if ttl_seconds is None else ttl_seconds
        if isinstance(ttl, bool) or not isinstance(ttl, int) or ttl < 1:
            _fail("invalid_cursor_ttl", "Cursor TTL must be a positive integer.", "Choose seconds until expiry.")
        token = _new_id("cursor")
        expires = _iso(self._now() + timedelta(seconds=ttl))
        record = {"cursor": token, "client_id": self.client_id, "repository_id": self.repository_id,
                  "workspace_id": self.workspace_id, "learner_id": self.learner_id,
                  "goal_id": self.goal_id, "position": position, "issued_at": _iso(self._now()),
                  "expires_at": expires}
        state["cursors"][token] = record
        state["clients"][self.client_id]["current_cursor"] = token
        return copy.deepcopy(record)

    def issue_cursor(self, position: int | None = None, *, ttl_seconds: int | None = None) -> dict[str, Any]:
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            client = state["clients"][self.client_id]
            chosen = client["cursor_position"] if position is None else position
            # Validate gap/ahead before issuing a seemingly usable cursor.
            self._event_batch(state, chosen, 1)
            return self._new_cursor(state, chosen, ttl_seconds=ttl_seconds)
        return self._commit("issue_cursor", mutate)

    open_cursor = issue_cursor

    def read_events(self, *, after: int | None = None, cursor: str | None = None,
                    limit: int = 100, ttl_seconds: int | None = None) -> dict[str, Any]:
        if after is not None and cursor is not None:
            _fail("invalid_cursor", "Pass after or cursor, not both.", "Use one explicit event position.")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            client = state["clients"][self.client_id]
            if cursor is not None:
                record = state["cursors"].get(cursor)
                if record is None or record.get("client_id") != self.client_id:
                    _fail("invalid_cursor", "Cursor is unknown or belongs to another client.",
                          "Discard it and issue a cursor from a full snapshot.", code="conflict")
                for key, value in (("repository_id", self.repository_id), ("workspace_id", self.workspace_id),
                                   ("learner_id", self.learner_id), ("goal_id", self.goal_id)):
                    if record.get(key) != value:
                        _fail("invalid_cursor", "Cursor scope does not match this repository/learner/goal.",
                              "Do not replay another scope's cursor; full-resync instead.", code="permission_denied")
                if self._now() >= _datetime(record["expires_at"], "cursor.expires_at"):
                    _fail("cursor_expired", "The event cursor has expired.",
                          "Call resync or reconnect to obtain a full snapshot and a fresh cursor; pending outbox changes are retained.",
                          code="gone", retryable=True, expires_at=record["expires_at"],
                          position=record["position"])
                position = record["position"]
            else:
                position = client["cursor_position"] if after is None else after
            page = self._event_batch(state, position, limit)
            next_cursor = self._new_cursor(state, page["next_position"], ttl_seconds=ttl_seconds)
            return {**page, "next_cursor": next_cursor["cursor"],
                    "cursor_expires_at": next_cursor["expires_at"]}

        return self._commit("read_events", mutate)

    events_since = read_events

    def _apply_event(self, state: dict[str, Any], event: Mapping[str, Any]) -> None:
        client = state["clients"][self.client_id]
        kind = event["kind"]
        task_id = event["task_id"]
        change_id = event.get("change_id")
        change = state["changes"].get(change_id) if change_id else None
        if kind in ("saved", "save_as"):
            if change is not None and change["client_id"] == self.client_id and change["outcome"] == SAVED:
                self._confirm_saved(state, change, state["tasks"][task_id])
            local = client["local_tasks"].get(task_id)
            has_active = any(ch["task_id"] == task_id and ch["client_id"] == self.client_id
                             and client["outbox"].get(cid, {}).get("state") in _ACTIVE_OUTBOX
                             for cid, ch in state["changes"].items())
            if not has_active or (local and local.get("change_id") == change_id):
                client["local_tasks"][task_id] = {"task_id": task_id, "text": event["text"],
                    "version": event["version"], "sha256": event["sha256"],
                    "saved_sha256": event["sha256"], "state": SAVED,
                    "change_id": event.get("last_change_id") or change_id, "conflict_id": None}
        elif kind == "conflict":
            conflict = state["conflicts"].get(event.get("conflict_id"))
            if conflict is None:
                conflict = copy.deepcopy(event.get("conflict"))
                if not isinstance(conflict, dict):
                    _fail("corrupt_event", "Conflict event has no conflict payload.",
                          "Full-resync from the authoritative conflict record.", code="quarantined")
            late = state["changes"].get(conflict["local_change_id"])
            if late and late["client_id"] == self.client_id:
                self._confirm_conflict(state, late, conflict)
            local = client["local_tasks"].get(task_id)
            if late and late["client_id"] == self.client_id:
                pass  # _confirm_conflict retained the late local text.
            else:
                active_late = local and local.get("state") in (DRAFT, SENT_PENDING)
                if not active_late:
                    client["local_tasks"][task_id] = {
                        "task_id": task_id, "text": conflict["remote"]["text"],
                        "version": conflict["remote"]["version"], "sha256": conflict["remote"]["sha256"],
                        "saved_sha256": conflict["remote"]["sha256"], "state": CONFLICT,
                        "change_id": conflict.get("remote_change_id"), "conflict_id": conflict["conflict_id"]}
                else:
                    local["state"] = CONFLICT
                    local["conflict_id"] = conflict["conflict_id"]
        elif kind == "resolution":
            resolution = event.get("resolution") or {}
            conflict_id = event.get("conflict_id")
            conflict_record = state["conflicts"].get(conflict_id)
            if conflict_record:
                late = state["changes"].get(conflict_record["local_change_id"])
                if late and late["client_id"] == self.client_id:
                    self._confirm_saved(state, late, state["tasks"][task_id], resolution=resolution)
            local = client["local_tasks"].get(task_id)
            has_unrelated_active = any(ch["task_id"] == task_id and ch["client_id"] == self.client_id
                and client["outbox"].get(cid, {}).get("state") in _ACTIVE_OUTBOX
                and (not conflict_record or cid != conflict_record["local_change_id"])
                for cid, ch in state["changes"].items())
            if not has_unrelated_active:
                remaining = state["tasks"][task_id].get("open_conflict_ids", [])
                client["local_tasks"][task_id] = {"task_id": task_id, "text": event["text"],
                    "version": event["version"], "sha256": event["sha256"],
                    "saved_sha256": event["sha256"],
                    "state": CONFLICT if remaining else SAVED,
                    "change_id": event.get("last_change_id") or change_id,
                    "conflict_id": remaining[0] if remaining else None,
                    "resolution": copy.deepcopy(resolution)}
        else:
            _fail("unsupported_event", f"Unsupported sync event kind {kind!r}.",
                  "Upgrade the reader or full-resync; do not skip the event.", code="quarantined")

    def ingest_events(self, events: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
        """Apply a shuffled/duplicated batch only through contiguous event gaps."""
        if isinstance(events, Mapping):
            events = [events]
        try:
            batch = [copy.deepcopy(dict(event)) for event in events]
        except (TypeError, ValueError) as exc:
            _fail("invalid_event", f"events must contain objects: {exc}.", "Pass a list of sync event objects.")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            client = state["clients"][self.client_id]
            duplicates = 0
            received = 0
            for event in batch:
                if event.get("schema") != SCHEMA or not isinstance(event.get("seq"), int) or isinstance(event.get("seq"), bool):
                    _fail("invalid_event", "Every event needs the sync schema and integer seq.",
                          "Discard malformed transport data and request the original event again.")
                for key, expected in (("repository_id", self.repository_id), ("workspace_id", self.workspace_id),
                                      ("learner_id", self.learner_id), ("goal_id", self.goal_id)):
                    if event.get(key) != expected:
                        _fail("event_scope_mismatch", f"Event {key} is outside this client scope.",
                              "Reject the event and resync from the bound repository/learner/goal.",
                              code="permission_denied", field=key)
                if not isinstance(event.get("event_id"), str) or event["seq"] < 1:
                    _fail("invalid_event", "Event ID/sequence is invalid.", "Request the original event again.")
                received += 1
                seq = event["seq"]
                encoded = _digest(event)
                old_id_digest = client["seen_events"].get(event["event_id"])
                if old_id_digest is not None and old_id_digest != encoded:
                    _fail("duplicate_event", "The same event ID arrived with different content.",
                          "Quarantine the conflicting duplicate and full-resync.", code="conflict",
                          event_id=event["event_id"])
                old_seq = client["applied_events"].get(str(seq))
                pending = client["pending_events"].get(str(seq))
                if old_seq is not None or seq <= client["cursor_position"]:
                    if old_seq is not None and old_seq != encoded:
                        _fail("duplicate_event", "The same event sequence arrived with different content.",
                              "Quarantine the stream and full-resync.", code="conflict", seq=seq)
                    duplicates += 1
                    continue
                if pending is not None:
                    if _digest(pending) != encoded:
                        _fail("duplicate_event", "Two different pending events use the same sequence.",
                              "Quarantine the stream and full-resync.", code="conflict", seq=seq)
                    duplicates += 1
                    continue
                client["pending_events"][str(seq)] = event
            applied = 0
            while str(client["cursor_position"] + 1) in client["pending_events"]:
                seq = client["cursor_position"] + 1
                event = client["pending_events"].pop(str(seq))
                self._apply_event(state, event)
                encoded = _digest(event)
                client["seen_events"][event["event_id"]] = encoded
                client["applied_events"][str(seq)] = encoded
                client["cursor_position"] = seq
                applied += 1
            pending_sequences = sorted(int(x) for x in client["pending_events"])
            waiting = bool(pending_sequences and pending_sequences[0] > client["cursor_position"] + 1)
            return {"received": received, "duplicates": duplicates, "applied": applied,
                    "cursor_position": client["cursor_position"],
                    "pending_event_sequences": pending_sequences,
                    "status": "waiting_for_gap" if waiting else "caught_up",
                    "repair": "Request the missing event or full-resync; do not advance the cursor over the gap."
                    if waiting else None}

        return self._commit("ingest_events", mutate)

    receive_events = ingest_events
    apply_events = ingest_events

    def pull(self, *, cursor: str | None = None, after: int | None = None,
             limit: int = 100) -> dict[str, Any]:
        client = self._client
        if cursor is None and after is None and client.get("current_cursor"):
            state = self._read()
            current = state["cursors"].get(client["current_cursor"])
            # Reading a page is not applying it.  Only reuse its cursor when it
            # exactly matches the durable contiguous receive position.
            if current and current.get("position") == client["cursor_position"]:
                cursor = client["current_cursor"]
        page = self.read_events(cursor=cursor, after=after, limit=limit)
        applied = self.ingest_events(page["events"])
        return {**page, **applied, "next_cursor": page["next_cursor"],
                "cursor_expires_at": page["cursor_expires_at"]}

    def resync(self) -> dict[str, Any]:
        """Full snapshot repair; drafts, sent items and conflicts are never dropped."""
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            client = state["clients"][self.client_id]
            # A snapshot can jump over the resolution event entirely.  Rebuild
            # the late client's ACK from the durable resolution, not just text.
            for resolved in state["conflicts"].values():
                if resolved["status"] != "resolved":
                    continue
                late = state["changes"].get(resolved["local_change_id"])
                if (late and late["client_id"] == self.client_id
                        and late.get("outcome") == SAVED
                        and client["outbox"].get(late["change_id"], {}).get("state") == CONFLICT):
                    self._confirm_saved(state, late, state["tasks"][resolved["task_id"]],
                                        resolution=resolved.get("resolution"))
            open_by_task: dict[str, list[dict[str, Any]]] = {}
            for conflict in state["conflicts"].values():
                if conflict["status"] == "open":
                    open_by_task.setdefault(conflict["task_id"], []).append(conflict)
            for task_id, task in state["tasks"].items():
                active = [ch for ch in state["changes"].values()
                          if ch["client_id"] == self.client_id and ch["task_id"] == task_id
                          and client["outbox"].get(ch["change_id"], {}).get("state") in (DRAFT, SENT_PENDING)]
                open_conflicts = open_by_task.get(task_id, [])
                conflict = open_conflicts[0] if open_conflicts else None
                if active:
                    # Preserve all pending text; a visible open conflict is still surfaced.
                    local = client["local_tasks"].get(task_id)
                    if local and conflict:
                        local["state"] = CONFLICT
                        local["conflict_id"] = conflict["conflict_id"]
                    continue
                if conflict:
                    own_late = next((state["changes"].get(c["local_change_id"])
                                     for c in open_conflicts
                                     if state["changes"].get(c["local_change_id"], {}).get("client_id")
                                     == self.client_id), None)
                    late = own_late
                    if late and late["client_id"] == self.client_id:
                        own_conflict = next(c for c in open_conflicts
                                            if c["local_change_id"] == late["change_id"])
                        self._confirm_conflict(state, late, own_conflict)
                    else:
                        client["local_tasks"][task_id] = {
                            "task_id": task_id, "text": task["text"],
                            "version": task["version"], "sha256": task["sha256"],
                            "saved_sha256": task["sha256"], "state": CONFLICT,
                            "change_id": task.get("last_change_id"),
                            "conflict_id": conflict["conflict_id"]}
                else:
                    client["local_tasks"][task_id] = {"task_id": task_id, "text": task["text"],
                        "version": task["version"], "sha256": task["sha256"],
                        "saved_sha256": task["sha256"], "state": SAVED,
                        "change_id": task.get("last_change_id"), "conflict_id": None}
            client["pending_events"] = {}
            client["cursor_position"] = state["next_event_seq"] - 1
            cursor = self._new_cursor(state, client["cursor_position"])
            return {"status": "resynced", "resynced": True, "tasks": len(state["tasks"]),
                    "open_conflicts": sum(len(rows) for rows in open_by_task.values()),
                    "pending_outbox": sum(
                        1 for entry in client["outbox"].values()
                        if entry["state"] in (DRAFT, SENT_PENDING)),
                    "cursor_position": client["cursor_position"], "next_cursor": cursor["cursor"],
                    "cursor_expires_at": cursor["expires_at"],
                    "repair": "Full snapshot installed without deleting or overwriting unsent local changes."}
        return self._commit("resync", mutate)

    full_snapshot = resync

    # ------------------------------------------------------------- retention/quota
    def _compact(self, state: dict[str, Any], keep_events: int) -> int:
        if isinstance(keep_events, bool) or not isinstance(keep_events, int) or keep_events < 0:
            _fail("invalid_retention", "keep_events must be a non-negative integer.",
                  "Choose how many recent events to retain.")
        events = sorted(state["events"], key=lambda e: e["seq"])
        remove = max(0, len(events) - keep_events)
        if remove:
            state["compacted_through"] = max(state["compacted_through"], events[remove - 1]["seq"])
            state["events"] = events[remove:]
        return remove

    def compact_events(self, keep_events: int = 2048) -> dict[str, Any]:
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            removed = self._compact(state, keep_events)
            return {"compacted": removed, "retained": len(state["events"]),
                    "compacted_through": state["compacted_through"],
                    "repair": "Clients with older cursors must resync; their outboxes remain durable."}
        return self._commit("compact_events", mutate)

    def storage_status(self) -> dict[str, Any]:
        try:
            size = self.path.stat().st_size if self.path.exists() else 0
        except OSError as exc:
            _fail("storage_unavailable", f"Cannot inspect sync storage: {exc}.",
                  "Restore readable local storage before retrying.", code="unavailable", retryable=True)
        quota = self.max_storage_bytes
        return {"path": str(self.path), "used_bytes": size, "quota_bytes": quota,
                "remaining_bytes": None if quota is None else max(0, quota - size),
                "over_quota": quota is not None and size > quota,
                "repair": "Compact old events and expired links with repair_storage; export pending drafts before raising/freeing the device quota."}

    def repair_storage(self, *, keep_events: int = 256, purge_expired_links: bool = True) -> dict[str, Any]:
        before = self.storage_status()["used_bytes"]
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            removed = self._compact(state, keep_events)
            expired = 0
            if purge_expired_links:
                now = self._now()
                for link_id in list(state["links"]):
                    expires = state["links"][link_id].get("expires_at")
                    if expires and now >= _datetime(expires, "link.expires_at"):
                        del state["links"][link_id]
                        expired += 1
            # Cursors are replay hints, not data.  Expired ones can always be
            # replaced by a full snapshot, so they are safe quota repair targets.
            now = self._now()
            old_cursors = len(state["cursors"])
            for token in list(state["cursors"]):
                if now >= _datetime(state["cursors"][token]["expires_at"], "cursor.expires_at"):
                    del state["cursors"][token]
            return {"compacted_events": removed, "expired_links_removed": expired,
                    "expired_cursors_removed": old_cursors - len(state["cursors"]),
                    "pending_outbox_preserved": True, "open_conflicts_preserved": True,
                    "repair": "Retry the original change ID. If still over quota, export pending drafts and free/raise device storage."}
        result = self._commit("repair_storage", mutate)
        after = self.storage_status()["used_bytes"]
        return {**result, "bytes_before": before, "bytes_after": after,
                "bytes_reclaimed": max(0, before - after)}

    # ------------------------------------------------------------- deep text links
    def create_text_link(self, task_id: str, *, quote: str | None = None,
                         text: str | None = None, start: int | None = None,
                         end: int | None = None, ttl_seconds: int = DEFAULT_LINK_TTL,
                         request_id: str | None = None) -> dict[str, Any]:
        """Create an expiring link to an exact substring of a *saved* task version.

        Offsets are zero-based Unicode code-point offsets, ``end`` exclusive.
        With no offsets, ``quote`` must occur exactly once.  The persisted link
        record and URL both carry repository+workspace+learner+goal binding.
        """
        task_id = _identifier(task_id, "task_id")
        if quote is None:
            quote = text
        quote = _text(quote, "quote")
        if not quote:
            _fail("invalid_quote", "A deep text link needs non-empty quote text.",
                  "Select the exact saved text to address.")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < 1:
            _fail("invalid_link_ttl", "ttl_seconds must be a positive integer.", "Choose an explicit link lifetime.")
        if (start is None) != (end is None):
            _fail("invalid_text_span", "start and end must be supplied together.",
                  "Use zero-based code-point offsets with end exclusive.")
        for value in (start, end):
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                _fail("invalid_text_span", "Text offsets must be non-negative integers.",
                      "Use zero-based code-point offsets with end exclusive.")
        basis = {"task_id": task_id, "quote": quote, "start": start, "end": end,
                 "ttl_seconds": ttl_seconds}

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            task = state["tasks"].get(task_id)
            if task is None:
                _fail("task_not_found", "Deep links can only address a saved shared task.",
                      "Save/resolve the offline change first, then create the link.", code="not_found")
            body = task["text"]
            if start is None:
                positions = [m.start() for m in re.finditer(re.escape(quote), body)]
                if len(positions) != 1:
                    _fail("ambiguous_quote" if len(positions) > 1 else "quote_not_found",
                          "The quote does not identify exactly one saved text span.",
                          "Select an exact unique quote or supply explicit start/end offsets.",
                          code="conflict", occurrences=len(positions))
                span_start = positions[0]
                span_end = span_start + len(quote)
            else:
                span_start, span_end = int(start), int(end)
                if span_end <= span_start or span_end > len(body) or body[span_start:span_end] != quote:
                    _fail("invalid_text_span", "Offsets do not reproduce the quote in the saved task version.",
                          "Re-read that task version and select exact offsets.", code="conflict")
            link_id = _new_id("link")
            expires_at = _iso(self._now() + timedelta(seconds=ttl_seconds))
            record = {"schema": SCHEMA, "link_id": link_id, "repository_id": self.repository_id,
                      "workspace_id": self.workspace_id, "learner_id": self.learner_id,
                      "goal_id": self.goal_id, "task_id": task_id, "task_version": task["version"],
                      "task_sha256": task["sha256"], "quote": quote,
                      "quote_sha256": _content_digest(quote), "start": span_start, "end": span_end,
                      "created_at": _iso(self._now()), "expires_at": expires_at,
                      "created_by": self.client_id}
            state["links"][link_id] = record
            query = urlencode({"repository": self.repository_id, "workspace": self.workspace_id,
                               "learner": self.learner_id, "goal": self.goal_id,
                               "task": task_id, "link": link_id})
            url = f"learnforge://text/open?{query}"
            return {**copy.deepcopy(record), "url": url, "link": url}

        return self._commit("create_text_link", mutate, request_id=request_id, request_basis=basis)

    make_text_link = create_text_link
    create_deep_link = create_text_link
    deep_text_link = create_text_link

    @staticmethod
    def parse_text_link(link: str | Mapping[str, Any]) -> dict[str, str]:
        if isinstance(link, Mapping):
            link = link.get("url", link.get("link"))
        if not isinstance(link, str):
            _fail("invalid_link", "A deep text link URL is required.", "Pass the URL returned by create_text_link.")
        try:
            parsed = urlsplit(link)
            values = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
        except (ValueError, UnicodeError) as exc:
            _fail("invalid_link", f"Malformed deep text link: {exc}.", "Create a fresh link from the saved task.")
        required = ("repository", "workspace", "learner", "goal", "task", "link")
        if parsed.scheme != "learnforge" or parsed.netloc != "text" or parsed.path != "/open" \
                or any(len(values.get(key, [])) != 1 for key in required) or set(values) != set(required):
            _fail("invalid_link", "This is not a complete LearnForge deep text link.",
                  "Do not edit URL fields; create a fresh link in the bound workspace.")
        return {key: values[key][0] for key in required}

    def _bind_link(self, link: str | Mapping[str, Any]) -> tuple[dict[str, str], dict[str, Any], dict[str, Any]]:
        fields = self.parse_text_link(link)
        if fields["repository"] != self.repository_id:
            _fail("wrong_repository", "The deep text link belongs to another repository.",
                  "Open it in its original repository; repository/learner bindings cannot be rewritten.",
                  code="permission_denied", expected_repository=self.repository_id)
        checks = (("workspace", self.workspace_id, "wrong_workspace"),
                  ("learner", self.learner_id, "wrong_learner"),
                  ("goal", self.goal_id, "wrong_goal"),
                  ("task", None, "wrong_task"))
        for key, expected, reason in checks:
            if expected is not None and fields[key] != expected:
                _fail(reason, f"The deep text link {key} does not match this client.",
                      "Open the link with its bound workspace, learner and goal; do not substitute another identity.",
                      code="permission_denied", field=key, expected=expected, actual=fields[key])
        state = self._read()
        record = state["links"].get(fields["link"])
        if record is None:
            _fail("link_not_found", "The deep text link is not present in this repository.",
                  "Restore the original repository or create a fresh link from the saved task.", code="not_found")
        bound = {"repository": record["repository_id"], "workspace": record["workspace_id"],
                 "learner": record["learner_id"], "goal": record["goal_id"],
                 "task": record["task_id"], "link": record["link_id"]}
        if fields != bound:
            _fail("link_binding_mismatch", "URL fields were altered or replayed against another link.",
                  "Use the unmodified URL and its original repository/workspace/learner/goal.",
                  code="permission_denied")
        return fields, record, state

    def resolve_text_link(self, link: str | Mapping[str, Any]) -> dict[str, Any]:
        _, record, state = self._bind_link(link)
        if self._now() >= _datetime(record["expires_at"], "link.expires_at"):
            _fail("link_expired", "The deep text link has expired.",
                  "Call renew_text_link after re-reading the current task, or create_text_link again; do not reuse the expired URL.",
                  code="gone", retryable=True, link_id=record["link_id"], expires_at=record["expires_at"],
                  task_id=record["task_id"])
        task = state["tasks"].get(record["task_id"])
        if task is None:
            _fail("link_target_missing", "The linked task no longer exists.",
                  "Restore the task or create a link to an existing saved task.", code="not_found")
        if task["version"] != record["task_version"] or task["sha256"] != record["task_sha256"]:
            _fail("stale_link", "The linked task version has changed.",
                  "Review the current text and renew/create a fresh exact-span link; do not silently move the old selection.",
                  code="conflict", link_id=record["link_id"], linked_version=record["task_version"],
                  current_version=task["version"])
        body = task["text"]
        start, end = record["start"], record["end"]
        if body[start:end] != record["quote"] or _content_digest(record["quote"]) != record["quote_sha256"]:
            _fail("corrupt_link", "The stored link no longer reproduces its exact quote.",
                  "Quarantine the link and create a new one from verified task text.", code="quarantined")
        return {"status": "ok", "link_id": record["link_id"],
                "repository_id": self.repository_id, "workspace_id": self.workspace_id,
                "learner_id": self.learner_id, "goal_id": self.goal_id,
                "task_id": record["task_id"], "task_version": record["task_version"],
                "start": start, "end": end, "quote": record["quote"],
                "text": body[start:end], "expires_at": record["expires_at"]}

    open_text_link = resolve_text_link
    resolve_deep_link = resolve_text_link

    def renew_text_link(self, link: str | Mapping[str, Any], *,
                        ttl_seconds: int = DEFAULT_LINK_TTL,
                        request_id: str | None = None) -> dict[str, Any]:
        """Repair an expired/stale link by explicitly locating its old quote anew."""
        _, old, state = self._bind_link(link)
        task = state["tasks"].get(old["task_id"])
        if task is None:
            _fail("link_target_missing", "Cannot renew a link whose task is missing.",
                  "Restore the original saved task first.", code="not_found")
        fresh = self.create_text_link(old["task_id"], quote=old["quote"],
                                      ttl_seconds=ttl_seconds, request_id=request_id)
        fresh["replaces"] = old["link_id"]
        fresh["repair"] = "Fresh link bound to the current saved task/version; the expired/stale URL remains invalid."
        return fresh


class OfflineClient(SyncClient):
    """Semantic alias for integrations that name the logical device explicitly."""


class SyncRepository:
    """Small factory; all state remains in the existing LearnForge repository."""

    def __init__(self, root: Any, *, clock: Any = None):
        self.root = root
        self.clock = clock

    def client(self, client_id: str, workspace_id: str, learner_id: str, goal_id: str,
               **kwargs) -> SyncClient:
        if self.clock is not None:
            kwargs.setdefault("clock", self.clock)
        return SyncClient(self.root, client_id, workspace_id, learner_id, goal_id, **kwargs)

    connect_client = client


OfflineSync = SyncRepository
