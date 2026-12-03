"""canonical 变异杀伤精确断言：规范编码精确值、WL 细化稳定性、marks 角色、缺省边权、空图。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import canonical as C  # noqa: E402


class CanonicalMutationKills(unittest.TestCase):
    def test_empty_graph(self):
        self.assertEqual(C.canonical_graph([], []), "")

    def test_undirected_triangle_exact(self):
        enc = C.canonical_graph(["a", "b", "c"], [["a", "b"], ["b", "c"], ["a", "c"]])
        self.assertEqual(enc, ".,1,1;1,.,1;1,1,.")

    def test_default_edge_weight_is_one(self):
        two = C.canonical_graph(["a", "b", "c"], [["a", "b"], ["b", "c"], ["a", "c"]])
        three = C.canonical_graph(["a", "b", "c"], [["a", "b", 1], ["b", "c", 1], ["a", "c", 1]])
        self.assertEqual(two, three)

    def test_undirected_orientation_invariant(self):
        self.assertEqual(C.canonical_graph(["a", "b"], [["a", "b", 1]]),
                         C.canonical_graph(["a", "b"], [["b", "a", 1]]))

    def test_directed_path_exact(self):
        # 非恒等序的规范编码：个体化回溯取最小 + fallback 分支变异杀伤
        enc = C.canonical_graph(["a", "b", "c"], [["a", "b", 1], ["b", "c", 1]], directed=True)
        self.assertEqual(enc, ".,.,.;.,.,1;1,.,.")

    def test_marks_change_encoding(self):
        g = ["a", "b", "c"]; e = [["a", "b", 1], ["b", "c", 1]]
        nomark = C.canonical_graph(g, e)
        markb = C.canonical_graph(g, e, marks=["b"])
        self.assertNotEqual(nomark, markb)
        self.assertEqual(markb, ".,1,1;1,.,.;1,.,.")

    def test_tree_default_root(self):
        self.assertEqual(C.canonical_tree({0: [1, 2], 1: [], 2: []}), "(()())")
        self.assertEqual(C.canonical_tree({0: [1, 2], 1: [], 2: []}, root=0), "(()())")

    def test_wl_refine_stability(self):
        # WL 细化须达稳定不动点：再细化一次胞腔不变（循环提前中断/分裂阈值变异杀伤）
        nodes = ["v0", "v1", "v2", "v3", "v4"]
        edges = [["v0", "v1", 1], ["v1", "v2", 1], ["v2", "v3", 1], ["v3", "v4", 1]]
        W = C._adjacency(nodes, edges, False)
        init = [list(range(5))]
        cells1, _ = C._wl_refine(W, False, init)
        cells2, _ = C._wl_refine(W, False, cells1)
        self.assertEqual(cells1, cells2)
        # 路径 5 须细化出 >=3 个胞腔（端点/次端点/中心）
        self.assertGreaterEqual(len(cells1), 3)

    def test_canonical_graph_permutation_exact(self):
        # 同构置换命中同一精确编码（最小化分支变异杀伤）
        g = ["a", "b", "c", "d"]
        e = [["a", "b", 1], ["b", "c", 1], ["c", "d", 1]]
        base = C.canonical_graph(g, e)
        perm = ["c", "a", "d", "b"]
        mp = dict(zip(g, perm))
        e2 = [[mp[u], mp[v], w] for u, v, w in e]
        self.assertEqual(base, C.canonical_graph(perm, e2))


if __name__ == "__main__":
    unittest.main()