"""`lf doctor`：数据仓库运行体检（CLI / MCP / REST 共用）。

只读检查：schema 版本、包结构、JSONL 与增量索引一致性、本地来源摘录 SHA-256、
语块卡校验、沙箱自检、holdout 零触碰守卫。任何路径都不会打开 holdout/*.jsonl。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from . import __version__, chunks, migrate, provenance, sandbox
from .index_store import IndexStore
from .store import Data, LFError, now, read_jsonl


def _check_index(data: Data, rels: list[str]) -> tuple[bool, dict]:
    idx = IndexStore(data.root)
    idx.sync()
    detail = {}
    for rel in rels:
        path = data.root / rel
        if not path.exists():
            continue
        try:
            ok = idx.records(rel) == read_jsonl(path)
        except Exception:
            ok = False
        detail[rel] = ok
    return all(detail.values()) if detail else True, detail


def _pack_rels(data: Data, pack: str) -> list[str]:
    rels = []
    bank = data.root / "bank"
    if bank.exists():
        rels += [f"bank/{p.name}" for p in sorted(bank.glob(f"{pack}.*.jsonl"))]
    for name in ("chunks.jsonl", "experiences.jsonl"):
        p = data.root / "packs" / pack / name
        if p.exists():
            rels.append(f"packs/{pack}/{name}")
    return rels


def _source_checks(data: Data, pack: str) -> tuple[bool, dict, int]:
    rows = []
    exp_path = data.p("packs", pack, "experiences.jsonl")
    if exp_path.exists():
        rows = read_jsonl(exp_path)
    checked = errors = 0
    for e in rows:
        if not isinstance(e, dict):
            continue
        enforced = provenance.enforce_evidence_policy(e, data_root=data.root, pack=pack)
        raw = str(e.get("raw_url") or e.get("uri") or "")
        if e.get("verified_original") is True and raw.startswith(("sources/", "packs/")):
            checked += 1
            path, err = provenance._local_source_path(raw, data_root=data.root, pack=pack)
            if err or path is None or not enforced.get("verified_original"):
                errors += 1
                continue
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                errors += 1
                continue
            if enforced.get("content_sha256") != digest:
                errors += 1
    return errors == 0, {"checked": checked, "errors": errors}, checked


def _sandbox_selfcheck() -> dict:
    py = sandbox.run_python_check("def f(x):\n    return x + 1\n",
                                  [{"fn": "f", "args": [1], "expected": 2}], timeout_s=1.0)
    pyb = sandbox.run_python_check("import os\n", [], timeout_s=1.0)
    sh = sandbox.run_shell_check("cat a.txt", {"a.txt": "ok\n"}, "ok", timeout_s=1.0)
    shb = sandbox.run_shell_check("cat /etc/passwd", {}, "", timeout_s=1.0)
    checks = {
        "python_positive": bool(py["correct"]),
        "python_blocked": bool(pyb["blocked_reason"]),
        "shell_positive": bool(sh["correct"]),
        "shell_blocked": bool(shb["blocked_reason"]),
    }
    return {"ok": all(checks.values()), "checks": checks}


def _holdout_guard(data: Data) -> dict:
    blocked = False
    try:
        data.p("holdout", "probe.jsonl")
    except LFError:
        blocked = True
    return {"ok": blocked, "zero_touch": blocked}


def doctor(data: Data, pack: str | None = None) -> dict:
    packs = [pack] if pack else list(data.packs())
    if pack:
        data.pack(pack)
    version = migrate.current_version(data.root)
    global_checks = {
        "schema_version": {"ok": version == migrate.SCHEMA_VERSION, "value": version,
                           "expected": migrate.SCHEMA_VERSION},
        "holdout_guard": _holdout_guard(data),
        "sandbox": _sandbox_selfcheck(),
        "ledger_index": {"ok": True, "files": {}},
    }
    ledger_rels = [r for r in ("ledger/attempts.jsonl", "ledger/errors.jsonl")
                   if (data.root / r).exists()]
    if ledger_rels:
        ok, detail = _check_index(data, ledger_rels)
        global_checks["ledger_index"] = {"ok": ok, "files": detail}
    out_packs = []
    for p in packs:
        pd = data.p("packs", p)
        structure = all((pd / f).is_file() for f in ("pack.yaml", "map.yaml", "blueprint.yaml"))
        idx_ok, idx_detail = _check_index(data, _pack_rels(data, p))
        src_ok, src_detail, src_checked = _source_checks(data, p)
        try:
            cards = chunks.list_chunks(data, p)
            chunk_err = None
            chunk_ok = True
        except LFError as e:
            cards, chunk_err, chunk_ok = [], str(e), False
        checks = {
            "structure": {"ok": structure},
            "index_consistency": {"ok": idx_ok, "files": idx_detail},
            "local_sources": {"ok": src_ok, **src_detail},
            "chunks": {"ok": chunk_ok, "count": len(cards), "error": chunk_err},
        }
        out_packs.append({"pack": p, "ok": all(v["ok"] for v in checks.values()),
                          "checks": checks, "counts": {
                              "chunks": len(cards), "local_sources_checked": src_checked,
                              "questions": len([q for q in data.bank().values()
                                                if data.pack_of(q) == p])}})
    all_ok = all(v["ok"] for v in global_checks.values() if isinstance(v, dict)) and \
        all(p["ok"] for p in out_packs)
    return {"ok": all_ok, "version": __version__, "schema_version": version,
            "generated_at": now().isoformat(timespec="seconds"),
            "packs": out_packs, "global": global_checks}


def doctor_tool(data: Data, pack: str | None = None) -> dict:
    r = doctor(data, pack)
    bad = [p["pack"] for p in r["packs"] if not p["ok"]]
    text = (f"lf doctor：{'全部通过' if r['ok'] else '存在问题'}"
            + (f"（异常包：{', '.join(bad)}）" if bad else "")
            + f"；schema v{r['schema_version']}，检查 {len(r['packs'])} 个学科包。")
    return {"text": text, "data": r}
