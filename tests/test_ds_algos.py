"""ds 8 求解器测试：独立参考对拍 + 结构不变量 + 非法输入。"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge.verifiers import ds_algos as DS  # noqa: E402
from learnforge import verifiers  # noqa: E402


def find_all(t, p):
    out, i = [], t.find(p)
    while i >= 0:
        out.append(i)
        i = t.find(p, i + 1)
    return out


class Trees(unittest.TestCase):
    def test_avl_random_mixed(self):
        rng = random.Random(1)
        for _ in range(150):
            ops, s = [], set()
            for _ in range(rng.randint(1, 80)):
                k = rng.randint(0, 50)
                if rng.random() < 0.6:
                    ops.append({"op": "insert", "key": k}); s.add(k)
                else:
                    ops.append({"op": "delete", "key": k}); s.discard(k)
            r = DS.avl(ops)
            self.assertEqual(r["final_inorder"], sorted(s))

    def test_avl_rotation_types(self):
        r = DS.avl([{"op": "insert", "key": k} for k in (3, 2, 1)])  # LL
        self.assertIn("LL", r["trace"][2]["rotations"])
        r = DS.avl([{"op": "insert", "key": k} for k in (1, 2, 3)])  # RR
        self.assertIn("RR", r["trace"][2]["rotations"])
        r = DS.avl([{"op": "insert", "key": k} for k in (3, 1, 2)])  # LR
        self.assertIn("LR", r["trace"][2]["rotations"])

    def test_rbtree_random_mixed(self):
        rng = random.Random(2)
        for _ in range(200):
            ops, s = [], set()
            for _ in range(rng.randint(1, 100)):
                k = rng.randint(0, 60)
                if rng.random() < 0.6:
                    ops.append({"op": "insert", "key": k}); s.add(k)
                else:
                    ops.append({"op": "delete", "key": k}); s.discard(k)
            r = DS.rbtree(ops)
            self.assertEqual(r["final_inorder"], sorted(s))

    def test_btree_and_plus(self):
        rng = random.Random(3)
        for plus in (False, True):
            for _ in range(150):
                order = rng.choice([3, 4, 5, 6, 7])
                ops, s = [], set()
                for _ in range(rng.randint(1, 90)):
                    k = rng.randint(0, 70)
                    if rng.random() < 0.6:
                        ops.append({"op": "insert", "key": k}); s.add(k)
                    else:
                        ops.append({"op": "delete", "key": k}); s.discard(k)
                r = DS.btree(order, ops, plus=plus)
                self.assertEqual(r["final_inorder"], sorted(s))

    def test_tree_invalid(self):
        with self.assertRaises(ValueError):
            DS.avl([{"op": "bad", "key": 1}])
        with self.assertRaises(ValueError):
            DS.rbtree([{"op": "insert", "key": 1.5}])
        with self.assertRaises(ValueError):
            DS.btree(2, [{"op": "insert", "key": 1}])


class Strings(unittest.TestCase):
    def test_kmp_vs_find(self):
        rng = random.Random(4)
        for _ in range(500):
            t = "".join(rng.choice("abc") for _ in range(rng.randint(1, 40)))
            p = "".join(rng.choice("abc") for _ in range(rng.randint(1, 5)))
            self.assertEqual(DS.kmp(t, p)["matches"], find_all(t, p))

    def test_kmp_nextval(self):
        r = DS.kmp("abaabcabaabc", "abaabc")
        self.assertEqual(r["next"], [-1, 0, 0, 1, 1, 2])
        self.assertEqual(r["nextval"], [-1, 0, -1, 1, 0, 2])

    def test_kmp_empty_pattern(self):
        with self.assertRaises(ValueError):
            DS.kmp("abc", "")

    def test_huffman_wpl_and_reversible(self):
        r = DS.huffman({"a": 5, "b": 9, "c": 12, "d": 13, "e": 16, "f": 45})
        self.assertEqual(r["wpl"], 224)
        # 前缀无关
        codes = list(r["codes"].values())
        for a in codes:
            for b in codes:
                if a != b:
                    self.assertFalse(b.startswith(a))

    def test_huffman_single(self):
        r = DS.huffman({"x": 7})
        self.assertEqual(r["codes"], {"x": "0"})
        self.assertEqual(r["wpl"], 7)


class Graphs(unittest.TestCase):
    def test_mst_prim_kruskal_agree(self):
        rng = random.Random(5)
        for _ in range(100):
            nodes = [f"N{i}" for i in range(rng.randint(2, 8))]
            edges = [[u, v, rng.randint(1, 20)] for u in nodes for v in nodes if u < v and rng.random() < 0.5]
            p = DS.mst_aoe(nodes, edges, "prim")
            k = DS.mst_aoe(nodes, edges, "kruskal")
            if p["connected"]:
                self.assertEqual(p["total_weight"], k["total_weight"])
                self.assertEqual(len(p["mst_edges"]), len(nodes) - 1)

    def test_aoe_critical_path(self):
        nodes = ["v1", "v2", "v3", "v4"]
        edges = [["v1", "v2", 3], ["v1", "v3", 2], ["v2", "v4", 2], ["v3", "v4", 4]]
        r = DS.mst_aoe(nodes, edges, "aoe")
        self.assertEqual(r["project_duration"], 6)
        self.assertIn(["v1", "v3"], r["critical_path"])
        self.assertIn(["v3", "v4"], r["critical_path"])

    def test_aoe_cycle_raises(self):
        with self.assertRaises(ValueError):
            DS.mst_aoe(["a", "b"], [["a", "b", 1], ["b", "a", 1]], "aoe")

    def test_bellman_ford_vs_floyd(self):
        rng = random.Random(6)
        for _ in range(100):
            nodes = [f"N{i}" for i in range(rng.randint(2, 6))]
            edges = [[u, v, rng.randint(0, 15)] for u in nodes for v in nodes if u != v and rng.random() < 0.4]
            bf = DS.shortest_flow(nodes, edges, nodes[0], algo="bellman_ford")
            fl = DS.shortest_flow(nodes, edges, nodes[0], algo="floyd")
            for v in nodes:
                self.assertEqual(bf["dist"][v], fl["dist"][nodes[0]][v])

    def test_negative_cycle_extraction(self):
        r = DS.shortest_flow(["A", "B", "C"], [["A", "B", 1], ["B", "C", -2], ["C", "A", -1]], "A")
        self.assertIsNotNone(r["negative_cycle"])
        cyc = r["negative_cycle"]
        self.assertEqual(cyc[0], cyc[-1])  # 闭合环

    def test_dinic_maxflow_mincut(self):
        nodes = ["s", "a", "b", "t"]
        edges = [["s", "a", 10], ["s", "b", 5], ["a", "t", 5], ["b", "t", 10], ["a", "b", 3]]
        r = DS.shortest_flow(nodes, edges, "s", "t", "dinic")
        self.assertEqual(r["max_flow"], 13)
        self.assertTrue(r["maxflow_eq_mincut"])

    def test_dinic_random_mincut(self):
        rng = random.Random(7)
        for _ in range(60):
            nodes = ["s", "t"] + [f"n{i}" for i in range(rng.randint(1, 5))]
            edges = [[u, v, rng.randint(1, 10)] for u in nodes for v in nodes if u != v and rng.random() < 0.4]
            r = DS.shortest_flow(nodes, edges, "s", "t", "dinic")
            self.assertTrue(r["maxflow_eq_mincut"])


class Sort(unittest.TestCase):
    def test_all_six_vs_sorted(self):
        rng = random.Random(8)
        for algo in ("insertion", "shell", "heap", "quick", "merge", "radix"):
            for _ in range(80):
                data = [rng.randint(0, 999) for _ in range(rng.randint(0, 30))]
                r = DS.sort_trace(data, algo)
                self.assertEqual(r["sorted"], sorted(data))
                self.assertGreaterEqual(r["comparisons"], 0)

    def test_sort_invalid(self):
        with self.assertRaises(ValueError):
            DS.sort_trace([1, -2], "radix")
        with self.assertRaises(ValueError):
            DS.sort_trace([1, 2], "bubble")


class Registry(unittest.TestCase):
    def test_registered(self):
        for n in ("ds.avl", "ds.rbtree", "ds.btree", "ds.kmp", "ds.huffman",
                  "ds.mst_aoe", "ds.shortest_flow", "ds.sort_trace"):
            self.assertIn(n, verifiers.REGISTRY)
        self.assertGreaterEqual(len(verifiers.REGISTRY), 58)


if __name__ == "__main__":
    unittest.main()