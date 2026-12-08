#!/usr/bin/env python3
"""Stage 8 纯标准库 AST/语义变异审计器。

用法：
  python3 scripts/stage8_mutation_audit.py --label baseline --out reports/mutation_baseline.json
  python3 scripts/stage8_mutation_audit.py --label final --baseline reports/mutation_baseline.json \
      --out reports/mutation_audit.json

每个变异体在 src+tests 的临时副本中运行对应专项测试；返回非 0（含超时）即视为杀死。
不联网、不新增依赖；报告含基线/终态杀死率、每个变异体与等价变异体证明占位。
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

TARGETS = {
    "provenance": ["tests.test_stage1_provenance"],
    "diagnostics": ["tests.test_stage2_diagnostics_ab"],
    "sandbox": ["tests.test_stage4_sandbox"],
    "store": ["tests.test_stage0_storage"],
    "chunks": ["tests.test_stage3_language_chunks"],
}


_BS2 = chr(92) * 2


def M(mid, module, find, replace, category):
    return {"id": mid, "module": module, "file": f"src/learnforge/{module}.py",
            "find": find, "replace": replace, "category": category}


MUTANTS = [
    # ---------------- provenance.py (12) ----------------
    M("P01", "provenance", 'if kl.startswith("utm_") or kl in TRACKING_KEYS:',
      'if kl.startswith("utm_") and kl in TRACKING_KEYS:', "boolean-op"),
    M("P02", "provenance", 'if host.startswith("www."):',
      'if not host.startswith("www."):', "boolean-not"),
    M("P03", "provenance", 'if _effective_len(out["verbatim_quote"]) < 12:',
      'if _effective_len(out["verbatim_quote"]) < 1000:', "boundary"),
    M("P04", "provenance", 'rank = min(rank, cap)', 'rank = max(rank, cap)', "cap"),
    M("P05", "provenance", '        rank = 0\n', '        rank = 1\n', "cap"),
    M("P06", "provenance", 'elif st == "search_summary":\n        cap = min(cap, 1)',
      'elif st == "search_summary":\n        cap = min(cap, 3)', "cap"),
    M("P07", "provenance", 'cap = min(cap, 2)', 'cap = 3', "cap"),
    M("P08", "provenance", 'if "commercial_domain" in creasons:',
      'if False:', "boolean"),
    M("P09", "provenance", 'if _norm_ws(out["verbatim_quote"]) not in _norm_ws(text):',
      'if False:', "boolean"),
    M("P10", "provenance", 'out["content_sha256"] = hashlib.sha256(raw_bytes).hexdigest()',
      'out["content_sha256"] = hashlib.md5(raw_bytes).hexdigest()', "hash"),
    M("P11", "provenance", 'if st not in SOURCE_TYPES:', 'if False:', "validation"),
    M("P12", "provenance", 'elif not out["verified_original"]:\n        cap = min(cap, 1)',
      'elif not out["verified_original"]:\n        cap = min(cap, 3)', "cap"),
    # ---------------- diagnostics.py (12) ----------------
    M("D01", "diagnostics", 'if raw_delta > 0.05 and adj_delta < raw_delta - 0.05',
      'if raw_delta < 0.05 and adj_delta < raw_delta - 0.05', "compare"),
    M("D02", "diagnostics", 'adj_delta < raw_delta - 0.05', 'adj_delta > raw_delta - 0.05', "compare"),
    M("D03", "diagnostics", 'elif raw_delta < -0.05 and adj_delta > raw_delta + 0.05',
      'elif raw_delta > -0.05 and adj_delta > raw_delta + 0.05', "compare"),
    M("D04", "diagnostics", 'd_r > d_p + 0.03', 'd_r < d_p + 0.03', "compare"),
    M("D05", "diagnostics", 'if hs < -SLOPE_TOL and es > SLOPE_TOL:',
      'if hs < -SLOPE_TOL and es < -SLOPE_TOL:', "compare"),
    M("D06", "diagnostics", 'if diff > CALIBRATION_THRESHOLD:',
      'if diff < -CALIBRATION_THRESHOLD:', "compare"),
    M("D07", "diagnostics", 'elif diff < -CALIBRATION_THRESHOLD:',
      'elif diff < CALIBRATION_THRESHOLD:', "compare"),
    M("D08", "diagnostics", 'eff = min(1.0, 30.0 / median_s) if median_s else 0.5',
      'eff = max(1.0, 30.0 / median_s) if median_s else 0.5', "math"),
    M("D09", "diagnostics", 'utility = (0.45 * acc + 0.20 * r7 + 0.10 * r14 + 0.25 * eff)',
      'utility = (0.40 * acc + 0.20 * r7 + 0.10 * r14 + 0.25 * eff)', "math"),
    M("D10", "diagnostics", 'elif abs(hs) <= SLOPE_TOL and abs(es) <= SLOPE_TOL:',
      'elif abs(hs) <= SLOPE_TOL and abs(es) <= SLOPE_TOL and False:', "boolean"),
    M("D11", "diagnostics", 'sig = adj < AB_ALPHA and r.get("_gated") and r["ab"]["ci95"][0] > 0',
      'sig = adj > AB_ALPHA and r.get("_gated") and r["ab"]["ci95"][0] > 0', "significance"),
    M("D12", "diagnostics", 'elif winner and u >= 0.6:', 'elif winner and u <= 0.6:', "lifecycle"),
    # ---------------- sandbox.py (12) ----------------
    M("S01", "sandbox", 'root = a.name.split(".")[0]\n            if root not in ALLOWED_MODULES:',
      'root = a.name.split(".")[0]\n            if root in ALLOWED_MODULES:', "whitelist"),
    M("S02", "sandbox", 'if level or root not in _ALLOWED:', 'if level or root in _ALLOWED:', "whitelist"),
    M("S03", "sandbox", '"eval", "exec", "compile", "open", "__import__",',
      '"eval", "exec", "compile", "__import__",', "blacklist"),
    M("S04", "sandbox", 'if attr.startswith("__") or attr.endswith("__"):', 'if False:', "ast"),
    M("S05", "sandbox", 'if node.id in BLOCKED_NAMES:', 'if node.id not in BLOCKED_NAMES:', "ast"),
    M("S06", "sandbox", '_ALLOWED_COMMANDS = {\n    "grep", "sort",',
      '_ALLOWED_COMMANDS = {\n    "sort",', "shell-whitelist"),
    M("S07", "sandbox", '_DANGER_CHARS = set(";<>`$()&{}\\n\\r\\x00")',
      '_DANGER_CHARS = set("<>`$()&{}\\n\\r\\x00")', "shell-danger"),
    M("S08", "sandbox", 'if _bad_path_token(t):', 'if False:', "shell-path"),
    M("S09", "sandbox", 'if "|" in tok:', 'if False:', "shell-pipe"),
    M("S10", "sandbox", 'if time.monotonic() > deadline:\n                    blocked = "timeout"\n                    try:',
      'if time.monotonic() < deadline:\n                    blocked = "timeout"\n                    try:', "timeout"),
    M("S11", "sandbox", 'if total > 1024 * 1024:', 'if total < 1024 * 1024:', "fixture-limit"),
    M("S12", "sandbox", f'if ".." in tok.replace("{_BS2}", "/").split("/"):',
      f'if "..." in tok.replace("{_BS2}", "/").split("/"):', "shell-path"),
    # ---------------- store.py (12) ----------------
    M("T01", "store", 'elif expected_etag is not None and expected_etag != current:',
      'elif expected_etag is not None and expected_etag == current:', "etag"),
    M("T02", "store", 'if b"\\x00" in line:', 'if b"\\x00" not in line:', "repair"),
    M("T03", "store", 'if not isinstance(obj, dict):\n            bad.append((idx, "non_dict", line))',
      'if isinstance(obj, dict):\n            bad.append((idx, "non_dict", line))', "repair"),
    M("T04", "store", 'if raw.endswith(b"\\n"):', 'if not raw.endswith(b"\\n"):', "repair-tail"),
    M("T05", "store", 'if key in idem["keys"]:', 'if key not in idem["keys"]:', "idempotency"),
    M("T06", "store", 'if "holdout" in rel.parts:', 'if "holdout" not in rel.parts:', "guard"),
    M("T07", "store", 'if not path.exists():\n        return default',
      'if path.exists():\n        return default', "cache-read"),
    M("T08", "store", 'for n, line in enumerate(text.splitlines(), 1):\n        if line.strip():',
      'for n, line in enumerate(text.splitlines(), 1):\n        if not line.strip():', "jsonl-read"),
    M("T09", "store", 'with path.open("ab") as f:', 'with path.open("wb") as f:', "append"),
    M("T10", "store", 'if idx == 1 and line.startswith(b"\\xef\\xbb\\xbf"):', 'if False:', "repair-bom"),
    M("T11", "store", 'if not isinstance(rec, dict):\n        raise LFError("JSONL 记录必须是对象")',
      'if isinstance(rec, dict):\n        raise LFError("JSONL 记录必须是对象")', "append-validation"),
    M("T12", "store", 'if not path.exists():\n        return []',
      'if path.exists():\n        return []', "jsonl-read"),
    # ---------------- chunks.py (12) ----------------
    M("C01", "chunks", 'if _norm(out["chunk"]) not in _norm(out["sentence"]):',
      'if _norm(out["chunk"]) in _norm(out["sentence"]):', "validation"),
    M("C02", "chunks", 'if not (0 <= float(start) < float(end)):',
      'if not (0 <= float(start) > float(end)):', "audio-boundary"),
    M("C03", "chunks", 'if art not in DE_ARTICLES:', 'if art in DE_ARTICLES:', "validation"),
    M("C04", "chunks", '"interval_days": 0}\n    interval = max(1, int(round(s)))',
      '"interval_days": 0}\n    interval = min(1, int(round(s)))', "fsrs"),
    M("C05", "chunks", 'if due <= at.date() or st["reps"] == 0:',
      'if due <= at.date() or st["reps"] != 0:', "fsrs-due"),
    M("C06", "chunks", 'or not isinstance(rating, int) or rating not in RATINGS:',
      'or not isinstance(rating, int) or False:', "rating"),
    M("C07", "chunks", 'if chunk_id not in cards:', 'if chunk_id in cards:', "lookup"),
    M("C08", "chunks", 'expected = [chunk]', 'expected = []', "cloze"),
    M("C09", "chunks", 'return sentence[:m.start()] + "____" + sentence[m.end():]',
      'return sentence', "cloze"),
    M("C10", "chunks", 'if lang.startswith("en"):\n        paras',
      'if lang.startswith("de"):\n        paras', "cloze-lang"),
    M("C11", "chunks", 'if out["lang"].startswith("de"):', 'if out["lang"].startswith("en"):', "validation-lang"),
    M("C12", "chunks", 'due = (last + timedelta(days=interval)).date()',
      'due = (last - timedelta(days=interval)).date()', "fsrs-due"),
]

assert len(MUTANTS) == 60, len(MUTANTS)


def copy_tree(dst: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(REPO / "src", dst / "src", ignore=ignore)
    shutil.copytree(REPO / "tests", dst / "tests", ignore=ignore)


def run_tests(work: Path, modules: list[str], timeout: int = 180) -> tuple[int, str, float]:
    env = {**os.environ, "HOME": str(work / "home"), "LF_DATA": str(work / "data"),
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0"}
    (work / "home").mkdir(exist_ok=True)
    (work / "data").mkdir(exist_ok=True)
    env.pop("PYTHONPATH", None)
    t0 = time.perf_counter()
    try:
        p = subprocess.run([sys.executable, "-B", "-m", "unittest", *modules, "-q"],
                           cwd=str(work), env=env, capture_output=True, text=True, timeout=timeout)
        rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        rc, out = 124, "timeout"
    return rc, out, round(time.perf_counter() - t0, 2)


def run_mutant(m: dict) -> dict:
    work = Path(tempfile.mkdtemp(prefix=f"lf-mut-{m['id']}-"))
    try:
        copy_tree(work)
        path = work / m["file"]
        src = path.read_text(encoding="utf-8")
        count = src.count(m["find"])
        if count != 1:
            return {**{k: m[k] for k in ("id", "module", "file", "category")},
                    "status": "invalid_mutation", "find_count": count,
                    "killed": False, "returncode": None, "duration_s": 0.0,
                    "detail": f"expected exactly 1 occurrence, got {count}"}
        mutated = src.replace(m["find"], m["replace"], 1)
        try:
            ast.parse(mutated)
        except SyntaxError as e:
            return {**{k: m[k] for k in ("id", "module", "file", "category")},
                    "status": "invalid_syntax", "killed": False, "returncode": None,
                    "duration_s": 0.0, "detail": str(e)}
        path.write_text(mutated, encoding="utf-8")
        rc, out, dur = run_tests(work, TARGETS[m["module"]])
        killed = rc != 0
        return {"id": m["id"], "module": m["module"], "file": m["file"],
                "category": m["category"], "status": "killed" if killed else "survived",
                "killed": killed, "returncode": rc, "duration_s": dur,
                "detail": out.strip().splitlines()[-1] if out.strip() else ""}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", choices=["baseline", "final"], required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--baseline", help="baseline JSON for final comparison")
    args = ap.parse_args()

    # 未变异副本自检，避免把环境问题误判为杀死
    sanity = {}
    for module, tests in TARGETS.items():
        work = Path(tempfile.mkdtemp(prefix=f"lf-sanity-{module}-"))
        try:
            copy_tree(work)
            rc, out, dur = run_tests(work, tests)
            sanity[module] = {"returncode": rc, "duration_s": dur}
            if rc != 0:
                print(f"sanity FAILED {module}: {out[-1000:]}", file=sys.stderr)
                return 2
        finally:
            shutil.rmtree(work, ignore_errors=True)

    started = time.time()
    rows = []
    for i, m in enumerate(MUTANTS, 1):
        r = run_mutant(m)
        rows.append(r)
        print(f"[{i:02d}/{len(MUTANTS)}] {r['id']} {r['module']:11s} {r['status']:16s} {r.get('duration_s')}s",
              flush=True)
    killed = sum(1 for r in rows if r["killed"])
    total = len(rows)
    report = {
        "schema_version": 1,
        "label": args.label,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": sys.version.split()[0],
        "total_mutants": total,
        "killed": killed,
        "survived": total - killed,
        "kill_rate": round(killed / total, 4) if total else 0.0,
        "duration_s": round(time.time() - started, 2),
        "sanity": sanity,
        "targets": TARGETS,
        "mutants": rows,
        "surviving_ids": [r["id"] for r in rows if not r["killed"]],
    }
    if args.baseline and Path(args.baseline).exists():
        base = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        report["baseline"] = {k: base.get(k) for k in
                              ("label", "generated_at", "total_mutants", "killed", "survived",
                               "kill_rate", "surviving_ids", "duration_s")}
        report["baseline"]["surviving"] = [
            {k: r.get(k) for k in ("id", "module", "category", "status", "detail")}
            for r in base.get("mutants", []) if not r.get("killed")]
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"label": args.label, "killed": killed, "total": total,
                      "kill_rate": report["kill_rate"], "surviving": report["surviving_ids"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
