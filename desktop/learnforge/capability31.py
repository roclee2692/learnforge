"""Dynamic, no-pack capability maps for LearnForge Beta stage 3.

The module deliberately uses general-domain operations rather than a library of
subject-specific lesson cards.  A goal starts as one observable practice target
unless the caller supplies (or explicitly writes) a decomposition.  Splitting,
merging and prerequisites can then grow a DAG without loading a subject pack.

Primary API::

    session = CapabilityMap(root)
    started = session.start(
        goal="Make a consistent set of portrait photographs",
        known_parts=["Operate the camera"],
        minutes=35,
        materials=["camera", "window"],
        success_criterion="Three portraits meet the stated exposure checklist",
    )
    task = started["task"]
    session.record_result(task["capability_id"], True,
                          observation="Checklist inspected for three images")

Every mutating session operation is lock + reload + atomic replace.  Evidence is
an append-only-in-meaning ledger inside the session document: old rows are never
removed when a retest or new criterion changes their *current* interpretation.
Promotion uses a separate versioned :class:`PackRegistry`, also atomically
persisted.  Public exports are allowlisted and contain evidence digests rather
than learner evidence references, answers, artifacts, observations or prefs.

This module is intentionally not wired into the CLI/service yet.  Its only
repository dependency is the existing storage helper module.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any, Callable, Iterable, Mapping

from .store import LFError, atomic_write_text, file_lock

CONTRACT = "learnforge.capability-map.v1"
PACK_CONTRACT = "learnforge.reusable-capability-pack.v1"
REGISTRY_CONTRACT = "learnforge.capability-pack-registry.v1"
SCHEMA_VERSION = 1
_ACTIVE_ARCHIVED = {"split", "merged"}
_FINISHED = {"known", "skipped_known", "mastered"}
_PRIVATE_KEYS = {
    "answer", "answers", "learneranswer", "learneranswers",
    "artifact", "artifacts", "learnerartifact", "learnerartifacts",
    "preference", "preferences", "learnerpreference", "learnerpreferences",
    "observation", "observations", "knownparts", "private", "history",
}

__all__ = [
    "CapabilityMap", "CapabilitySession", "PackRegistry", "CapabilityError",
    "CycleError", "EvidenceError", "VersionConflict", "start_goal",
    "public_export", "CONTRACT", "PACK_CONTRACT",
]


class CapabilityError(LFError):
    """Base error for invalid capability-map operations."""


class CycleError(CapabilityError):
    """A prerequisite edit would introduce a directed cycle."""


class EvidenceError(CapabilityError):
    """A reusable pack lacks genuine, currently valid practice evidence."""


class VersionConflict(CapabilityError):
    """Optimistic pack-version check failed."""

    def __init__(self, expected: int, current: int):
        self.expected = expected
        self.current = current
        super().__init__(f"Pack version conflict: expected {expected}, current {current}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _root_path(root: Any) -> Path:
    # Path itself has a ``.root`` attribute ("/" on POSIX), so only unwrap
    # store.Data-like objects after excluding ordinary path inputs.
    value = root if isinstance(root, (str, Path)) else getattr(root, "root", root)
    return Path(value).expanduser().resolve()


def _identifier(value: str, field: str = "id") -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", value):
        raise CapabilityError(f"{field} must be 1-80 safe ASCII identifier characters")
    return value


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CapabilityError(f"{field} must be a non-empty string")
    return value.strip()


def _minutes(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CapabilityError("minutes must be a positive finite number")
    if not math.isfinite(value) or value <= 0:
        raise CapabilityError("minutes must be a positive finite number")
    return max(1, int(math.ceil(value)))


def _strings(value: Any, field: str, *, allow_none: bool = False) -> list[str]:
    if value is None and allow_none:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise CapabilityError(f"{field} must be a string or a list of strings")
    out: list[str] = []
    for item in value:
        item = _text(item, field)
        if item not in out:
            out.append(item)
    return out


def _part(value: Any, field: str = "capability") -> dict[str, Any]:
    if isinstance(value, str):
        return {"name": _text(value, field)}
    if not isinstance(value, Mapping):
        raise CapabilityError(f"each {field} must be a name or an object")
    out = dict(value)
    out["name"] = _text(out.get("name"), f"{field}.name")
    if out.get("id") is not None:
        out["id"] = _identifier(out["id"], f"{field}.id")
    return out


def _parts(value: Any, field: str) -> list[dict[str, Any]]:
    if isinstance(value, (str, Mapping)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise CapabilityError(f"{field} must be a list")
    return [_part(v, field) for v in value]


def _json_document(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True,
                          allow_nan=False) + "\n"
    except (TypeError, ValueError) as e:
        raise CapabilityError(f"state must contain finite JSON values: {e}") from e


def _normal_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key).casefold())


def _private_paths(value: Any, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            child = f"{path}/{key}"
            if _normal_key(key) in _PRIVATE_KEYS:
                found.append(child)
            found.extend(_private_paths(item, child))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found.extend(_private_paths(item, f"{path}/{i}"))
    return found


def _diff(before: Any, after: Any, path: str = "") -> list[dict[str, Any]]:
    """Small deterministic JSON diff used for promotion previews."""
    if before == after:
        return []
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        out: list[dict[str, Any]] = []
        for key in sorted(set(before) | set(after)):
            p = f"{path}/{key}"
            if key not in before:
                out.append({"op": "add", "path": p, "after": deepcopy(after[key])})
            elif key not in after:
                out.append({"op": "remove", "path": p, "before": deepcopy(before[key])})
            else:
                out.extend(_diff(before[key], after[key], p))
        return out
    if isinstance(before, list) and isinstance(after, list):
        out = []
        for i in range(max(len(before), len(after))):
            p = f"{path}/{i}"
            if i >= len(before):
                out.append({"op": "add", "path": p, "after": deepcopy(after[i])})
            elif i >= len(after):
                out.append({"op": "remove", "path": p, "before": deepcopy(before[i])})
            else:
                out.extend(_diff(before[i], after[i], p))
        return out
    return [{"op": "replace", "path": path or "/", "before": deepcopy(before),
             "after": deepcopy(after)}]


class CapabilityMap:
    """One dynamically constructed learning goal and its capability DAG.

    ``root`` may be a repository path or ``store.Data``.  ``goal_id`` selects an
    independent file below ``learner/capability31/``; no existing pack is read.
    """

    def __init__(self, root: Any, goal_id: str = "current"):
        self.root = _root_path(root)
        self.goal_id = _identifier(goal_id, "goal_id")
        self.path = self.root / "learner" / "capability31" / f"{self.goal_id}.json"
        self._state: dict[str, Any] | None = None

    # ------------------------------------------------------------- persistence
    def _read(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise CapabilityError(f"Cannot read capability map {self.goal_id}: {e}") from e
        if not isinstance(state, dict) or state.get("contract") != CONTRACT:
            raise CapabilityError("Not a LearnForge capability-map document")
        if state.get("schema_version") != SCHEMA_VERSION or state.get("goal_id") != self.goal_id:
            raise CapabilityError("Unsupported or mismatched capability-map document")
        self._validate(state)
        return state

    def _save(self, state: dict[str, Any]) -> None:
        atomic_write_text(self.path, _json_document(state))

    def _edit(self, operation: str, mutator: Callable[[dict[str, Any]], Any]) -> Any:
        """Serialize read/modify/write and never retain a failed mutation."""
        with file_lock(self.path):
            state = self._read()
            if state is None:
                raise CapabilityError("Goal has not been started")
            before = deepcopy(state)
            result = mutator(state)
            if state != before:
                state["revision"] += 1
                state["updated_at"] = _now()
                state.setdefault("history", []).append({
                    "operation": operation, "revision": state["revision"], "at": state["updated_at"],
                })
                self._validate(state)
                self._save(state)
            self._state = deepcopy(state)
            return deepcopy(result)

    def snapshot(self) -> dict[str, Any]:
        """Return a defensive copy; callers cannot mutate persisted state."""
        with file_lock(self.path):
            state = self._read()
        if state is None:
            raise CapabilityError("Goal has not been started")
        return deepcopy(state)

    @property
    def revision(self) -> int:
        return int(self.snapshot()["revision"])

    # ------------------------------------------------------------------ DAG
    @staticmethod
    def _active(state: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        return {cid: c for cid, c in state["capabilities"].items()
                if c.get("status") not in _ACTIVE_ARCHIVED}

    @staticmethod
    def _validate_dag(capabilities: Mapping[str, Mapping[str, Any]]) -> None:
        active = {cid: c for cid, c in capabilities.items()
                  if c.get("status") not in _ACTIVE_ARCHIVED}
        for cid, cap in active.items():
            if len(cap.get("prereqs", [])) != len(set(cap.get("prereqs", []))):
                raise CapabilityError(f"Duplicate prerequisite on {cid}")
            for prereq in cap.get("prereqs", []):
                if prereq not in active:
                    raise CapabilityError(f"Unknown or archived prerequisite {prereq}")
                if prereq == cid:
                    raise CycleError(f"Self-prerequisite is not allowed: {cid}")
        visiting: set[str] = set()
        done: set[str] = set()

        def visit(cid: str, trail: list[str]) -> None:
            if cid in done:
                return
            if cid in visiting:
                cycle = trail[trail.index(cid):] + [cid] if cid in trail else trail + [cid]
                raise CycleError("Prerequisite cycle rejected: " + " -> ".join(cycle))
            visiting.add(cid)
            for prereq in active[cid].get("prereqs", []):
                visit(prereq, trail + [cid])
            visiting.remove(cid)
            done.add(cid)

        for cid in active:
            visit(cid, [])

    def _validate(self, state: Mapping[str, Any]) -> None:
        if not isinstance(state.get("capabilities"), dict):
            raise CapabilityError("capabilities must be an object")
        self._validate_dag(state["capabilities"])
        evidence = state.get("evidence", {})
        if not isinstance(evidence, dict):
            raise CapabilityError("evidence must be an object")
        for cid, cap in state["capabilities"].items():
            if cap.get("id") != cid:
                raise CapabilityError("Capability id/key mismatch")
            for ref in cap.get("evidence_refs", []):
                if ref not in evidence:
                    raise CapabilityError(f"Missing evidence reference {ref}")

    @staticmethod
    def _resolve(state: Mapping[str, Any], capability_id: str) -> str:
        caps = state["capabilities"]
        if capability_id in caps:
            return capability_id
        matches = [cid for cid, cap in caps.items()
                   if cap.get("name", "").casefold() == str(capability_id).casefold()]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise CapabilityError(f"Ambiguous capability name: {capability_id}")
        raise CapabilityError(f"Unknown capability: {capability_id}")

    @staticmethod
    def _new_id(state: dict[str, Any], requested: str | None = None) -> str:
        if requested is not None:
            requested = _identifier(requested, "capability.id")
            if requested in state["capabilities"]:
                raise CapabilityError(f"Capability already exists: {requested}")
            return requested
        while True:
            cid = f"cap-{state['next_capability']}"
            state["next_capability"] += 1
            if cid not in state["capabilities"]:
                return cid

    def _create(self, state: dict[str, Any], spec: Mapping[str, Any], *,
                default_materials: Iterable[str] = (), default_minutes: int,
                status: str = "ready", branch: str | None = None) -> str:
        cid = self._new_id(state, spec.get("id"))
        base = _minutes(spec.get("minutes", default_minutes))
        materials = (_strings(spec.get("materials"), "capability.materials")
                     if spec.get("materials") is not None else list(default_materials))
        cap = {
            "id": cid, "name": _text(spec.get("name"), "capability.name"),
            "status": status, "known": status in {"known", "skipped_known"},
            "prereqs": [], "materials": materials,
            "base_minutes": base, "task_minutes": base,
            "branch": branch or cid, "paused": False,
            "evidence_refs": [], "lineage_evidence_refs": [],
            "task_version": 1, "task": None, "superseded_by": [],
        }
        state["capabilities"][cid] = cap
        state["order"].append(cid)
        return cid

    @staticmethod
    def _order_key(state: Mapping[str, Any], cid: str) -> tuple[int, str]:
        try:
            return state["order"].index(cid), cid
        except ValueError:
            return len(state["order"]), cid

    def _ordered(self, state: Mapping[str, Any], ids: Iterable[str]) -> list[str]:
        return sorted(set(ids), key=lambda cid: self._order_key(state, cid))

    @staticmethod
    def _descendants(state: Mapping[str, Any], roots: Iterable[str]) -> set[str]:
        roots = set(roots)
        found: set[str] = set()
        changed = True
        active = CapabilityMap._active(state)
        while changed:
            changed = False
            for cid, cap in active.items():
                if cid not in roots and cid not in found and any(p in roots or p in found for p in cap["prereqs"]):
                    found.add(cid)
                    changed = True
        return found

    @staticmethod
    def _satisfied(state: Mapping[str, Any], cap: Mapping[str, Any]) -> bool:
        caps = state["capabilities"]
        return all(p in caps and caps[p]["status"] in _FINISHED and not caps[p].get("paused")
                   for p in cap.get("prereqs", []))

    @staticmethod
    def _invalidate(cap: dict[str, Any]) -> None:
        cap["task_version"] += 1
        cap["task"] = None

    def _task(self, state: dict[str, Any], cid: str) -> dict[str, Any]:
        cap = state["capabilities"][cid]
        if cap.get("task") is not None:
            return cap["task"]
        goal = state["goal"]
        criterion = goal["success_criterion"]
        materials = list(cap.get("materials", []))
        minutes = min(cap["task_minutes"], goal["minutes"])
        if materials:
            action = (f"Using only {', '.join(materials)}, make one genuine attempt at "
                      f"'{cap['name']}' for the goal '{goal['text']}'. Spend at most {minutes} "
                      "minutes, keep the observable result, and write down the check you performed.")
        else:
            action = (f"Make the smallest genuine attempt at '{cap['name']}' for '{goal['text']}' "
                      f"using no additional materials, for at most {minutes} minutes. If an attempt "
                      "is impossible, stop at and record the exact missing-resource step; never "
                      "simulate a successful result.")
        task = {
            "id": f"{self.goal_id}:{cid}:t{cap['task_version']}",
            "capability_id": cid, "capability": cap["name"],
            "branch": cap.get("branch", cid), "action": action,
            "completion_criterion": (
                f"Record one observable result for '{cap['name']}' and check it against: "
                f"{criterion}. Mark it passed only if that result meets the criterion; otherwise "
                "record the mismatch or concrete blocker."
            ),
            "reason": (f"'{cap['name']}' is unresolved and all of its recorded prerequisites are "
                       f"satisfied. The attempt is capped at {minutes} minutes and restricted to "
                       "currently available materials."),
            "minutes": minutes, "materials": materials,
            "task_version": cap["task_version"], "criterion_revision": goal["criterion_revision"],
        }
        cap["task"] = task
        return task

    def _next(self, state: dict[str, Any], capability_id: str | None = None,
              branch: str | None = None) -> dict[str, Any]:
        if state["status"] == "paused":
            return {"status": "paused", "task": None, "next_task": None,
                    "completion_criterion": None, "reason": "The whole goal is paused."}
        active = self._active(state)
        selected: str | None = None
        if capability_id is not None:
            selected = self._resolve(state, capability_id)
            if selected not in active:
                return {"status": state["capabilities"][selected]["status"], "task": None,
                        "next_task": None, "completion_criterion": None,
                        "reason": "Archived structural nodes do not receive new tasks."}
        if branch is not None:
            branch = self._resolve(state, branch)
        candidates = []
        for cid, cap in active.items():
            if selected is not None and cid != selected:
                continue
            if branch is not None and cid != branch and cap.get("branch") != branch:
                continue
            if cap.get("paused") or cap["status"] in _FINISHED:
                continue
            candidates.append(cid)
        ready = [cid for cid in candidates if self._satisfied(state, active[cid])]
        ready = self._ordered(state, ready)
        if ready:
            cid = ready[0]
            task = self._task(state, cid)
            if state["status"] == "complete":
                state["status"] = "active"
            return {"status": "active", "task": task, "next_task": task,
                    "capability_id": cid, "completion_criterion": task["completion_criterion"],
                    "reason": task["reason"]}
        if not candidates:
            if selected is not None and active[selected].get("paused"):
                return {"status": "paused", "task": None, "next_task": None,
                        "completion_criterion": None, "reason": "This capability is paused."}
            if selected is not None and active[selected]["status"] in _FINISHED:
                return {"status": active[selected]["status"], "task": None, "next_task": None,
                        "completion_criterion": state["goal"]["success_criterion"],
                        "reason": "This capability has no unresolved practice task."}
            if not active or all(c["status"] in _FINISHED or c.get("paused") for c in active.values()):
                if active and all(c["status"] in _FINISHED for c in active.values()):
                    state["status"] = "complete"
                    return {"status": "complete", "task": None, "next_task": None,
                            "completion_criterion": state["goal"]["success_criterion"],
                            "reason": "Every reusable capability has current passing evidence or was explicitly known."}
            return {"status": "paused" if branch is not None else state["status"],
                    "task": None, "next_task": None, "completion_criterion": None,
                    "reason": "No unresolved capability in this selection is currently available."}
        blocked = {cid: [p for p in active[cid]["prereqs"]
                         if p not in active or active[p]["status"] not in _FINISHED or active[p].get("paused")]
                   for cid in candidates}
        return {"status": "blocked", "task": None, "next_task": None,
                "completion_criterion": None, "reason": "Prerequisites or branch pauses must be resolved first.",
                "blocked_by": blocked}

    def next_task(self, capability_id: str | None = None, *, branch: str | None = None) -> dict[str, Any]:
        return self._edit("issue_task", lambda s: self._next(s, capability_id, branch))

    current_task = next_task

    def branches(self) -> list[dict[str, Any]]:
        state = self.snapshot()
        grouped: dict[str, list[str]] = {}
        for cid, cap in self._active(state).items():
            grouped.setdefault(cap.get("branch", cid), []).append(cid)
        out = []
        for branch, ids in grouped.items():
            ids = self._ordered(state, ids)
            ready = [cid for cid in ids if state["capabilities"][cid]["status"] not in _FINISHED
                     and not state["capabilities"][cid].get("paused")
                     and self._satisfied(state, state["capabilities"][cid])]
            out.append({"branch": branch, "capability_ids": ids, "ready": ready,
                        "paused": all(state["capabilities"][cid].get("paused") for cid in ids),
                        "statuses": {cid: state["capabilities"][cid]["status"] for cid in ids},
                        "evidence_refs": [ref for cid in ids
                                          for ref in state["capabilities"][cid]["evidence_refs"]]})
        return out

    # ------------------------------------------------------------------ start
    @staticmethod
    def _questions(goal: Any, known_parts: Any, minutes: Any, materials: Any,
                   success_criterion: Any) -> list[dict[str, str]]:
        """Ask only for absent inputs that change the actual plan or its outcome."""
        questions = []
        if goal is None or (isinstance(goal, str) and not goal.strip()):
            questions.append({"field": "goal", "question": "What observable outcome do you want to achieve?",
                              "why_outcome_changing": "It defines the practice target."})
        if known_parts is None:
            questions.append({"field": "known_parts", "question": "Which parts can you already perform and should be skipped?",
                              "why_outcome_changing": "Known parts change which capabilities receive practice."})
        if minutes is None:
            questions.append({"field": "minutes", "question": "How many minutes are available for the next attempt?",
                              "why_outcome_changing": "It changes the executable task size."})
        if materials is None:
            questions.append({"field": "materials", "question": "Which materials or tools are currently available? An empty answer is valid.",
                              "why_outcome_changing": "It changes what can genuinely be attempted."})
        if success_criterion is None or (isinstance(success_criterion, str) and not success_criterion.strip()):
            questions.append({"field": "success_criterion", "question": "What observable result will count as success?",
                              "why_outcome_changing": "It determines whether an attempt passes."})
        return questions

    def start(self, *, goal: str, known_parts: Any, minutes: int, materials: Any,
              success_criterion: str, capabilities: Any = None,
              preferences: Mapping[str, Any] | None = None) -> dict[str, Any]:
        questions = self._questions(goal, known_parts, minutes, materials, success_criterion)
        if questions:
            return {"status": "needs_clarification", "clarifying_questions": questions,
                    "questions": questions, "task": None, "next_task": None}
        goal = _text(goal, "goal")
        criterion = _text(success_criterion, "success_criterion")
        minutes = _minutes(minutes)
        available = _strings(materials, "materials")
        known_specs = _parts(known_parts, "known_parts")
        if capabilities is None:
            # Only explicit structural punctuation causes decomposition.  There is
            # no default three-step/three-card curriculum.
            chunks = [x.strip() for x in re.split(r"(?:\r?\n+|[;；])", goal) if x.strip()]
            target_specs = [_part(x) for x in chunks]
        else:
            target_specs = _parts(capabilities, "capabilities")
        if not target_specs:
            raise CapabilityError("At least one target capability is required")
        start_fingerprint = _digest({
            "goal": goal, "known_parts": known_specs, "minutes": minutes,
            "materials": available, "success_criterion": criterion,
            "capabilities": target_specs,
        })
        with file_lock(self.path):
            existing = self._read()
            if existing is not None:
                same = existing.get("start_fingerprint") == start_fingerprint
                if not same:
                    raise CapabilityError("Goal already exists; use another goal_id or revise it explicitly")
                result = self._next(existing)
                if existing != self._read():
                    self._save(existing)
                result.update(goal_id=self.goal_id, dynamic=True, pack=None,
                              clarifying_questions=[], idempotent_start=True,
                              capabilities=deepcopy(existing["capabilities"]))
                self._state = deepcopy(existing)
                return deepcopy(result)
            now = _now()
            state: dict[str, Any] = {
                "contract": CONTRACT, "schema_version": SCHEMA_VERSION,
                "goal_id": self.goal_id, "revision": 0, "plan_revision": 0,
                "created_at": now, "updated_at": now, "status": "active",
                "dynamic": True, "pack": None, "start_fingerprint": start_fingerprint,
                "goal": {"text": goal, "success_criterion": criterion,
                         "minutes": minutes, "criterion_revision": 1,
                         "criterion_history": []},
                "known_parts": [k["name"] for k in known_specs],
                "materials": available, "lost_materials": [],
                "preferences": dict(preferences or {}),
                "capabilities": {}, "order": [], "next_capability": 1,
                "evidence": {}, "next_evidence": 1, "replans": [], "history": [],
            }
            targets = [self._create(state, spec, default_materials=available,
                                    default_minutes=min(20, minutes)) for spec in target_specs]
            aliases: dict[str, str] = {}
            for spec, cid in zip(target_specs, targets):
                aliases[spec["name"].casefold()] = cid
                if spec.get("id"):
                    aliases[spec["id"].casefold()] = cid
            extra_known: list[str] = []
            for spec in known_specs:
                match = aliases.get(spec["name"].casefold()) or aliases.get(spec.get("id", "").casefold())
                if match:
                    cap = state["capabilities"][match]
                    cap.update(status="known", known=True, task=None)
                else:
                    cid = self._create(state, spec, default_materials=[],
                                       default_minutes=min(20, minutes), status="known")
                    extra_known.append(cid)
                    aliases[spec["name"].casefold()] = cid
                    if spec.get("id"):
                        aliases[spec["id"].casefold()] = cid
            # Resolve declared dependencies after every user-supplied alias exists.
            for spec, cid in zip(target_specs, targets):
                raw = spec.get("prereqs", spec.get("prerequisites", []))
                refs = _strings(raw, "capability.prereqs")
                resolved = []
                for ref in refs + extra_known:
                    dep = aliases.get(ref.casefold(), ref if ref in state["capabilities"] else None)
                    if dep is None:
                        raise CapabilityError(f"Unknown prerequisite in start: {ref}")
                    if dep not in resolved:
                        resolved.append(dep)
                state["capabilities"][cid]["prereqs"] = resolved
            if all(state["capabilities"][cid]["status"] in _FINISHED for cid in targets):
                integrated = self._create(state, {"name": f"Integrated check: {goal}"},
                                          default_materials=available,
                                          default_minutes=min(20, minutes))
                state["capabilities"][integrated]["prereqs"] = list(targets)
                targets.append(integrated)
            self._validate(state)
            first = self._next(state)
            state["revision"] = 1
            state["history"].append({"operation": "start", "revision": 1, "at": now})
            self._save(state)
            self._state = deepcopy(state)
            first.update(goal_id=self.goal_id, revision=1, dynamic=True, pack=None,
                         clarifying_questions=[], idempotent_start=False,
                         capabilities=deepcopy(state["capabilities"]))
            return deepcopy(first)

    # -------------------------------------------------------------- map edits
    def revise_criterion(self, success_criterion: str) -> dict[str, Any]:
        criterion = _text(success_criterion, "success_criterion")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            old = state["goal"]["success_criterion"]
            if old == criterion:
                return {"changed": False, "affected_capability_ids": [],
                        "old_evidence_validity": [], "task": self._next(state)["task"]}
            state["goal"]["criterion_history"].append({
                "old": old, "new": criterion,
                "revision": state["goal"]["criterion_revision"], "at": _now(),
            })
            state["goal"]["success_criterion"] = criterion
            state["goal"]["criterion_revision"] += 1
            affected, explanations = [], []
            for cid, cap in self._active(state).items():
                if cap["status"] in {"known", "skipped_known"}:
                    continue
                affected.append(cid)
                self._invalidate(cap)
                for ref in cap["evidence_refs"]:
                    ev = state["evidence"][ref]
                    if ev["outcome"] == "pass" and ev["validity"] == "current":
                        ev["validity"] = "historical_criterion"
                        explanations.append({
                            "evidence_ref": ref, "validity": ev["validity"],
                            "explanation": "The observation remains authentic, but it measured the former success criterion and cannot prove the revised one.",
                        })
                if cap["status"] == "mastered":
                    cap["status"] = "needs_retest"
            state["status"] = "active"
            receipt = self._replan(state, "criterion_revised", affected, explanations,
                                   "Only capabilities assessed by the old criterion were replanned; explicitly known skips remain unchanged.")
            receipt["changed"] = True
            receipt["task"] = self._next(state)["task"]
            return receipt

        return self._edit("revise_criterion", mutate)

    revise_success_criterion = revise_criterion

    def skip_known(self, capability_id: str, reason: str = "Learner explicitly identified this part as known") -> dict[str, Any]:
        reason = _text(reason, "reason")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            cid = self._resolve(state, capability_id)
            cap = state["capabilities"][cid]
            if cap["status"] in _ACTIVE_ARCHIVED:
                raise CapabilityError("Cannot skip an archived structural node")
            changed = cap["status"] not in {"known", "skipped_known"}
            if changed:
                cap.update(status="skipped_known", known=True, skip_reason=reason, task=None)
            return {"capability_id": cid, "status": cap["status"], "changed": changed,
                    "evidence_created": False,
                    "evidence_note": "Known/skip is a routing decision, not observed practice evidence.",
                    "next_task": self._next(state)["task"]}

        return self._edit("skip_known", mutate)

    def add_prerequisite(self, capability_id: str, prerequisite_id: str) -> dict[str, Any]:
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            cid, prereq = self._resolve(state, capability_id), self._resolve(state, prerequisite_id)
            active = self._active(state)
            if cid not in active or prereq not in active:
                raise CapabilityError("Prerequisites must reference active capabilities")
            if prereq in active[cid]["prereqs"]:
                return {"changed": False, "capability_id": cid, "prerequisite_id": prereq,
                        "task": self._next(state, cid)["task"]}
            active[cid]["prereqs"].append(prereq)
            self._validate_dag(state["capabilities"])  # raises before anything is written
            affected = {cid} | self._descendants(state, {cid})
            for item in affected:
                self._invalidate(state["capabilities"][item])
            receipt = self._replan(state, "prerequisite_added", affected, [],
                                   "Only the capability and its downstream dependents changed readiness.")
            receipt.update(changed=True, capability_id=cid, prerequisite_id=prereq)
            receipt["task"] = self._next(state, cid)["task"]
            return receipt

        return self._edit("add_prerequisite", mutate)

    def add_capability(self, name: str, *, capability_id: str | None = None,
                       prereqs: Iterable[str] = (), materials: Any = None,
                       minutes: int | None = None) -> dict[str, Any]:
        spec = _part({"name": name, **({"id": capability_id} if capability_id else {})})

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            cid = self._create(state, spec, default_materials=state["materials"] if materials is None
                               else _strings(materials, "materials"),
                               default_minutes=min(20, state["goal"]["minutes"]) if minutes is None else _minutes(minutes))
            deps = []
            for ref in _strings(prereqs, "prereqs"):
                dep = self._resolve(state, ref)
                if dep not in self._active(state):
                    raise CapabilityError("Prerequisite must be active")
                if dep not in deps:
                    deps.append(dep)
            state["capabilities"][cid]["prereqs"] = deps
            self._validate_dag(state["capabilities"])
            state["status"] = "active"
            return {"capability_id": cid, "capability": deepcopy(state["capabilities"][cid]),
                    "next_task": self._next(state)["task"]}

        return self._edit("add_capability", mutate)

    def split_capability(self, capability_id: str, parts: Any) -> dict[str, Any]:
        specs = _parts(parts, "parts")
        if len(specs) < 2:
            raise CapabilityError("Split requires at least two independently named parts")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            cid = self._resolve(state, capability_id)
            original = state["capabilities"][cid]
            if original["status"] in _ACTIVE_ARCHIVED:
                raise CapabilityError("Capability has already been split or merged")
            children = []
            inherited_status = "known" if original["status"] in {"known", "skipped_known"} else "ready"
            for spec in specs:
                child = self._create(state, spec, default_materials=original["materials"],
                                     default_minutes=original["base_minutes"],
                                     status=inherited_status, branch=original.get("branch", cid))
                state["capabilities"][child]["lineage_evidence_refs"] = list(dict.fromkeys(
                    original["evidence_refs"] + original.get("lineage_evidence_refs", [])))
                children.append(child)
            aliases = {state["capabilities"][child]["name"].casefold(): child for child in children}
            aliases.update({spec["id"].casefold(): child for spec, child in zip(specs, children) if spec.get("id")})
            for spec, child in zip(specs, children):
                prereqs = list(original["prereqs"])
                for ref in _strings(spec.get("prereqs", []), "part.prereqs"):
                    dep = aliases.get(ref.casefold())
                    if dep is None:
                        dep = self._resolve(state, ref)
                    if dep not in prereqs:
                        prereqs.append(dep)
                state["capabilities"][child]["prereqs"] = prereqs
            dependents = [other for other, cap in self._active(state).items()
                          if cid in cap["prereqs"] and other not in children]
            for other in dependents:
                prereqs = state["capabilities"][other]["prereqs"]
                prereqs[:] = [p for p in prereqs if p != cid]
                for child in children:
                    if child not in prereqs:
                        prereqs.append(child)
            original["status"] = "split"
            original["superseded_by"] = children
            original["task"] = None
            original["paused"] = False
            self._validate_dag(state["capabilities"])
            affected = set(children) | set(dependents)
            for item in dependents:
                self._invalidate(state["capabilities"][item])
            explanations = [{"evidence_ref": ref, "validity": state["evidence"][ref]["validity"],
                             "explanation": "Composite evidence remains attached to the archived parent; it is not copied as proof of mastery of each split part."}
                            for ref in original["evidence_refs"]]
            receipt = self._replan(state, "capability_split", affected, explanations,
                                   "Only the new parts and capabilities depending on the former composite were replanned.")
            receipt.update(split=cid, capability_ids=children)
            receipt["task"] = self._next(state)["task"]
            return receipt

        return self._edit("split_capability", mutate)

    split = split_capability

    def merge_capabilities(self, capability_ids: Iterable[str], name: str | None = None,
                           *, capability_id: str | None = None) -> dict[str, Any]:
        ids = _strings(capability_ids, "capability_ids")
        if len(ids) < 2 or len(set(ids)) != len(ids):
            raise CapabilityError("Merge requires at least two distinct capabilities")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            sources = [self._resolve(state, cid) for cid in ids]
            if len(set(sources)) != len(sources):
                raise CapabilityError("Merge inputs resolve to the same capability more than once")
            active = self._active(state)
            if any(cid not in active for cid in sources):
                raise CapabilityError("Cannot merge an archived structural node")
            merged_name = _text(name, "name") if name is not None else " + ".join(active[c]["name"] for c in sources)
            source_set = set(sources)
            prereqs = []
            for cid in sources:
                for dep in active[cid]["prereqs"]:
                    if dep not in source_set and dep not in prereqs:
                        prereqs.append(dep)
            materials = []
            for cid in sources:
                for material in active[cid]["materials"]:
                    if material not in materials:
                        materials.append(material)
            new_id = self._create(state, {"name": merged_name, "id": capability_id} if capability_id
                                  else {"name": merged_name}, default_materials=materials,
                                  default_minutes=max(active[c]["base_minutes"] for c in sources),
                                  branch=active[sources[0]].get("branch", sources[0]))
            state["capabilities"][new_id]["prereqs"] = prereqs
            lineage = []
            for cid in sources:
                lineage.extend(active[cid]["evidence_refs"])
                lineage.extend(active[cid].get("lineage_evidence_refs", []))
            state["capabilities"][new_id]["lineage_evidence_refs"] = list(dict.fromkeys(lineage))
            dependents = []
            for other, cap in active.items():
                if other in source_set:
                    continue
                if any(p in source_set for p in cap["prereqs"]):
                    dependents.append(other)
                    cap["prereqs"] = [p for p in cap["prereqs"] if p not in source_set]
                    if new_id not in cap["prereqs"]:
                        cap["prereqs"].append(new_id)
            for cid in sources:
                state["capabilities"][cid].update(status="merged", superseded_by=[new_id],
                                                  task=None, paused=False)
            self._validate_dag(state["capabilities"])
            affected = {new_id, *dependents}
            for other in dependents:
                self._invalidate(state["capabilities"][other])
            explanations = [{"evidence_ref": ref, "validity": state["evidence"][ref]["validity"],
                             "explanation": "The component observation remains valid in lineage, but merged performance needs its own integrated evidence."}
                            for ref in state["capabilities"][new_id]["lineage_evidence_refs"]]
            receipt = self._replan(state, "capability_merged", affected, explanations,
                                   "Only the integrated capability and downstream dependents were replanned.")
            receipt.update(merged=sources, capability_id=new_id)
            receipt["task"] = self._next(state, new_id)["task"]
            return receipt

        return self._edit("merge_capabilities", mutate)

    merge = merge_capabilities

    # ------------------------------------------------------- pausing / budget
    def pause(self, capability_id: str | None = None, *, include_descendants: bool = False) -> dict[str, Any]:
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            if capability_id is None:
                state["status"] = "paused"
                return {"status": "paused", "scope": "goal", "capability_ids": list(self._active(state))}
            cid = self._resolve(state, capability_id)
            ids = {cid}
            if include_descendants:
                ids |= self._descendants(state, {cid})
            for item in ids:
                state["capabilities"][item]["paused"] = True
            return {"status": "paused", "scope": "branch" if include_descendants else "capability",
                    "capability_ids": self._ordered(state, ids), "other_branches_unchanged": True}

        return self._edit("pause", mutate)

    def resume(self, capability_id: str | None = None, *, include_descendants: bool = False) -> dict[str, Any]:
        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            if capability_id is None:
                state["status"] = "active"
            else:
                cid = self._resolve(state, capability_id)
                ids = {cid}
                if include_descendants:
                    ids |= self._descendants(state, {cid})
                for item in ids:
                    state["capabilities"][item]["paused"] = False
            result = self._next(state)
            return {"status": result["status"], "task": result["task"],
                    "next_task": result["task"], "reason": result["reason"]}

        return self._edit("resume", mutate)

    def pause_branch(self, capability_id: str) -> dict[str, Any]:
        return self.pause(capability_id, include_descendants=True)

    def resume_branch(self, capability_id: str) -> dict[str, Any]:
        return self.resume(capability_id, include_descendants=True)

    def _replan(self, state: dict[str, Any], trigger: str, affected: Iterable[str],
                explanations: list[dict[str, Any]], reason: str) -> dict[str, Any]:
        affected = self._ordered(state, affected)
        state["plan_revision"] += 1
        active = self._active(state)
        receipt = {
            "trigger": trigger, "plan_revision": state["plan_revision"],
            "affected_capability_ids": affected,
            "unaffected_capability_ids": self._ordered(state, set(active) - set(affected)),
            "affected_only": True, "old_evidence_validity": explanations,
            "evidence_explanations": explanations,
            "evidence_note": ("Old evidence is never deleted. Listed rows explain validity changes; "
                              "every unlisted prior evidence row retains its previous validity."),
            "reason": reason,
            "at": _now(),
        }
        state.setdefault("replans", []).append(deepcopy(receipt))
        return receipt

    def revise_budget(self, minutes: int, *, capability_ids: Iterable[str] | None = None) -> dict[str, Any]:
        minutes = _minutes(minutes)

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            old = state["goal"]["minutes"]
            state["goal"]["minutes"] = minutes
            allowed = None if capability_ids is None else {self._resolve(state, x) for x in _strings(capability_ids, "capability_ids")}
            affected = []
            for cid, cap in self._active(state).items():
                if cap["status"] in _FINISHED or (allowed is not None and cid not in allowed):
                    continue
                if cap["task_minutes"] > minutes:
                    cap["task_minutes"] = minutes
                    self._invalidate(cap)
                    affected.append(cid)
            explanations = []
            for cid in affected:
                for ref in state["capabilities"][cid]["evidence_refs"]:
                    ev = state["evidence"][ref]
                    explanations.append({"evidence_ref": ref, "validity": ev["validity"],
                                         "explanation": "A budget change alters task size only; it does not alter the observation, materials, or success criterion."})
            receipt = self._replan(state, "budget_loss" if minutes < old else "budget_changed",
                                   affected, explanations,
                                   "Only pending tasks whose minute allocation exceeded the new budget were regenerated; completed evidence was not reset.")
            receipt.update(old_minutes=old, minutes=minutes)
            selection = affected[0] if affected else None
            receipt["task"] = self._next(state, selection)["task"] if selection else self._next(state)["task"]
            return receipt

        return self._edit("revise_budget", mutate)

    change_budget = revise_budget

    def material_loss(self, material: str, *, substitutes: Any = None) -> dict[str, Any]:
        material = _text(material, "material")
        replacements = _strings(substitutes or [], "substitutes")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            if material not in state["materials"]:
                raise CapabilityError(f"Material is not currently available: {material}")
            state["materials"] = [m for m in state["materials"] if m != material]
            for repl in replacements:
                if repl != material and repl not in state["materials"]:
                    state["materials"].append(repl)
            state["lost_materials"].append({"material": material, "substitutes": replacements, "at": _now()})
            direct = []
            for cid, cap in self._active(state).items():
                if material not in cap["materials"]:
                    continue
                if cap["status"] not in {"known", "skipped_known"}:
                    direct.append(cid)
                cap["materials"] = [m for m in cap["materials"] if m != material]
                for repl in replacements:
                    if repl not in cap["materials"]:
                        cap["materials"].append(repl)
            explanations = []
            invalidated_roots = set()
            for cid in direct:
                cap = state["capabilities"][cid]
                if cap["status"] not in {"known", "skipped_known"}:
                    self._invalidate(cap)
                for ref in cap["evidence_refs"]:
                    ev = state["evidence"][ref]
                    if ev["outcome"] == "pass" and ev["validity"] == "current" and material in ev.get("materials", []):
                        ev["validity"] = "original_material_conditions"
                        explanations.append({"evidence_ref": ref, "validity": ev["validity"],
                                             "explanation": f"The old observation remains valid under its original conditions, but it used unavailable material '{material}' and is not current evidence under the new constraints."})
                        invalidated_roots.add(cid)
                if cid in invalidated_roots:
                    cap["status"] = "needs_retest"
            affected = set(direct)
            for root in invalidated_roots:
                downstream = self._descendants(state, {root})
                affected |= downstream
                explanations.extend(self._invalidate_downstream(state, downstream,
                                    "A prerequisite's material-constrained evidence ceased to be current."))
            receipt = self._replan(state, "material_loss", affected, explanations,
                                   "Only capabilities that used the lost material, and dependents of invalidated mastery, were replanned.")
            receipt.update(material=material, substitutes=replacements,
                           remaining_materials=list(state["materials"]))
            selection = next((cid for cid in receipt["affected_capability_ids"]
                              if state["capabilities"][cid]["status"] not in _FINISHED), None)
            receipt["task"] = self._next(state, selection)["task"] if selection else None
            return receipt

        return self._edit("material_loss", mutate)

    lose_material = material_loss

    # --------------------------------------------------------------- evidence
    def _new_evidence_id(self, state: dict[str, Any], requested: str | None) -> str:
        if requested is not None:
            requested = _text(requested, "evidence_ref")
            if requested in state["evidence"]:
                raise EvidenceError(f"Evidence reference already exists: {requested}")
            return requested
        while True:
            ref = f"ev-{state['next_evidence']:06d}"
            state["next_evidence"] += 1
            if ref not in state["evidence"]:
                return ref

    def _invalidate_downstream(self, state: dict[str, Any], descendants: Iterable[str],
                               cause: str) -> list[dict[str, Any]]:
        explanations = []
        for cid in descendants:
            cap = state["capabilities"][cid]
            if cap["status"] in {"known", "skipped_known"}:
                continue
            self._invalidate(cap)
            had_pass = False
            for ref in cap["evidence_refs"]:
                ev = state["evidence"][ref]
                if ev["outcome"] == "pass" and ev["validity"] == "current":
                    ev["validity"] = "contingent_on_failed_prerequisite"
                    had_pass = True
                    explanations.append({"evidence_ref": ref, "validity": ev["validity"],
                                         "explanation": cause + " The downstream observation is preserved but no longer proves current end-to-end mastery."})
            cap["status"] = "needs_retest" if had_pass else "blocked"
        return explanations

    def record_evidence(self, capability_id: str, outcome: str | bool,
                        observation: str, *, answer: Any = None, artifact: Any = None,
                        materials: Any = None, evidence_ref: str | None = None,
                        retest: bool = False) -> dict[str, Any]:
        if isinstance(outcome, bool):
            outcome = "pass" if outcome else "fail"
        outcome = _text(outcome, "outcome").lower()
        if outcome not in {"pass", "fail", "counterexample"}:
            raise CapabilityError("outcome must be pass, fail, counterexample, or a boolean")
        observation = _text(observation, "observation")

        def mutate(state: dict[str, Any]) -> dict[str, Any]:
            if state["status"] == "paused":
                raise CapabilityError("Cannot record practice while the goal is paused")
            cid = self._resolve(state, capability_id)
            cap = state["capabilities"][cid]
            if cap["status"] in _ACTIVE_ARCHIVED:
                raise CapabilityError("Cannot record evidence on an archived structural node")
            if cap.get("paused"):
                raise CapabilityError("Cannot record practice while this capability is paused")
            if outcome == "pass" and not self._satisfied(state, cap):
                raise CapabilityError("Cannot pass a capability before its prerequisites are satisfied")
            used_materials = list(cap["materials"]) if materials is None else _strings(materials, "materials")
            unavailable = [m for m in used_materials if m not in state["materials"]]
            if unavailable:
                raise CapabilityError(f"Evidence cites unavailable materials: {unavailable}")
            ref = self._new_evidence_id(state, evidence_ref)
            prior_current = [state["evidence"][r] for r in cap["evidence_refs"]
                             if state["evidence"][r]["validity"] == "current"]
            explanations = []
            affected = {cid}
            if outcome in {"fail", "counterexample"}:
                for old in prior_current:
                    if old["outcome"] != "pass":
                        continue
                    old["validity"] = "superseded_by_failed_retest" if outcome == "fail" else "limited_by_counterexample"
                    explanations.append({
                        "evidence_ref": old["id"], "validity": old["validity"],
                        "explanation": ("The earlier pass remains a genuine historical observation, but the failed retest means it no longer establishes current mastery."
                                        if outcome == "fail" else
                                        "The earlier pass remains valid for the examples actually observed; the new counterexample disproves treating it as a generally sufficient rule."),
                    })
            elif outcome == "pass":
                for old in prior_current:
                    if old["outcome"] != "pass":
                        old["validity"] = "superseded_by_later_pass"
            record = {
                "id": ref, "capability_id": cid, "outcome": outcome,
                "observation": observation, "answer": deepcopy(answer),
                "artifact": deepcopy(artifact), "source": "observed_practice",
                "real": True, "at": _now(), "validity": "current",
                "criterion": state["goal"]["success_criterion"],
                "criterion_revision": state["goal"]["criterion_revision"],
                "capability_task_version": cap["task_version"],
                "materials": used_materials, "retest": bool(retest),
            }
            state["evidence"][ref] = record
            cap["evidence_refs"].append(ref)
            if outcome == "pass":
                cap["status"] = "mastered"
                cap["task"] = None
                # A later pass reopens only already-affected downstream work; no
                # unrelated capability task or evidence is touched.
                for desc in self._descendants(state, {cid}):
                    other = state["capabilities"][desc]
                    if other["status"] == "blocked" and self._satisfied(state, other):
                        other["status"] = "ready"
                receipt = {"evidence_ref": ref, "evidence_id": ref,
                           "capability_id": cid, "outcome": outcome,
                           "status": cap["status"], "old_evidence_validity": explanations,
                           "affected_capability_ids": [cid], "affected_only": True,
                           "evidence": deepcopy(record)}
                receipt["next_task"] = self._next(state)["task"]
                receipt["task"] = receipt["next_task"]
                return receipt
            cap["status"] = "needs_retry"
            self._invalidate(cap)
            had_previous_pass = bool(explanations)
            if outcome == "counterexample" or retest or had_previous_pass:
                downstream = self._descendants(state, {cid})
                affected |= downstream
                explanations.extend(self._invalidate_downstream(
                    state, downstream,
                    "An upstream retest failed or acquired a counterexample."))
            state["status"] = "active"
            trigger = "new_counterexample" if outcome == "counterexample" else (
                "failed_retest" if retest or had_previous_pass else "failed_attempt")
            receipt = self._replan(state, trigger, affected, explanations,
                                   "Only the failed/counterexample capability and its actual downstream dependents were replanned; independent branches retain their tasks and evidence.")
            receipt.update(evidence_ref=ref, evidence_id=ref, capability_id=cid,
                           outcome=outcome, status=cap["status"], evidence=deepcopy(record))
            corrective = self._next(state, cid)
            receipt["task"] = corrective["task"]
            receipt["next_task"] = corrective["task"]
            return receipt

        return self._edit("record_evidence", mutate)

    def record_result(self, capability_id: str, passed: bool, observation: str,
                      **kwargs: Any) -> dict[str, Any]:
        if not isinstance(passed, bool):
            raise CapabilityError("passed must be boolean; use record_evidence for counterexamples")
        return self.record_evidence(capability_id, "pass" if passed else "fail", observation, **kwargs)

    complete = record_result

    def failed_retest(self, capability_id: str, observation: str, **kwargs: Any) -> dict[str, Any]:
        kwargs["retest"] = True
        return self.record_evidence(capability_id, "fail", observation, **kwargs)

    def new_counterexample(self, capability_id: str, observation: str, **kwargs: Any) -> dict[str, Any]:
        return self.record_evidence(capability_id, "counterexample", observation, **kwargs)

    counterexample = new_counterexample

    # -------------------------------------------------------------- promotion
    @staticmethod
    def _current_passes(state: Mapping[str, Any], cap: Mapping[str, Any]) -> list[str]:
        refs = []
        for ref in cap["evidence_refs"]:
            ev = state["evidence"][ref]
            # Lineage refs are deliberately not direct proof of an integrated node.
            if (ev["capability_id"] == cap["id"] and ev["outcome"] == "pass" and
                    ev["validity"] == "current" and ev.get("real") is True and
                    ev.get("source") == "observed_practice" and ev.get("observation", "").strip()):
                refs.append(ref)
        return refs

    def _pack_candidate(self, state: dict[str, Any], pack_id: str,
                        evidence_refs: Iterable[str] | None) -> dict[str, Any]:
        pack_id = _identifier(pack_id, "pack_id")
        reusable = {cid: cap for cid, cap in self._active(state).items()
                    if cap["status"] not in {"known", "skipped_known"}}
        if not reusable:
            raise EvidenceError("No practiced capabilities are eligible for a reusable pack")
        direct_refs: dict[str, list[str]] = {}
        for cid, cap in reusable.items():
            refs = self._current_passes(state, cap)
            if not refs:
                raise EvidenceError(f"Capability '{cap['name']}' has no current real passing evidence")
            direct_refs[cid] = refs
        all_refs = [ref for refs in direct_refs.values() for ref in refs]
        if evidence_refs is None:
            selected = all_refs
        else:
            selected = list(dict.fromkeys(_strings(list(evidence_refs), "evidence_refs")))
            if not selected:
                raise EvidenceError("Promotion needs real evidence references")
            for ref in selected:
                if ref not in state["evidence"]:
                    raise EvidenceError(f"Evidence reference does not exist: {ref}")
                ev = state["evidence"][ref]
                if ref not in all_refs:
                    raise EvidenceError(f"Evidence reference is not current passing evidence for this pack: {ref}")
            for cid, cap in reusable.items():
                if not any(ref in selected for ref in direct_refs[cid]):
                    raise EvidenceError(f"No selected real evidence reference covers '{cap['name']}'")
        pack_caps = []
        for cid in self._ordered(state, reusable):
            cap = reusable[cid]
            pack_caps.append({
                "id": cid, "name": cap["name"],
                "prereqs": [p for p in cap["prereqs"] if p in reusable],
                "materials": list(cap["materials"]),
                "suggested_minutes": cap["base_minutes"],
                "task_template": {
                    "action": (f"Make an observable attempt at '{cap['name']}', retain the result, "
                               "and explicitly check it against the success criterion."),
                    "completion_criterion": state["goal"]["success_criterion"],
                    "reason": "Direct practice of this capability after its listed prerequisites.",
                },
                "evidence_refs": [ref for ref in direct_refs[cid] if ref in selected],
            })
        core = {
            "contract": PACK_CONTRACT, "pack_id": pack_id,
            "name": state["goal"]["text"],
            "success_criterion": state["goal"]["success_criterion"],
            "capabilities": pack_caps,
            "evidence": {
                "references": sorted(selected), "count": len(selected),
                "basis": "current observed practice; known/skip claims excluded",
                "sha256": _digest(sorted(selected)),
            },
        }
        core["content_digest"] = _digest(core)
        return core

    def preview_promotion(self, pack_id: str, *, evidence_refs: Iterable[str] | None = None,
                          expected_version: int | None = None) -> dict[str, Any]:
        """Build and diff a candidate without writing either session or registry."""
        state = self.snapshot()
        candidate = self._pack_candidate(state, pack_id, evidence_refs)
        registry = PackRegistry(self.root)
        entry = registry._read().get("packs", {}).get(pack_id)
        current_version = int(entry.get("current_version", 0)) if entry else 0
        if expected_version is not None and expected_version != current_version:
            raise VersionConflict(expected_version, current_version)
        current = entry["versions"][str(current_version)] if entry and current_version else None
        old_core = PackRegistry._core(current) if current else None
        changed = old_core != PackRegistry._core(candidate)
        candidate = deepcopy(candidate)
        candidate["version"] = current_version + 1 if changed else current_version
        candidate["created_at"] = _now()
        return {
            "pack_id": pack_id, "base_version": current_version,
            "candidate_version": candidate["version"], "changed": changed,
            "read_only": True, "diff": _diff(old_core, PackRegistry._core(candidate)),
            "pack": candidate, "evidence_refs": list(candidate["evidence"]["references"]),
        }

    diff_preview = preview_promotion

    def promote(self, pack_id: str, *, evidence_refs: Iterable[str] | None = None,
                expected_version: int | None = None, idempotency_key: str | None = None) -> dict[str, Any]:
        preview = self.preview_promotion(pack_id, evidence_refs=evidence_refs,
                                         expected_version=expected_version)
        registry = PackRegistry(self.root)
        result = registry.import_pack(preview["pack"], expected_version=preview["base_version"],
                                      idempotency_key=idempotency_key)
        result["diff"] = preview["diff"]
        result["preview"] = preview
        return result

    promote_to_pack = promote

    def import_pack(self, pack: Mapping[str, Any], **kwargs: Any) -> dict[str, Any]:
        return PackRegistry(self.root).import_pack(pack, **kwargs)

    def rollback_pack(self, pack_id: str, to_version: int | None = None, **kwargs: Any) -> dict[str, Any]:
        return PackRegistry(self.root).rollback(pack_id, to_version, **kwargs)

    def export_public(self, pack_id: str, *, version: int | None = None,
                      path: str | Path | None = None) -> dict[str, Any]:
        return PackRegistry(self.root).export_public(pack_id, version=version, path=path)

    rollback = rollback_pack


class PackRegistry:
    """Versioned reusable packs with idempotent import and pointer rollback."""

    def __init__(self, root: Any):
        self.root = _root_path(root)
        self.path = self.root / "learner" / "capability31" / "packs.json"

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"contract": REGISTRY_CONTRACT, "schema_version": 1, "packs": {}}
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise CapabilityError(f"Cannot read pack registry: {e}") from e
        if not isinstance(doc, dict) or doc.get("contract") != REGISTRY_CONTRACT:
            raise CapabilityError("Invalid pack registry")
        if not isinstance(doc.get("packs"), dict):
            raise CapabilityError("Invalid pack registry entries")
        return doc

    def _save(self, doc: dict[str, Any]) -> None:
        atomic_write_text(self.path, _json_document(doc))

    @staticmethod
    def _core(pack: Mapping[str, Any]) -> dict[str, Any]:
        return {k: deepcopy(v) for k, v in pack.items()
                if k not in {"version", "created_at", "imported_at", "content_digest"}}

    @staticmethod
    def _validate_pack(pack: Mapping[str, Any]) -> None:
        if not isinstance(pack, Mapping) or pack.get("contract") != PACK_CONTRACT:
            raise CapabilityError("Not a reusable capability pack")
        _identifier(pack.get("pack_id"), "pack_id")
        _text(pack.get("name"), "pack.name")
        _text(pack.get("success_criterion"), "pack.success_criterion")
        private = _private_paths(pack)
        if private:
            raise CapabilityError("Reusable pack contains private learner fields: " + ", ".join(private))
        caps = pack.get("capabilities")
        if not isinstance(caps, list) or not caps:
            raise CapabilityError("Pack needs at least one capability")
        ids = set()
        graph = {}
        for cap in caps:
            if not isinstance(cap, Mapping):
                raise CapabilityError("Pack capability must be an object")
            cid = _identifier(cap.get("id"), "pack.capability.id")
            if cid in ids:
                raise CapabilityError(f"Duplicate pack capability: {cid}")
            ids.add(cid)
            _text(cap.get("name"), "pack.capability.name")
            graph[cid] = {"id": cid, "status": "ready",
                          "prereqs": _strings(cap.get("prereqs", []), "pack.prereqs")}
            if not isinstance(cap.get("task_template"), Mapping):
                raise CapabilityError("Pack capability needs a task_template")
        CapabilityMap._validate_dag(graph)
        evidence = pack.get("evidence")
        if not isinstance(evidence, Mapping):
            raise CapabilityError("Pack needs an evidence reference manifest")
        references = evidence.get("references")
        if references is None:
            references = evidence.get("reference_digests")
        if not isinstance(references, list):
            raise CapabilityError("Pack needs an evidence reference manifest")
        if evidence.get("count") != len(references) or not references:
            raise CapabilityError("Pack evidence count/reference mismatch")
        if any(not isinstance(ref, str) or not ref for ref in references):
            raise CapabilityError("Invalid pack evidence reference")
        declared = [ref for cap in caps for ref in cap.get("evidence_refs", [])]
        if set(declared) - set(references):
            raise CapabilityError("Capability evidence is absent from the pack manifest")

    def get(self, pack_id: str, *, version: int | None = None) -> dict[str, Any]:
        doc = self._read()
        entry = doc["packs"].get(pack_id)
        if not entry:
            raise CapabilityError(f"Unknown reusable pack: {pack_id}")
        number = entry["current_version"] if version is None else version
        try:
            return deepcopy(entry["versions"][str(number)])
        except KeyError as e:
            raise CapabilityError(f"Unknown pack version: {pack_id} v{number}") from e

    def list_versions(self, pack_id: str) -> dict[str, Any]:
        doc = self._read()
        entry = doc["packs"].get(pack_id)
        if not entry:
            raise CapabilityError(f"Unknown reusable pack: {pack_id}")
        return {"pack_id": pack_id, "current_version": entry["current_version"],
                "versions": sorted(int(v) for v in entry["versions"]),
                "rollbacks": deepcopy(entry.get("rollbacks", []))}

    def import_pack(self, pack: Mapping[str, Any], *, expected_version: int | None = None,
                    idempotency_key: str | None = None) -> dict[str, Any]:
        if isinstance(pack, Mapping) and "pack" in pack and isinstance(pack["pack"], Mapping) and "contract" not in pack:
            pack = pack["pack"]
        self._validate_pack(pack)
        pack_id = pack["pack_id"]
        core = self._core(pack)
        digest = _digest(core)
        key = _text(idempotency_key, "idempotency_key") if idempotency_key is not None else None
        with file_lock(self.path):
            doc = self._read()
            entry = doc["packs"].get(pack_id)
            current_version = int(entry.get("current_version", 0)) if entry else 0
            if entry and key is not None and key in entry.get("imports", {}):
                prior = entry["imports"][key]
                if prior["digest"] != digest:
                    raise CapabilityError("Idempotency key was already used for different pack content")
                stored = entry["versions"][str(prior["version"])]
                return {"pack": deepcopy(stored), "pack_id": pack_id,
                        "version": stored["version"], "current_version": current_version,
                        "idempotent": True, "already_imported": True}
            if entry and current_version:
                current = entry["versions"][str(current_version)]
                if _digest(self._core(current)) == digest:
                    return {"pack": deepcopy(current), "pack_id": pack_id,
                            "version": current_version, "current_version": current_version,
                            "idempotent": True, "already_imported": True}
            if expected_version is not None and expected_version != current_version:
                raise VersionConflict(expected_version, current_version)
            if entry:
                for number, old in entry["versions"].items():
                    if _digest(self._core(old)) == digest:
                        raise CapabilityError(f"Content already exists as non-current v{number}; use rollback explicitly")
            version = current_version + 1
            stored = deepcopy(core)
            stored.update(version=version, created_at=_now(), content_digest=digest)
            if entry is None:
                entry = {"pack_id": pack_id, "current_version": 0, "versions": {},
                         "imports": {}, "rollbacks": []}
                doc["packs"][pack_id] = entry
            entry["versions"][str(version)] = stored
            entry["current_version"] = version
            if key is not None:
                entry.setdefault("imports", {})[key] = {"digest": digest, "version": version}
            self._save(doc)
            return {"pack": deepcopy(stored), "pack_id": pack_id, "version": version,
                    "current_version": version, "idempotent": False, "already_imported": False}

    def rollback(self, pack_id: str, to_version: int | None = None, *,
                 expected_version: int | None = None) -> dict[str, Any]:
        with file_lock(self.path):
            doc = self._read()
            entry = doc["packs"].get(pack_id)
            if not entry:
                raise CapabilityError(f"Unknown reusable pack: {pack_id}")
            current = int(entry["current_version"])
            if expected_version is not None and expected_version != current:
                raise VersionConflict(expected_version, current)
            target = current - 1 if to_version is None else to_version
            if isinstance(target, bool) or not isinstance(target, int) or str(target) not in entry["versions"]:
                raise CapabilityError("Rollback target must be an existing pack version")
            if target == current:
                pack = entry["versions"][str(current)]
                return {"pack": deepcopy(pack), "pack_id": pack_id, "from_version": current,
                        "current_version": current, "rolled_back": False, "idempotent": True}
            entry["current_version"] = target
            receipt = {"pack_id": pack_id, "from_version": current,
                       "to_version": target, "at": _now()}
            entry.setdefault("rollbacks", []).append(receipt)
            self._save(doc)
            return {**receipt, "pack": deepcopy(entry["versions"][str(target)]),
                    "current_version": target, "rolled_back": True, "idempotent": False,
                    "note": "Only the active version pointer changed; all immutable versions remain available."}

    def export_public(self, pack_id: str, *, version: int | None = None,
                      path: str | Path | None = None) -> dict[str, Any]:
        exported = public_export(self.get(pack_id, version=version))
        if path is not None:
            atomic_write_text(Path(path), _json_document(exported))
        return exported


def public_export(pack: Mapping[str, Any]) -> dict[str, Any]:
    """Allowlist a public pack; never serialize private learner payloads.

    Raw evidence refs are replaced by one-way digests because callers may use an
    artifact path as an internal ref.  The reusable teaching structure and the
    success criterion remain intact.
    """
    if isinstance(pack, Mapping) and "pack" in pack and isinstance(pack["pack"], Mapping) and "contract" not in pack:
        pack = pack["pack"]
    if not isinstance(pack, Mapping) or pack.get("contract") != PACK_CONTRACT:
        raise CapabilityError("Not a reusable capability pack")
    capabilities = []
    for cap in pack.get("capabilities", []):
        task = cap.get("task_template", {})
        capabilities.append({
            "id": cap["id"], "name": cap["name"],
            "prereqs": list(cap.get("prereqs", [])),
            "materials": list(cap.get("materials", [])),
            "suggested_minutes": cap.get("suggested_minutes"),
            "task_template": {
                "action": task.get("action"),
                "completion_criterion": task.get("completion_criterion"),
                "reason": task.get("reason"),
            },
        })
    evidence = pack.get("evidence", {})
    refs = evidence.get("references", [])
    digests = ["sha256:" + hashlib.sha256(str(ref).encode("utf-8")).hexdigest() for ref in refs]
    return {
        "contract": PACK_CONTRACT, "public": True,
        "pack_id": pack["pack_id"], "name": pack["name"],
        "version": pack.get("version"),
        "success_criterion": pack["success_criterion"],
        "capabilities": capabilities,
        "evidence": {
            "count": evidence.get("count", len(refs)),
            # Digest-only refs are both privacy-safe and accepted by the same
            # importer manifest contract; raw learner evidence never leaves.
            "reference_digests": digests,
            "sha256": evidence.get("sha256") or _digest(sorted(refs)),
            "basis": evidence.get("basis", "observed practice"),
        },
    }


def start_goal(root: Any, **kwargs: Any) -> dict[str, Any]:
    """Functional convenience wrapper; pass ``goal_id`` to select a session file."""
    goal_id = kwargs.pop("goal_id", "current")
    return CapabilityMap(root, goal_id).start(**kwargs)


CapabilitySession = CapabilityMap
