"""ds_algos 变异杀伤精确断言：计数器精确值、层序/平衡因子完整性、非法输入校验、深树不变量。

针对 AST 变异基线存活位点补充强断言（常数初始化、循环提前中断、逻辑翻转、校验分支）。
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge.verifiers import ds_algos as DS  # noqa: E402


class DsMutationKills(unittest.TestCase):
    def test_kmp_comparisons_exact(self):
        # 比较计数初始化常数变异（comparisons=0→1）必被精确值杀伤
        self.assertEqual(DS.kmp("ababab", "abab")["comparisons"], 6)
        self.assertEqual(DS.kmp("aaaa", "aa")["comparisons"], 4)
        self.assertEqual(DS.kmp("ababab", "abab")["matches"], [0, 2])

    def test_kmp_non_string_raises(self):
        with self.assertRaises(ValueError):
            DS.kmp(123, "a")
        with self.assertRaises(ValueError):
            DS.kmp("abc", None)

    def test_sort_counters_exact(self):
        data = [3, 1, 2, 5, 4]
        expect = {"insertion": (6, 7), "shell": (8, 10), "heap": (12, 18),
                  "quick": (6, 6), "merge": (6, 12)}
        for algo, (cmp, mov) in expect.items():
            r = DS.sort_trace(data, algo)
            self.assertEqual(r["comparisons"], cmp, algo)
            self.assertEqual(r["moves"], mov, algo)
            self.assertEqual(r["sorted"], sorted(data), algo)

    def test_huffman_wpl_and_codes_exact(self):
        h = DS.huffman({"a": 5, "b": 9, "c": 12, "d": 13, "e": 16, "f": 45})
        self.assertEqual(h["wpl"], 224)
        self.assertEqual(h["codes"], {"f": "0", "c": "100", "d": "101",
                                      "a": "1100", "b": "1101", "e": "111"})

    def test_huffman_invalid_weight_not_first(self):
        # 校验循环提前中断变异：非法权重置于非首位仍须报错
        with self.assertRaises(ValueError):
            DS.huffman({"a": 5, "b": 9, "c": -1})
        with self.assertRaises(ValueError):
            DS.huffman({})
        with self.assertRaises(ValueError):
            DS.huffman([("a", 1)])

    def test_avl_levelorder_and_bf_complete(self):
        ops = [{"op": "insert", "key": k} for k in [10, 20, 30, 40, 50, 25]]
        r = DS.avl(ops)
        self.assertEqual(r["final_levelorder"], [30, 20, 40, 10, 25, 50])
        self.assertEqual(set(r["final_levelorder"]), {10, 20, 25, 30, 40, 50})
        self.assertEqual(r["trace"][-1]["balance_factors"],
                         {30: 0, 20: 0, 40: -1, 10: 0, 25: 0, 50: 0})
        # 层序/平衡因子须覆盖全部键（循环提前中断变异杀伤）
        for step in r["trace"]:
            self.assertEqual(set(step["levelorder"]), set(step["inorder"]))
            self.assertEqual(set(step["balance_factors"]), set(step["inorder"]))

    def test_avl_deep_tree_balance_invariant(self):
        # 深树触发独立高度校验：_avl_check 高度算术变异须被失衡断言杀伤
        ops = [{"op": "insert", "key": k} for k in range(1, 32)]
        ops += [{"op": "delete", "key": k} for k in range(1, 32, 2)]
        r = DS.avl(ops)
        self.assertEqual(r["final_inorder"], list(range(2, 32, 2)))
        for step in r["trace"]:
            self.assertTrue(all(abs(bf) <= 1 for bf in step["balance_factors"].values()))

    def test_avl_check_returns_true_height(self):
        # _avl_check 返回真实高度（1+max）：高度算术变异须被精确高度断言杀伤
        root = None; tr = []
        for k in [10, 20, 30, 40, 50]:
            root = DS._avl_insert(root, k, tr)
        self.assertEqual(root.key, 20)
        self.assertEqual(DS._avl_check(root), 3)
        self.assertEqual(DS._avl_check(None), 0)

    def test_rbtree_deep_tree(self):
        ops = [{"op": "insert", "key": k} for k in range(1, 32)]
        ops += [{"op": "delete", "key": k} for k in range(1, 32, 3)]
        r = DS.rbtree(ops)
        self.assertEqual(r["final_inorder"], [k for k in range(1, 32) if k % 3 != 1])

    def test_mst_empty_nodes_raises(self):
        with self.assertRaises(ValueError):
            DS.mst_aoe([], [], "prim")
        with self.assertRaises(ValueError):
            DS.mst_aoe("ABC", [], "prim")

    def test_mst_total_weight_exact(self):
        m = DS.mst_aoe(["A", "B", "C"], [["A", "B", 1], ["B", "C", 2], ["A", "C", 3]], "prim")
        self.assertEqual(m["total_weight"], 3)
        self.assertTrue(m["connected"])

    def test_dinic_bad_sink_raises(self):
        with self.assertRaises(ValueError):
            DS.shortest_flow(["s", "t"], [["s", "t", 5]], "s", "zzz", "dinic")

    def test_dinic_maxflow_value(self):
        r = DS.shortest_flow(["s", "a", "t"], [["s", "a", 3], ["a", "t", 2]], "s", "t", "dinic")
        self.assertTrue(r["maxflow_eq_mincut"])


if __name__ == "__main__":
    unittest.main()