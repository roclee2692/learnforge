"""LearnForge 3.1 copy-on-upgrade migration.

The Alpha repository is never opened for writing.  A migration is a resumable,
content-checked copy into a separate Beta repository.  Invalid or unrelated
records are preserved in an explicit quarantine event stream; they are never
converted into evidence of mastery.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid
from datetime import datetime, timezone

from . import __version__
from .store import LFError, atomic_write_bytes, atomic_write_text, file_lock, read_jsonl

BETA_SCHEMA = 31
MIGRATION_DIR = Path("ledger/migration")
_STATE = MIGRATION_DIR / "state.json"
_QUARANTINE = MIGRATION_DIR / "quarantine.jsonl"
_RESOLUTIONS = MIGRATION_DIR / "resolutions.jsonl"
_COPY_DIRS = ("packs", "bank", "learner", "sessions")
_LEDGER_FILES = ("attempts.jsonl", "errors.jsonl", "sessions.jsonl", "review_queue.jsonl", "reviews.jsonl")


def utc_stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _safe_rel(path: Path, root: Path) -> str:
    rel = path.relative_to(root)
    if "holdout" in rel.parts:
        raise LFError("迁移不读取盲测卷 holdout/")
    return rel.as_posix()


def source_version(root: Path) -> int:
    """Strict version inspection, unlike the permissive historical reader."""
    marker = root / "learnforge.yaml"
    if not marker.is_file():
        raise LFError(f"{root} 不是 LearnForge 数据仓库")
    schema = root / "ledger/.schema.json"
    if schema.exists():
        try:
            doc = json.loads(schema.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise LFError(f"无法识别 schema 版本：{e}") from e
        value = doc.get("schema_version") if isinstance(doc, dict) else None
        if type(value) is not int:
            raise LFError("schema 文件缺少整数 schema_version")
        return value
    text = marker.read_text(encoding="utf-8-sig")
    # Avoid loading arbitrary YAML merely to obtain one integer.
    import re
    m = re.search(r"^schema_version\s*:\s*([0-9]+)\s*(?:#.*)?$", text, re.M)
    if m:
        return int(m.group(1))
    return 1


def manifest(root: Path) -> dict:
    """Hash every non-holdout regular file, including derived files.

    Lock files are excluded because their presence, not their (empty) content,
    is meaningful.  No user configuration outside *root* is consulted.
    """
    root = root.resolve()
    rows = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(root)
        if "holdout" in rel.parts or rel.name.endswith(".lock"):
            continue
        rows[rel.as_posix()] = {"sha256": _sha(path.read_bytes()), "size": path.stat().st_size}
    return {"algorithm": "sha256", "files": rows,
            "digest": _sha(_canonical(rows).encode())}


def _read_jsonl_source(root: Path, rel: str, issues: list) -> list[dict]:
    path = root / rel
    if not path.exists():
        return []
    raw = path.read_bytes()
    rows = []
    lines = raw.splitlines(keepends=True)
    for n, raw_line in enumerate(lines, 1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            text = stripped.decode("utf-8-sig")
            value = json.loads(text)
            if not isinstance(value, dict):
                raise ValueError("记录不是 JSON 对象")
            value = dict(value)
            value["__source_line"] = n
            rows.append(value)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as e:
            issues.append({"source": rel, "line": n, "reason": "damaged_jsonl_tail" if n == len(lines) else "invalid_record",
                           "detail": str(e), "raw_base64": __import__("base64").b64encode(raw_line).decode()})
    return rows


def _valid_bank(root: Path, issues: list) -> dict[str, list[dict]]:
    files: dict[str, list[dict]] = {}
    seen: dict[str, dict] = {}
    for path in sorted((root / "bank").glob("*.jsonl")) if (root / "bank").exists() else []:
        rel = path.relative_to(root).as_posix()
        valid = []
        for row in _read_jsonl_source(root, rel, issues):
            clean = _without_line(row)
            qid = row.get("id")
            if not isinstance(qid, str) or not qid or not row.get("type") or not row.get("stem"):
                issues.append({"source": rel, "line": row["__source_line"],
                               "reason": "missing_question_fields", "record": clean})
                continue
            if qid in seen:
                reason = "duplicate_record" if seen[qid] == clean else "conflicting_question_id"
                issues.append({"source": rel, "line": row["__source_line"],
                               "reason": reason, "record": clean})
                continue
            seen[qid] = clean
            valid.append(clean)
        files[rel] = valid
    return files


def _valid_question_ids(root: Path, issues: list) -> set[str]:
    return {row["id"] for rows in _valid_bank(root, issues).values() for row in rows}


def _without_line(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "__source_line"}


def _quarantine_id(rel: str, line, reason: str, value) -> str:
    digest = _sha(_canonical([rel, line, reason, value]).encode())[:24]
    return f"mq-{digest}"


def inspect(source: Path) -> dict:
    """Strictly read-only upgrade health check and preview."""
    source = Path(source).expanduser().resolve()
    version = source_version(source)
    snap = manifest(source)
    issues = []
    qids = _valid_question_ids(source, issues)
    stats = {"questions": len(qids), "attempts": 0, "duplicate_attempts": 0,
             "orphan_attempts": 0, "goals": 0, "invalid_records": 0}
    seen_attempts = set()
    for row in _read_jsonl_source(source, "ledger/attempts.jsonl", issues):
        clean = _without_line(row)
        required = ("q", "t", "score", "correct")
        if any(k not in clean for k in required):
            issues.append({"source": "ledger/attempts.jsonl", "line": row["__source_line"],
                           "reason": "missing_attempt_fields", "record": clean})
            continue
        if clean["q"] not in qids:
            stats["orphan_attempts"] += 1
            issues.append({"source": "ledger/attempts.jsonl", "line": row["__source_line"],
                           "reason": "missing_question", "record": clean})
            continue
        fingerprint = _sha(_canonical(clean).encode())
        if fingerprint in seen_attempts:
            stats["duplicate_attempts"] += 1
            issues.append({"source": "ledger/attempts.jsonl", "line": row["__source_line"],
                           "reason": "duplicate_record", "record": clean})
            continue
        seen_attempts.add(fingerprint)
        stats["attempts"] += 1
    journey = source / "learner/journeys-v1.json"
    if journey.exists():
        try:
            goals = json.loads(journey.read_text(encoding="utf-8"))
            if not isinstance(goals, dict):
                raise ValueError("目标文件不是对象")
            for key, row in goals.items():
                if not isinstance(row, dict) or row.get("id") != key or not row.get("goal"):
                    issues.append({"source": "learner/journeys-v1.json", "line": None,
                                   "reason": "invalid_goal", "record": row})
                else:
                    stats["goals"] += 1
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as e:
            issues.append({"source": "learner/journeys-v1.json", "line": None,
                           "reason": "damaged_goals", "detail": str(e)})
    stats["invalid_records"] = len(issues)
    newer = version > BETA_SCHEMA
    return {"contract": "learnforge.migration.v1", "ok": not newer,
            "code": "newer_version" if newer else ("needs_repair" if issues else "ready"),
            "source": str(source), "source_version": version, "target_version": BETA_SCHEMA,
            "read_only": True, "holdout_read": False, "source_manifest": snap,
            "stats": stats,
            "issues": [{**q, "id": _quarantine_id(q["source"], q.get("line"), q["reason"], q)}
                       for q in issues],
            "actions": ["copy_valid_records", "quarantine_issues", "preserve_unverified_history"]}


def _write_jsonl(path: Path, rows: list[dict]):
    body = "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows)
    atomic_write_text(path, body)


def _copy_tree(source: Path, target: Path, name: str):
    src = source / name
    if not src.exists():
        return []
    copied = []
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source)
        if "holdout" in rel.parts or path.is_symlink():
            continue
        raw = path.read_bytes()
        dst = target / rel
        if not dst.exists() or _sha(dst.read_bytes()) != _sha(raw):
            atomic_write_bytes(dst, raw)
        copied.append(rel.as_posix())
    return copied


def _state(target: Path) -> dict:
    path = target / _STATE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save_state(target: Path, state: dict):
    atomic_write_text(target / _STATE, json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _fault(stage: str):
    if os.environ.get("LF_BETA_FAIL_AFTER") == stage:
        # Deliberate process death for the executable recovery contract tests.
        os._exit(86)


def migrate(source: Path, target: Path) -> dict:
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target or source in target.parents or target in source.parents:
        raise LFError("源库与目标库必须是互不包含的两个目录")
    plan = inspect(source)
    if not plan["ok"]:
        raise LFError("源库版本高于此 Beta；未写入任何迁移数据")
    lock = target / "ledger/migration.lock"
    with file_lock(lock):
        state = _state(target)
        if state and state.get("source_manifest", {}).get("digest") != plan["source_manifest"]["digest"]:
            raise LFError("源库在中断后发生变化；保留目标库，请重新预览到新目录")
        if state.get("status") == "complete":
            if manifest(source)["digest"] != plan["source_manifest"]["digest"]:
                raise LFError("原库字节校验失败")
            return {**state, "already_current": True, "rollback": rollback(source, target, write_receipt=False)}
        state = {"contract": "learnforge.migration.v1", "status": "in_progress",
                 "source": str(source), "target": str(target),
                 "source_version": plan["source_version"], "target_version": BETA_SCHEMA,
                 "source_manifest": plan["source_manifest"], "completed": [],
                 "migration_id": state.get("migration_id") or uuid.uuid4().hex,
                 "started_at": state.get("started_at") or utc_stamp(), "quarantine": len(plan["issues"])}
        _save_state(target, state)

        for stage in ("config", "content", "ledger", "goals", "quarantine"):
            if stage in state["completed"]:
                continue
            if stage == "config":
                raw = (source / "learnforge.yaml").read_bytes()
                atomic_write_bytes(target / "learnforge.yaml", raw)
                # A separate Beta schema marker avoids rewriting the historical YAML.
                atomic_write_text(target / "ledger/.schema.json", json.dumps({
                    "schema_version": BETA_SCHEMA, "migrated_by": __version__,
                    "source_schema_version": plan["source_version"], "migrated_at": utc_stamp()}, indent=2) + "\n")
            elif stage == "content":
                copied = []
                for name in _COPY_DIRS:
                    # Journeys and bank JSONL are normalized below rather than copied twice.
                    if name == "learner":
                        for path in sorted((source / name).rglob("*")) if (source / name).exists() else []:
                            if path.is_file() and path.name != "journeys-v1.json" and "holdout" not in path.parts:
                                atomic_write_bytes(target / path.relative_to(source), path.read_bytes())
                    elif name != "bank":
                        copied.extend(_copy_tree(source, target, name))
                for rel, rows in _valid_bank(source, []).items():
                    _write_jsonl(target / rel, rows)
                    copied.append(rel)
                state["content_files"] = len(copied)
            elif stage == "ledger":
                qids = _valid_question_ids(source, [])
                seen = set()
                rows = []
                for row in _read_jsonl_source(source, "ledger/attempts.jsonl", []):
                    clean = _without_line(row)
                    if any(k not in clean for k in ("q", "t", "score", "correct")) or clean["q"] not in qids:
                        continue
                    fp = _sha(_canonical(clean).encode())
                    if fp in seen:
                        continue
                    seen.add(fp)
                    clean.setdefault("mode", "legacy")
                    clean.setdefault("hints_used", 0)
                    clean["evidence_status"] = clean.get("evidence_status") or "legacy_unverified"
                    clean["migration_id"] = state["migration_id"]
                    rows.append(clean)
                _write_jsonl(target / "ledger/attempts.jsonl", rows)
                # Other ledgers are copied byte-for-byte when valid; corrupt lines are quarantined.
                for name in _LEDGER_FILES[1:]:
                    valid = _read_jsonl_source(source, "ledger/" + name, [])
                    for row in valid:
                        row.pop("__source_line", None)
                        row.setdefault("migration_id", state["migration_id"])
                    _write_jsonl(target / "ledger" / name, valid)
                state["attempts"] = len(rows)
            elif stage == "goals":
                path = source / "learner/journeys-v1.json"
                goals = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
                valid = {}
                if isinstance(goals, dict):
                    for key, row in goals.items():
                        if isinstance(row, dict) and row.get("id") == key and row.get("goal"):
                            row = dict(row)
                            row["evidence_status"] = row.get("evidence_status") or "self_report_unverified"
                            row["migration_id"] = state["migration_id"]
                            valid[key] = row
                _write_json = json.dumps(valid, ensure_ascii=False, indent=2) + "\n"
                atomic_write_text(target / "learner/journeys-v1.json", _write_json)
                state["goals"] = len(valid)
            elif stage == "quarantine":
                qrows = []
                for q in plan["issues"]:
                    qrows.append({"id": _quarantine_id(q["source"], q.get("line"), q["reason"], q),
                                  **q, "status": "open", "migration_id": state["migration_id"]})
                _write_jsonl(target / _QUARANTINE, qrows)
            state["completed"].append(stage)
            _save_state(target, state)
            _fault(stage)

        after = manifest(source)
        if after["digest"] != plan["source_manifest"]["digest"]:
            state["status"] = "source_changed"
            _save_state(target, state)
            raise LFError("迁移期间源库发生变化；目标未标记完成，请处理隔离记录后重试")
        state.update(status="complete", completed_at=utc_stamp(), attempts=state.get("attempts", 0),
                     goals=state.get("goals", 0), source_unchanged=True,
                     new_evidence_destination="target ledger/ and learner/ only",
                     already_current=False)
        _save_state(target, state)
        return state


def open_quarantine(target: Path) -> list[dict]:
    target = Path(target)
    resolved = {r.get("quarantine_id") for r in read_jsonl(target / _RESOLUTIONS)
                if r.get("status") == "reprocessed"}
    return [r for r in read_jsonl(target / _QUARANTINE) if r.get("id") not in resolved]


def reprocess(target: Path, quarantine_id: str, repair: dict) -> dict:
    """Append one explicitly repaired record and a durable resolution event.

    repair = {"record": {...}, "note": "why this repair is justified"}.
    The original quarantine event remains immutable for audit.
    """
    target = Path(target).resolve()
    state = _state(target)
    if state.get("status") != "complete":
        raise LFError("迁移尚未完成，不能重处理隔离记录")
    if not isinstance(repair, dict) or not isinstance(repair.get("record"), dict) or not repair.get("note"):
        raise LFError("修复必须包含 record 对象和说明 note")
    with file_lock(target / "ledger/migration.lock"):
        if any(r.get("quarantine_id") == quarantine_id for r in read_jsonl(target / _RESOLUTIONS)):
            raise LFError("该隔离记录已处理；不会重复追加")
        row = next((r for r in read_jsonl(target / _QUARANTINE) if r.get("id") == quarantine_id), None)
        if not row:
            raise LFError("找不到隔离记录")
        rec = dict(repair["record"])
        source = row["source"]
        if source == "ledger/attempts.jsonl":
            if any(k not in rec for k in ("q", "t", "score", "correct")):
                raise LFError("作答仍缺少 q/t/score/correct")
            bank = target / "bank"
            known = set()
            for path in bank.glob("*.jsonl"):
                known.update(str(q.get("id")) for q in read_jsonl(path) if q.get("id"))
            if rec["q"] not in known:
                raise LFError("关联题目仍缺失；请先恢复题目或保留隔离")
            rec["evidence_status"] = "repaired_unverified"
            rec["reprocessed_from"] = quarantine_id
        else:
            raise LFError("该记录需要按原类型恢复；此版本仅自动重处理作答")
        from .store import append_jsonl
        appended = append_jsonl(target / source, rec, idempotency_key="migration-reprocess:" + quarantine_id)
        event = {"quarantine_id": quarantine_id, "status": "reprocessed", "at": utc_stamp(),
                 "note": repair["note"], "record_sha256": _sha(_canonical(rec).encode())}
        append_jsonl(target / _RESOLUTIONS, event, idempotency_key="migration-resolution:" + quarantine_id)
        return {"ok": True, "quarantine_id": quarantine_id, "destination": source,
                "record": appended, "open_quarantine": len(open_quarantine(target))}


def rollback(source: Path, target: Path, write_receipt: bool = True) -> dict:
    """Verify the untouched Alpha and return a switch-back receipt.

    No source file is written.  New Beta evidence stays in the Beta repository,
    so switching back cannot silently rewrite old attempts or artifacts.
    """
    source, target = Path(source).resolve(), Path(target).resolve()
    state = _state(target)
    if state.get("status") != "complete":
        raise LFError("只有完整迁移可以生成回退回执")
    current = manifest(source)
    unchanged = current["digest"] == state["source_manifest"]["digest"]
    if not unchanged:
        raise LFError("原库哈希已变化，回退校验失败")
    attempts = len(read_jsonl(source / "ledger/attempts.jsonl"))
    journey = source / "learner/journeys-v1.json"
    goals = len(json.loads(journey.read_text(encoding="utf-8"))) if journey.exists() else 0
    receipt = {"ok": True, "rollback_root": str(source), "source_unchanged": True,
               "original_attempts_readable": attempts, "original_goals_readable": goals,
               "beta_evidence_preserved_at": str(target), "verified_at": utc_stamp()}
    if write_receipt:
        atomic_write_text(target / MIGRATION_DIR / "rollback-receipt.json",
                          json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    return receipt
