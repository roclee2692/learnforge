"""模糊测试反例固化回归：把差分模糊探针覆盖的边界最小用例固化为确定性断言。

包含开发期真实修复的缺陷最小复现（TCP DES go-back-N 停滞、精确规划器上界误剪），
以及各算子空集/单节点/极值/子正规/环路等边界。另含模糊驱动快速冒烟（27 模块 × 30 = 810 例，0 失败）。
"""
import math
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import fuzz  # noqa: E402
from learnforge import planner_exact as PE  # noqa: E402
from learnforge.verifiers import os_algos as OS, db_algos as DB, cn_algos as CN  # noqa: E402
from learnforge.verifiers import co_algos as CO  # noqa: E402


class FuzzRegressions(unittest.TestCase):
    def test_tcp_des_tail_losses_go_back_n(self):
        # 开发期真实缺陷：RTO 后 flight 计数丢失已发丢包致停滞；最小复现 n=22 尾部双丢包 tahoe
        r = CN.tcp_packet_des(22, 16, losses=(21, 20, 6, 5), algo="tahoe")
        self.assertTrue(r["completed"])
        self.assertGreaterEqual(r["retransmissions"], 4)

    def test_planner_bound_no_overprune(self):
        # 开发期真实缺陷：上界只算当前可用物品而低估误剪；最小复现（先修链 + 预算）
        items = [{"id": "A", "value": 1, "cost": 5, "prereq": []},
                 {"id": "B", "value": 100, "cost": 5, "prereq": ["A"]},
                 {"id": "C", "value": 60, "cost": 6, "prereq": []}]
        r = PE.exact_plan(items, 11)
        self.assertEqual(r["value"], 101)  # A+B 优于 C
        self.assertTrue(r["optimal"])

    def test_cpu_sched_exact_turnaround_invariant(self):
        procs = [{"name": "P0", "arrive": 7, "burst": 9},
                 {"name": "P1", "arrive": 5, "burst": 1},
                 {"name": "P2", "arrive": 0, "burst": 3}]
        r = OS.cpu_sched(procs, "SRTF")
        avg_ta = sum(row["turnaround"] for row in r["trace"]) / 3
        self.assertGreaterEqual(avg_ta, sum(p["burst"] for p in procs) / 3)

    def test_decompose_small_population(self):
        # 模糊生成器曾对小属性集采样越界；源码须正确处理 2 属性 R
        d = DB.decompose_3nf("AB", "A->B")
        self.assertTrue(d["lossless"])

    def test_keys_single_and_empty(self):
        self.assertEqual(DB.keys("A", "")["keys"], ["A"])
        self.assertEqual(DB.keys("AB", "A->B")["keys"], ["A"])

    def test_ieee754_subnormal_add(self):
        a = 5e-324  # double 最小子正规
        r = CO.ieee754(value=a, other=a, op="add", precision="double")
        self.assertEqual(r["value"], struct.unpack(">d", struct.pack(">d", a + a))[0])

    def test_ieee754_inf_minus_inf_nan(self):
        r = CO.ieee754(value="inf", other="inf", op="sub", precision="single")
        self.assertEqual(r["class"], "nan")

    def test_ieee754_overflow_to_inf(self):
        r = CO.ieee754(value=3e38, other=3e38, op="add", precision="single")
        self.assertEqual(r["class"], "inf")

    def test_page_replace_empty_and_single(self):
        self.assertEqual(OS.page_replace(3, [], "FIFO")["faults"], 0)
        self.assertEqual(OS.page_replace(1, [1, 2, 1], "LRU")["faults"], 3)

    def test_routing_single_unreachable(self):
        r = CN.routing(["A", "B"], [["A", "B", 1]], "B")
        self.assertIsNone(r["dist"]["A"])
        self.assertEqual(CN.routing(["A"], [], "A")["dist"]["A"], 0)

    def test_disk_empty_requests(self):
        self.assertEqual(OS.disk_sched(100, [], "SSTF")["total"], 0)

    def test_planner_cycle(self):
        with self.assertRaises(ValueError):
            PE.exact_plan([{"id": "A", "value": 1, "cost": 1, "prereq": ["B"]},
                           {"id": "B", "value": 1, "cost": 1, "prereq": ["A"]}], 5)

    def test_hamming_single_bit_sweep(self):
        data = "10110"
        cw = CO.hamming(data, parity="even")["codeword"]
        for pos in range(len(cw)):
            flip = cw[:pos] + ("0" if cw[pos] == "1" else "1") + cw[pos + 1:]
            r = CO.hamming(data, parity="even", received_bits=flip)
            self.assertTrue(r["correctable"])
            self.assertEqual(r["decoded_data"], data)

    def test_fuzz_harness_smoke(self):
        r = fuzz.run_fuzz(total=810, seed=424242, per_module=30)
        self.assertEqual(r["total_failed"], 0, r["failures"][:5])
        self.assertGreaterEqual(r["total_cases"], 800)


