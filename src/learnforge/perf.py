"""大规模性能剖析：5 条核心链路 + cProfile 热点 + tracemalloc 峰值。

链路：① 5000 题 BM25/RRF 检索 P95/内存；② 500 节点 DAG 规划 + 蒙特卡洛；
③ 200×200 IRT 标定（ECE/概率 RMSE）；④ 批量生成 500 题去重吞吐；⑤ 全量导出与校验。
run_perf(profile=True) 返回各链路指标与全局 top-10 热点；优化前后同种子核心输出哈希一致。
"""
from __future__ import annotations

import cProfile
import hashlib
import io
import json
import pstats
import random
import time
import tracemalloc
from pathlib import Path

from . import synth, irt, retrieval, planner_exact as PE

SRC = Path(__file__).resolve().parent
_REPO_ROOT = str(SRC.parent.parent) + "/"


def _hash(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def chain_retrieval(questions, n_queries=100, seed=10):
    docs = [(q["id"], q["stem"]) for q in questions]
    idx = retrieval.BM25Index(docs)
    rng = random.Random(seed)
    queries = [rng.choice(questions)["stem"][:12] for _ in range(n_queries)]
    lat = []
    top = []
    for q in queries:
        t = time.perf_counter()
        r = idx.search(q, k=10)
        lat.append((time.perf_counter() - t) * 1000)
        top.append(r)
    lat.sort()
    p95 = lat[int(0.95 * (len(lat) - 1))]
    fused = retrieval.retrieve(docs, queries[0], k=10)
    return {"p95_ms": round(p95, 4), "mean_ms": round(sum(lat) / len(lat), 4),
            "n_queries": n_queries, "n_docs": len(docs),
            "output_hash": _hash(top[:20]), "rrf_top_hash": _hash(fused)}


def chain_planner(n=500, seed=11, time_limit=1.0, mc_samples=200):
    concepts = synth.synth_concepts(n, seed)
    budget = int(sum(c["cost"] for c in concepts) * 0.2)
    t = time.perf_counter()
    r = PE.exact_plan(concepts, budget, time_limit=time_limit, use_memo=False)
    plan_time = time.perf_counter() - t
    # 蒙特卡洛：随机拓扑可行子集估值分布
    rng = random.Random(seed)
    by = {c["id"]: c for c in concepts}
    pre = {c["id"]: set(c["prereq"]) for c in concepts}
    vals = []
    for _ in range(mc_samples):
        sel = set()
        order = list(concepts)
        rng.shuffle(order)
        cost = 0.0
        for c in order:
            if pre[c["id"]] <= sel and cost + c["cost"] <= budget:
                sel.add(c["id"])
                cost += c["cost"]
        vals.append(sum(by[s]["value"] for s in sel))
    mc_mean = sum(vals) / len(vals)
    return {"n": n, "incumbent_value": r["value"], "upper_bound": r["upper_bound"],
            "plan_time_s": round(plan_time, 4), "mc_mean_value": round(mc_mean, 2),
            "mc_samples": mc_samples, "output_hash": _hash([r["value"], r["upper_bound"]])}


def chain_irt(seed=3):
    resp, ta, tb, tt = synth.synth_irt(200, 200, seed)
    t = time.perf_counter()
    fit = irt.calibrate(resp, n_iter=120, n_nodes=41, tol=1e-9)
    dt = time.perf_counter() - t
    prmse = irt.probability_rmse(resp, fit["a"], fit["b"], fit["theta"], ta, tb, tt)
    return {"n_records": 40000, "calibrate_s": round(dt, 3), "ece": fit["ece"],
            "probability_rmse": prmse, "iterations": fit["iterations"],
            "output_hash": _hash([fit["ece"], prmse])}


def chain_generate(seed=12, count=500):
    import tempfile
    from . import cli, pipeline as P
    from .store import Data
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "packs").mkdir(); (root / "bank").mkdir()
        (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
        cli.install_packs(root, ["os", "db", "cn", "co", "compiler"])
        data = Data(root)
        t = time.perf_counter()
        r = P.generate_questions(data, "co", count=count, seed=seed)
        dt = time.perf_counter() - t
        return {"count": count, "generated": len(r["generated"]), "skipped": r["skipped"],
                "generate_s": round(dt, 3),
                "throughput_per_s": round(len(r["generated"]) / dt, 2) if dt else 0,
                "output_hash": _hash([q["stem"] for q in r["generated"]])}


def chain_export_verify(questions):
    import tempfile
    from . import cli
    from .store import Data, read_jsonl
    from .grade import verify
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "packs").mkdir(); (root / "bank").mkdir()
        (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
        cli.install_packs(root, ["os", "db", "cn", "co", "compiler"])
        data = Data(root)
        # 导出 synth 题库到 JSONL
        export = root / "bank" / "syn.real.jsonl"
        t = time.perf_counter()
        with export.open("w", encoding="utf-8") as f:
            for q in questions:
                rec = dict(q, source="real", pack="os", concept=["os.proc.state"],
                           type="choice", answer="A", options={"A": "x", "B": "y"})
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        export_time = time.perf_counter() - t
        loaded = read_jsonl(export)
        # 校验自带可验算题
        bank = data.bank()
        verifiable = [q for q in bank.values() if q.get("verify") or q["type"] == "sql"]
        t = time.perf_counter()
        bad = [q["id"] for q in verifiable if verify(data, q)["ok"] is not True]
        verify_time = time.perf_counter() - t
        return {"exported": len(loaded), "export_s": round(export_time, 3),
                "verified": len(verifiable), "verify_bad": len(bad),
                "verify_s": round(verify_time, 3), "output_hash": _hash([len(loaded), len(bad)])}


def run_perf(profile=True):
    questions = synth.synth_questions(5000, seed=2)
    chains = {}
    pr = cProfile.Profile()
    if profile:
        pr.enable()
    tracemalloc.start()
    chains["retrieval"] = chain_retrieval(questions)
    chains["planner"] = chain_planner()
    chains["irt"] = chain_irt()
    chains["generate"] = chain_generate()
    chains["export_verify"] = chain_export_verify(questions)
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    if profile:
        pr.disable()
    hotspots = []
    if profile:
        s = io.StringIO()
        ps = pstats.Stats(pr, stream=s).sort_stats("cumulative")
        ps.print_stats(25)
        for line in s.getvalue().splitlines():
            if "learnforge" in line or "synth" in line:
                hotspots.append(line.strip().replace(_REPO_ROOT, ""))
    return {"chains": chains, "peak_memory_mb": round(peak / 1e6, 3),
            "hotspots_top": hotspots[:10]}


if __name__ == "__main__":
    import sys
    out = run_perf(profile=True)
    json.dump(out, open(sys.argv[1] if len(sys.argv) > 1 else "reports/perf_baseline.json", "w"),
              ensure_ascii=False, indent=1)
    for name, c in out["chains"].items():
        print(name, {k: v for k, v in c.items() if k != "output_hash"})
    print("peak_mb", out["peak_memory_mb"])