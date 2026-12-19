"""全库 6 科形式化性质自检（只读，不污染用户数据目录）。

lf selftest [--pack PACK] [--seed S] [--json]：
- 数据仓库结构 / 盲测防绕过 / 全量种子验算 / 账本一致性
- 全算子核心数学不变量（树结构、KMP vs find、MST 切分、最大流=最小割、IEEE754 vs struct 等）
"""
from __future__ import annotations

import math
import random
import struct
import tempfile
from pathlib import Path


def _operator_invariants(seed=0):
    from .verifiers import ds_algos as DS, cn_algos as CN, co_algos as CO
    from .verifiers import os_algos as OS, db_algos as DB, compiler_algos as CP
    rng = random.Random(seed)
    checks = {}

    def find_all(t, p):
        out, i = [], t.find(p)
        while i >= 0:
            out.append(i); i = t.find(p, i + 1)
        return out

    # 树结构不变量（随机混合操作 + 有序集合比对）
    for name, fn in [("avl", DS.avl), ("rbtree", DS.rbtree)]:
        ok = True
        for _ in range(30):
            ops, s = [], set()
            for _ in range(rng.randint(5, 60)):
                k = rng.randint(0, 40)
                if rng.random() < 0.6:
                    ops.append({"op": "insert", "key": k}); s.add(k)
                else:
                    ops.append({"op": "delete", "key": k}); s.discard(k)
            try:
                if fn(ops)["final_inorder"] != sorted(s):
                    ok = False
            except AssertionError:
                ok = False
        checks[f"ds.{name}"] = ok
    ok = True
    for _ in range(30):
        order = rng.choice([3, 4, 5])
        ops, s = [], set()
        for _ in range(rng.randint(5, 60)):
            k = rng.randint(0, 50)
            if rng.random() < 0.6:
                ops.append({"op": "insert", "key": k}); s.add(k)
            else:
                ops.append({"op": "delete", "key": k}); s.discard(k)
        try:
            if DS.btree(order, ops, plus=rng.random() < 0.5)["final_inorder"] != sorted(s):
                ok = False
        except AssertionError:
            ok = False
    checks["ds.btree"] = ok
    # KMP vs find
    ok = True
    for _ in range(100):
        t = "".join(rng.choice("abc") for _ in range(rng.randint(1, 30)))
        p = "".join(rng.choice("abc") for _ in range(rng.randint(1, 4)))
        if DS.kmp(t, p)["matches"] != find_all(t, p):
            ok = False
    checks["ds.kmp"] = ok
    # MST prim==kruskal
    ok = True
    for _ in range(40):
        nodes = [f"n{i}" for i in range(rng.randint(2, 7))]
        edges = [[u, v, rng.randint(1, 20)] for u in nodes for v in nodes if u < v and rng.random() < 0.5]
        p = DS.mst_aoe(nodes, edges, "prim"); k = DS.mst_aoe(nodes, edges, "kruskal")
        if p["connected"] and p["total_weight"] != k["total_weight"]:
            ok = False
    checks["ds.mst"] = ok
    # 最大流=最小割
    ok = True
    for _ in range(40):
        nodes = ["s", "t"] + [f"n{i}" for i in range(rng.randint(1, 4))]
        edges = [[u, v, rng.randint(1, 10)] for u in nodes for v in nodes if u != v and rng.random() < 0.4]
        try:
            if not DS.shortest_flow(nodes, edges, "s", "t", "dinic")["maxflow_eq_mincut"]:
                ok = False
        except AssertionError:
            ok = False
    checks["ds.maxflow_mincut"] = ok
    # IEEE754 vs struct
    ok = True
    for _ in range(100):
        v = rng.uniform(-1e6, 1e6)
        if CO.ieee754(value=v, precision="single")["hex"][2:].lower() != struct.pack(">f", v).hex():
            ok = False
    checks["co.ieee754"] = ok
    # 页面置换 OPT <= FIFO/LRU
    ok = True
    for _ in range(40):
        refs = [rng.randint(0, 6) for _ in range(15)]
        f = rng.randint(2, 4)
        opt = OS.page_replace(f, refs, "OPT")["faults"]
        if opt > OS.page_replace(f, refs, "FIFO")["faults"] or opt > OS.page_replace(f, refs, "LRU")["faults"]:
            ok = False
    checks["os.page_replace_opt"] = ok
    # 闭包幂等
    ok = True
    for _ in range(30):
        attrs = "ABCDE"
        fds = "; ".join(f"{rng.choice(attrs)}->{rng.choice(attrs)}" for _ in range(4))
        c = DB.closure("A", fds)["closure"]
        if DB.closure(c, fds)["closure"] != c:
            ok = False
    checks["db.closure_idempotent"] = ok
    # DFA 最小化语言等价
    ok = True
    for rex in ["(a|b)*abb", "a*b*", "(a|b)*", "a(b|c)*"]:
        full = CP.regex_dfa(rex, minimize=False)["dfa"]
        mini = CP.regex_dfa(rex)["min_dfa"]
        alpha = CP.regex_dfa(rex)["alphabet"]
        for _ in range(50):
            s = "".join(rng.choice(alpha) for _ in range(rng.randint(0, 7)))
            if CP._dfa_match(full, s) != CP._dfa_match(mini, s):
                ok = False
    checks["compiler.dfa_minimize"] = ok
    return checks