class FuzzV1Regressions(unittest.TestCase):
    """v1.0 新模块强不变量固化（ds 树/图、规范标号、校准、检索）。"""

    def test_ds_tree_mixed_ops_invariant(self):
        import random
        from learnforge.verifiers import ds_algos as DS
        rng = random.Random(11)
        for fn in (DS.avl, DS.rbtree):
            for _ in range(20):
                ops, s = [], set()
                for _ in range(rng.randint(100, 300)):
                    k = rng.randint(0, 80)
                    if rng.random() < 0.6:
                        ops.append({"op": "insert", "key": k}); s.add(k)
                    else:
                        ops.append({"op": "delete", "key": k}); s.discard(k)
                self.assertEqual(fn(ops)["final_inorder"], sorted(s))

    def test_btree_plus_mixed_ops_invariant(self):
        import random
        from learnforge.verifiers import ds_algos as DS
        rng = random.Random(12)
        for _ in range(30):
            order = rng.choice([3, 4, 5, 6, 7]); plus = rng.random() < 0.5
            ops, s = [], set()
            for _ in range(rng.randint(100, 300)):
                k = rng.randint(0, 90)
                if rng.random() < 0.6:
                    ops.append({"op": "insert", "key": k}); s.add(k)
                else:
                    ops.append({"op": "delete", "key": k}); s.discard(k)
            self.assertEqual(DS.btree(order, ops, plus=plus)["final_inorder"], sorted(s))

    def test_kmp_overlapping_matches(self):
        from learnforge.verifiers import ds_algos as DS
        self.assertEqual(DS.kmp("bbb", "b")["matches"], [0, 1, 2])
        self.assertEqual(DS.kmp("aaaa", "aa")["matches"], [0, 1, 2])

    def test_maxflow_eq_mincut(self):
        import random
        from learnforge.verifiers import ds_algos as DS
        rng = random.Random(13)
        for _ in range(40):
            nodes = ["s", "t"] + [f"n{i}" for i in range(rng.randint(1, 5))]
            edges = [[u, v, rng.randint(1, 15)] for u in nodes for v in nodes if u != v and rng.random() < 0.4]
            self.assertTrue(DS.shortest_flow(nodes, edges, "s", "t", "dinic")["maxflow_eq_mincut"])

    def test_canonical_permutation_invariance(self):
        import random
        from learnforge import canonical as C
        rng = random.Random(14)
        for _ in range(200):
            ok, case, detail = fuzz.fuzz_canonical(rng)
            self.assertTrue(ok, (case, detail))

    def test_canonical_noniso_distinct(self):
        from learnforge import canonical as C
        nodes = ["v0", "v1", "v2", "v3", "v4"]
        path = [[nodes[i], nodes[i + 1], 1] for i in range(4)]
        star = [[nodes[0], nodes[i], 1] for i in range(1, 5)]
        self.assertNotEqual(C.canonical_graph(nodes, path, False), C.canonical_graph(nodes, star, False))

    def test_calibration_cold_start_finite(self):
        import random
        from learnforge import calibration as CAL
        rng = random.Random(15)
        for _ in range(20):
            ok, case, detail = fuzz.fuzz_calibration_cold(rng)
            self.assertTrue(ok, (case, detail))

    def test_retrieval_bm25plus_oracle(self):
        import random
        rng = random.Random(16)
        for _ in range(100):
            ok, case, detail = fuzz.fuzz_retrieval_oracle(rng)
            self.assertTrue(ok, (case, detail))

    def test_retrieval_empty_docs_guard(self):
        from learnforge import retrieval as R
        idx = R.BM25Index([("a", ""), ("b", "")], delta=1.0)
        self.assertEqual(idx.search("算法"), [])

    def test_fuzz_v1_smoke(self):
        r = fuzz.run_fuzz(seed=20261202, per_module=40)
        self.assertEqual(r["total_failed"], 0, r["failures"][:5])
        self.assertGreaterEqual(r["total_cases"], 1500)


if __name__ == "__main__":
    unittest.main()