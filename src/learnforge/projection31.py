"""Small, rebuildable latest-committed projection for linearizable fast reads."""
from __future__ import annotations

import json
from pathlib import Path

from . import events, submissions31
from .index_store import IndexStore
from .store import _stat_sig, atomic_write_text

NAME = ".committed-projection-v1.json"
LEDGERS = ("attempts.jsonl", "errors.jsonl", "sessions.jsonl", "reviews.jsonl", "review_queue.jsonl")


def path(data) -> Path:
    return data.p("ledger", NAME)


def signatures(data) -> dict:
    return {name: _stat_sig(data.p("ledger", name)) for name in LEDGERS}


def content_signatures(data) -> dict:
    # Read each directory once. Preserve the exact sorted path/size/mtime
    # format, including external file edits on hosts without filesystem watches.
    import os
    result = {name: [] for name in ("bank", "maps", "pack_configs", "chunks")}
    names = {"map.yaml": "maps", "pack.yaml": "pack_configs", "chunks.jsonl": "chunks"}

    def collect(parent, bank=False):
        try:
            with os.scandir(parent) as entries:
                for item in entries:
                    key = ("bank" if item.name.endswith(".jsonl") else None) if bank else names.get(item.name)
                    if not key:
                        continue
                    try:
                        stat = item.stat()
                        sig = (stat.st_size, stat.st_mtime_ns)
                    except OSError:
                        sig = None
                    result[key].append((item.path, sig))
        except FileNotFoundError:
            pass

    collect(data.root / "bank", True)
    try:
        with os.scandir(data.root / "packs") as entries:
            for entry in entries:
                if entry.is_dir():
                    collect(entry.path)
    except FileNotFoundError:
        pass
    return {key: tuple(sorted(values)) for key, values in result.items()}


def load(data) -> dict | None:
    try:
        doc = json.loads(path(data).read_text(encoding="utf-8"))
        return doc if doc.get("contract") == "learnforge.committed-projection.v1" else None
    except (OSError, ValueError):
        return None


def matches(data, doc: dict) -> bool:
    # JSON turns tuples into arrays; compare in the persisted canonical form.
    current = current_versions(data)
    return matches_version(doc, current)


def current_versions(data) -> dict:
    from . import fswatch31
    root = str(data.root)
    generation = fswatch31.generation(data.root)
    snapshot_sig = _stat_sig(path(data))
    if generation is not None:
        hit = _VERSION_CACHE.get(root)
        if hit and hit[0] == generation and hit[1] == snapshot_sig:
            return hit[2]
    current = None
    if generation is not None and snapshot_sig and fswatch31.snapshot_trusted(data.root):
        committed = load(data)
        if committed and committed.get("signatures") and committed.get("content_signatures"):
            current = {"ledger": committed["signatures"], "content": committed["content_signatures"]}
    if current is None:
        current = json.loads(json.dumps({"ledger": signatures(data), "content": content_signatures(data)}))
    if generation is not None:
        _VERSION_CACHE[root] = (generation, snapshot_sig, current)
    return current


_VERSION_CACHE: dict = {}


def matches_version(doc: dict, current: dict) -> bool:
    # Event IDs also change for unrelated UI actions. Facts, not the event
    # counter, decide whether this overview projection is current.
    return bool(doc and doc.get("signatures") == current["ledger"]
                and doc.get("content_signatures") == current["content"])


def mismatch(data, doc: dict) -> dict:
    current = json.loads(json.dumps({"ledger": signatures(data), "content": content_signatures(data)}))
    previous = (doc or {}).get("signatures") or {}
    diff = {name: {"snapshot": previous.get(name), "current": value}
            for name, value in current["ledger"].items() if previous.get(name) != value}
    return {"snapshot_event": (doc or {}).get("event_id"), "current_event": events.latest_id(data.root),
            "ledger_equal": (doc or {}).get("signatures") == current["ledger"],
            "content_equal": (doc or {}).get("content_signatures") == current["content"],
            "ledger_diff": diff,
            "journal": (data.root / "ledger/.committed-session.json").exists()}


def _empty() -> dict:
    return {"attempts": 0, "attempts_by_pack": {}, "open_errors": {},
            "pending_reviews": 0, "unknown": 0, "last_attempt": None}


def _full(data) -> dict:
    idx = IndexStore(data.root)
    summary = idx.attempt_summary()
    reviews_path = data.root / "ledger/reviews.jsonl"
    has_reviews = reviews_path.exists() and reviews_path.stat().st_size > 0
    if has_reviews:
        current = data.current_attempts()
        errors = data.current_errors()
        attempts = len(current)
        by_pack = {}
        for row in current:
            pack = str(row.get("q", "")).split("-", 1)[0]
            by_pack[pack] = by_pack.get(pack, 0) + 1
        unknown = sum(1 for row in submissions31.effective_attempts(data, include_unknown=True)
                      if row.get("status") == "unknown")
        last = max((str(row.get("t")) for row in current), default=None)
    else:
        errors = data.open_errors()
        attempts = summary["total"]
        by_pack = summary["by_pack"]
        unknown = 0
        last = summary["last"]
    return {"attempts": attempts, "attempts_by_pack": dict(by_pack),
            "open_errors": dict(errors), "pending_reviews": len(submissions31.pending(data)),
            "unknown": unknown, "last_attempt": last}


def refresh(data, writes=None) -> dict:
    """Refresh after projecting a journal, incrementally for ordinary attempts."""
    previous = load(data)
    previous_valid = previous is not None and matches(data, previous)
    reviews_path = data.root / "ledger/reviews.jsonl"
    has_reviews = reviews_path.exists() and reviews_path.stat().st_size > 0
    doc = _full(data) if not previous_valid or writes is None or has_reviews else previous
    if previous_valid and writes is not None and not has_reviews:
        doc = {**_empty(), **doc,
               "attempts_by_pack": dict(doc.get("attempts_by_pack") or {}),
               "open_errors": dict(doc.get("open_errors") or {})}
        for stream, row in writes:
            if stream == "attempts":
                doc["attempts"] += 1
                pack = str(row.get("q", "")).split("-", 1)[0]
                doc["attempts_by_pack"][pack] = doc["attempts_by_pack"].get(pack, 0) + 1
                if not doc.get("last_attempt") or str(row.get("t", "")) > str(doc["last_attempt"]):
                    doc["last_attempt"] = row.get("t")
            elif stream == "errors":
                qid = row.get("q")
                if row.get("event") == "fix" or row.get("fixed") is True:
                    doc["open_errors"].pop(qid, None)
                else:
                    doc["open_errors"][qid] = row
            elif stream == "review_queue":
                if row.get("event") == "pending":
                    doc["pending_reviews"] += 1
                elif row.get("event") in ("graded", "cancelled", "revoked"):
                    doc["pending_reviews"] = max(0, doc["pending_reviews"] - 1)
    doc.update(contract="learnforge.committed-projection.v1", event_id=events.latest_id(data.root),
               signatures=signatures(data), content_signatures=content_signatures(data))
    atomic_write_text(path(data), json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n")
    return doc
