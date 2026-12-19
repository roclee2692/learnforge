"""Durable submission receipts and effective review projections (3.1).

Raw JSONL files are the history.  These folds never rewrite it: revised and
revoked reviews change current conclusions without inventing extra practice.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .store import read_jsonl


def _session_rows(data) -> list[dict]:
    return read_jsonl(data.p("ledger", "sessions.jsonl"))


def receipt(data, session_id: str = "", idempotency_key: str = "") -> dict:
    for row in reversed(_session_rows(data)):
        if ((session_id and row.get("session_id") == session_id) or
                (idempotency_key and row.get("idempotency_key") == idempotency_key)):
            result = dict(row.get("result") or {})
            return {"found": True, "session_id": row.get("session_id"),
                    "idempotency_key": row.get("idempotency_key"),
                    "request_digest": row.get("request_digest"),
                    "committed": True, "receipt": result,
                    "recorded_at": row.get("t")}
    pending_journal = (data.root / "ledger/.committed-session.json").exists()
    return {"found": False, "committed": False, "recoverable": pending_journal,
            "repair": "调用 lf_recover_submissions 后按原幂等键重试查询" if pending_journal else "核对 session_id 或原提交幂等键"}


def review_history(data, review_id: str = "") -> list[dict]:
    rows = []
    # Embedded verdicts are the original facts; later lifecycle events follow.
    for attempt in read_jsonl(data.p("ledger", "attempts.jsonl")):
        review = attempt.get("review")
        if isinstance(review, dict) and review.get("review_id"):
            if not review_id or review["review_id"] == review_id:
                rows.append(review)
    for row in read_jsonl(data.p("ledger", "reviews.jsonl")):
        if review_id and row.get("review_id") != review_id:
            continue
        # Only the external copy of the initial graded event is redundant.
        # Repeated revise/dispute events are distinct history and must not be folded away.
        if row.get("event") == "graded" and any(
                r.get("review_id") == row.get("review_id") and r.get("event") == "graded" for r in rows):
            continue
        rows.append(row)
    return rows


def current_reviews(data) -> dict[str, dict]:
    current = {}
    for row in review_history(data):
        rid = row.get("review_id")
        if rid:
            current[rid] = {**current.get(rid, {}), **row}
    return current


def effective_attempts(data, include_unknown: bool = False) -> list[dict]:
    reviews = current_reviews(data)
    out = []
    for raw in read_jsonl(data.p("ledger", "attempts.jsonl")):
        row = dict(raw)
        review = row.get("review") if isinstance(row.get("review"), dict) else None
        rid = review.get("review_id") if review else None
        if rid:
            verdict = reviews.get(rid, review)
            if verdict.get("status") == "revoked" or verdict.get("event") == "revoked":
                if include_unknown:
                    out.append({**row, "status": "unknown", "score": None, "correct": None,
                                "valid": False, "review": verdict})
                continue
            score = verdict.get("score")
            if isinstance(score, (int, float)) and not isinstance(score, bool):
                row.update(score=float(score), correct=float(score) >= .999,
                           feedback=verdict.get("feedback", row.get("feedback", "")),
                           review=verdict, valid=True, status="graded")
            else:
                if include_unknown:
                    out.append({**row, "status": "unknown", "score": None, "correct": None, "valid": False})
                continue
        else:
            row.setdefault("valid", True)
            row.setdefault("status", "graded")
        out.append(row)
    return out


def effective_errors(data) -> dict[str, dict]:
    state = data.open_errors()
    # Overlay only review-backed changes; objective and manual legacy events
    # retain their established semantics.
    for row in effective_attempts(data, include_unknown=True):
        review = row.get("review") if isinstance(row.get("review"), dict) else None
        if not review:
            continue
        qid = row.get("q")
        if row.get("status") == "unknown":
            state.pop(qid, None)
        elif row.get("correct") is True:
            state.pop(qid, None)
        elif row.get("correct") is False:
            prior = state.get(qid, {})
            state[qid] = {**prior, "q": qid, "event": "open",
                          "cause": prior.get("cause") or "pending",
                          "review_id": review.get("review_id"),
                          "session_id": row.get("session_id")}
    return state


def pending(data) -> list[dict]:
    state = {}
    for row in read_jsonl(data.p("ledger", "review_queue.jsonl")):
        pid = row.get("pending_id")
        if not pid:
            continue
        if row.get("event") == "pending":
            state[pid] = row
        elif row.get("event") in ("graded", "cancelled"):
            state.pop(pid, None)
        elif row.get("event") == "revoked":
            # Queue revocation cancels pending work; review revocation instead
            # uses a fresh pending event to request a new verdict.
            state.pop(pid, None)
    return list(state.values())


def snapshot(data, session_id: str = "", idempotency_key: str = "") -> dict:
    current = effective_attempts(data)
    unknown = effective_attempts(data, include_unknown=True)
    unknown = [r for r in unknown if r.get("status") == "unknown"]
    raw_count = len(read_jsonl(data.p("ledger", "attempts.jsonl")))
    return {"contract": "learnforge.submission-snapshot.v1",
            "receipt": receipt(data, session_id, idempotency_key) if session_id or idempotency_key else None,
            "current_attempts": current, "unknown_attempts": unknown,
            "open_errors": list(effective_errors(data).values()), "review_queue": pending(data),
            "raw_attempt_events": raw_count, "current_graded_count": len(current),
            "progress": {"graded_attempts": len(current), "pending_reviews": len(pending(data)),
                         "open_errors": len(effective_errors(data)), "unknown": len(unknown)}}


def request_digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()