def _holdout_guard():
    from .store import Data, LFError
    import os
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
        (root / "holdout").mkdir()
        (root / "holdout" / "os.jsonl").write_text("{}\n", encoding="utf-8")
        (root / "bank").mkdir()
        data = Data(root)
        try:
            data.p("holdout", "os.jsonl")
            return False
        except LFError:
            pass
        os.symlink(root / "holdout", root / "bank" / "link")
        try:
            from .store import read_jsonl
            read_jsonl(data.p("bank", "link", "os.jsonl"))
            return False
        except LFError:
            return True


def _v2_invariants():
    """v2.0 不变量：契约模块、来源降级、语块挖空、沙箱隔离、事务存储、SSE、Web 安全头。"""
    from . import __version__, chunks, events, migrate, provenance, sandbox, store, verifiers, web
    checks = {}
    try:
        # v3 keeps every v2 invariant; this key remains for old report consumers.
        checks["version_2"] = str(__version__).startswith(("2.", "3."))
        r = provenance.enforce_evidence_policy({
            "title": "课程软文", "summary": "限时优惠", "source": "x", "kind": "method",
            "evidence_level": "high", "applicability": "通用", "source_type": "official",
            "raw_url": "https://udemy.com/course/x"})
        checks["provenance_commercial_cap"] = (r["source_type"] == "commercial"
                                                and r["evidence_level"] == "anecdotal"
                                                and r.get("downgraded") is True)
        r2 = provenance.enforce_evidence_policy({
            "title": "官方", "summary": "s", "source": "x", "kind": "method",
            "evidence_level": "high", "applicability": "通用", "source_type": "official",
            "raw_url": "https://example.org/doc",
            "verbatim_quote": "This is a verbatim quote over twelve characters.",
            "retrieved_at": "2026-01-02T03:04:05Z", "verified_original": True})
        checks["provenance_valid_official"] = (r2["verified_original"]
                                               and r2["evidence_level"] == "high")
        card = {"id": "selftest-1", "sentence": "Er fährt mit dem Fahrrad.",
                "chunk": "fährt", "lang": "de", "article": "", "plural": "",
                "case_hint": "V2", "concepts": []}
        q1 = chunks.chunk_to_cloze_question(card)
        q2 = chunks.chunk_to_cloze_question(card)
        checks["chunk_cloze_deterministic"] = q1 == q2 and "____" in q1["stem"]
        checks["lang_umlaut"] = bool(verifiers.get("lang.check_cloze")("faehrt", ["fährt"])["correct"])
        py = sandbox.run_python_check("def f(x):\n    return x + 1\n",
                                      [{"fn": "f", "args": [1], "expected": 2}], timeout_s=1.0)
        checks["sandbox_python"] = bool(py["correct"])
        pyb = sandbox.run_python_check("import os\n", [], timeout_s=1.0)
        checks["sandbox_python_block"] = pyb["blocked_reason"] is not None
        sh = sandbox.run_shell_check("cat a.txt", {"a.txt": "ok\n"}, "ok", timeout_s=1.0)
        checks["sandbox_shell"] = bool(sh["correct"])
        shb = sandbox.run_shell_check("cat /etc/passwd", {}, "", timeout_s=1.0)
        checks["sandbox_shell_block"] = shb["blocked_reason"] is not None
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            (root / "ledger").mkdir()
            p1 = root / "ledger" / "x.jsonl"
            e1 = store.write_with_etag(p1, "a: 1\n", None)
            checks["etag_deterministic"] = e1 == store.compute_etag(p1)
            p2 = root / "ledger" / "y.jsonl"
            a = store.append_jsonl(p2, {"n": 1}, idempotency_key="k")
            b = store.append_jsonl(p2, {"n": 1}, idempotency_key="k")
            checks["idempotent_append"] = a == b and len(store.read_jsonl(p2)) == 1
            broken = root / "ledger" / "broken.jsonl"
            broken.write_bytes(b'{"ok":1}\n\x00bad\n')
            rep = store.repair_jsonl(broken, dry_run=True)
            checks["repair_dry_run"] = (not rep["written"]) and broken.read_bytes().endswith(b"bad\n")
            ev = events.publish(root, "selftest", {"ok": True})
            got, _ = events.read_since(root, ev["id"] - 1)
            checks["events_ring"] = any(x["id"] == ev["id"] for x in got)
        checks["web_security_headers"] = ("default-src 'self'" in web.CSP
                                          and web.MAX_BODY_BYTES > 0)
        checks["schema_version_2"] = migrate.SCHEMA_VERSION == 2
    except Exception:
        checks.setdefault("v2_exception", False)
        checks["v2_exception"] = False
    return checks


