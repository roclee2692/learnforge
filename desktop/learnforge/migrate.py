"""v1.1 → v2.0 数据仓库无损迁移。

- 写入 schema 版本（`learnforge.yaml` 的 `schema_version` + `ledger/.schema.json`）；
- 为存量 `packs/*/experiences.jsonl` 补齐默认来源审计字段，保留全部旧键与旧值；
- 初始化纯标准库增量索引；
- 幂等：重复运行不产生任何额外变化；
- 绝不打开/读取 `holdout/*.jsonl`（只枚举 `packs/`、`bank/`、`ledger/` 下的非盲测文件）。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import yamlcompat as yaml
from .index_store import IndexStore
from .store import LFError, atomic_write_text, now, set_yaml_key

SCHEMA_VERSION = 2

DEFAULT_AUDIT = {
    "source_type": "personal_note",
    "raw_url": "",
    "canonical_url": "",
    "canonical_domain": "",
    "verified_original": False,
    "verbatim_quote": "",
    "content_sha256": "",
    "applicability_conditions": [],
    "counter_evidence": [],
    "retrieved_at": "",
}


def schema_path(root: Path) -> Path:
    return Path(root) / "ledger" / ".schema.json"


def current_version(root: Path) -> int:
    root = Path(root)
    sp = schema_path(root)
    if sp.exists():
        try:
            doc = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and isinstance(doc.get("schema_version"), int):
                return doc["schema_version"]
        except (OSError, json.JSONDecodeError):
            pass
    marker = root / "learnforge.yaml"
    if marker.exists():
        try:
            cfg = yaml.safe_load(marker.read_text(encoding="utf-8")) or {}
            v = cfg.get("schema_version")
            if isinstance(v, int):
                return v
        except Exception:
            pass
    return 1


def _experience_files(root: Path) -> list[Path]:
    packs = Path(root) / "packs"
    if not packs.exists():
        return []
    out = []
    for pd in sorted(packs.iterdir()):
        if not pd.is_dir() or "holdout" in pd.parts:
            continue
        f = pd / "experiences.jsonl"
        if f.is_file():
            out.append(f)
    return out


def _backup_files(root: Path) -> list[Path]:
    """只备份可能被迁移修改的纯文本文件；跳过派生索引、锁、隔离区与 holdout。"""
    root = Path(root)
    out: list[Path] = []
    marker = root / "learnforge.yaml"
    if marker.exists():
        out.append(marker)
    for base in ("packs", "bank", "ledger"):
        d = root / base
        if not d.exists():
            continue
        for f in sorted(d.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(root)
            if "holdout" in rel.parts or "quarantine" in rel.parts or "backups" in rel.parts:
                continue
            if f.name.startswith(".") or f.name.endswith((".lock", ".idem.json")):
                continue
            if f.suffix.lower() in (".jsonl", ".yaml", ".yml", ".json", ".md"):
                out.append(f)
    return out


def _upgrade_experiences(path: Path) -> tuple[int, int, str]:
    """返回 (扫描条数, 修改条数, 新内容)。非法行原样保留（修复交给 repair_jsonl）。"""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    scanned = changed = 0
    out = []
    for line in lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            out.append(line)
            continue
        if not isinstance(rec, dict):
            out.append(line)
            continue
        scanned += 1
        new = dict(rec)
        missing = False
        for k, v in DEFAULT_AUDIT.items():
            if k not in new:
                new[k] = list(v) if isinstance(v, list) else v
                missing = True
        if missing:
            changed += 1
            out.append(json.dumps(new, ensure_ascii=False))
        else:
            out.append(line)
    body = ("\n".join(out) + "\n") if out else ""
    return scanned, changed, body


def migrate(root: Path, *, dry_run: bool = True, backup: bool = False) -> dict:
    root = Path(root).expanduser().resolve()
    if not (root / "learnforge.yaml").is_file():
        raise LFError(f"{root} 不是 LearnForge 数据仓库（缺少 learnforge.yaml）")
    # 防呆：绝不允许把数据仓库根指向 holdout 目录
    if "holdout" in root.parts:
        raise LFError("拒绝迁移：数据仓库根包含 holdout 分量")

    before = current_version(root)
    if before > SCHEMA_VERSION:
        raise LFError(f"拒绝把较新版本 schema {before} 降级为 {SCHEMA_VERSION}；请使用支持该版本的引擎")
    plans = []
    total_scanned = total_changed = 0
    for f in _experience_files(root):
        scanned, changed, body = _upgrade_experiences(f)
        total_scanned += scanned
        total_changed += changed
        if changed:
            plans.append((f, body))

    index_exists = (root / "ledger" / ".v2_index.sqlite3").exists()
    already = before >= SCHEMA_VERSION and total_changed == 0 and index_exists
    result = {
        "root": str(root), "dry_run": bool(dry_run),
        "from_version": before, "to_version": SCHEMA_VERSION,
        "already_current": bool(already),
        "experiences_scanned": total_scanned,
        "experiences_updated": total_changed,
        "changed_files": [str(f.relative_to(root)) for f, _ in plans],
        "backup_dir": None, "schema_written": False, "index": None,
    }
    if dry_run:
        return result

    backup_dir = None
    if backup and not already:
        ts = now().strftime("%Y%m%dT%H%M%S")
        backup_dir = root / "ledger" / "backups" / ts
        for f in _backup_files(root):
            rel = f.relative_to(root)
            dst = backup_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
        result["backup_dir"] = str(backup_dir)

    for f, body in plans:
        atomic_write_text(f, body)

    # 版本写入（保留 learnforge.yaml 注释与顺序）
    if before < SCHEMA_VERSION:
        set_yaml_key(root / "learnforge.yaml", "schema_version", SCHEMA_VERSION)
        result["schema_written"] = True
    elif not already:
        result["schema_written"] = False
    sp = schema_path(root)
    sp.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": SCHEMA_VERSION, "migrated_at": now().isoformat(timespec="seconds"),
           "migrated_by": "learnforge-v2", "from_version": before}
    if not already or not sp.exists():
        atomic_write_text(sp, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")

    # 初始化派生索引（可从纯文本无损重建）
    result["index"] = IndexStore(root).sync()
    return result