def run_selftest(data=None, pack=None, seed=0):
    """只读自检。返回 {operators, holdout_guard, v2, packs, all_passed}。"""
    from .grade import verify
    report = {"seed": seed}
    report["operators"] = _operator_invariants(seed)
    report["holdout_guard"] = _holdout_guard()
    report["v2"] = _v2_invariants()
    packs_report = {}
    if data is not None:
        packs = [pack] if pack else data.packs()
        for p in packs:
            pr = {"structure": False, "seed_verify": False, "dag_acyclic": False, "n_seed": 0, "n_bad": 0}
            pd = data.p("packs", p)
            pr["structure"] = all((pd / f).exists() for f in ("pack.yaml", "map.yaml", "blueprint.yaml"))
            cmap = data.concept_map(p)
            ids = {c["id"] for c in cmap}
            # DAG 无环（Kahn）
            pre = {c["id"]: [x for x in c["prereq"] if x in ids] for c in cmap}
            indeg = {k: len(v) for k, v in pre.items()}
            ready = [k for k in indeg if indeg[k] == 0]
            seen = 0
            while ready:
                u = ready.pop()
                seen += 1
                for v in pre:
                    if u in pre[v]:
                        indeg[v] -= 1
                        if indeg[v] == 0:
                            ready.append(v)
            pr["dag_acyclic"] = seen == len(ids)
            seed_qs = [q for q in data.bank().values() if q["id"].startswith(f"{p}-seed-")]
            pr["n_seed"] = len(seed_qs)
            bad = [q["id"] for q in seed_qs if (q.get("verify") or q["type"] == "sql") and verify(data, q)["ok"] is not True]
            pr["n_bad"] = len(bad)
            pr["seed_verify"] = len(bad) == 0 and len(seed_qs) > 0
            packs_report[p] = pr
    report["packs"] = packs_report
    op_ok = all(report["operators"].values())
    pack_ok = all(pr["structure"] and pr["seed_verify"] and pr["dag_acyclic"] for pr in packs_report.values()) if packs_report else True
    v2_ok = all(report["v2"].values())
    report["all_passed"] = op_ok and report["holdout_guard"] and v2_ok and pack_ok
    return report