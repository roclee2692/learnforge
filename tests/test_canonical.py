"""规范标号测试：图置换不变 + 非同构区分 + source/sink 角色保持 + AHU 树。"""
import itertools
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import canonical as C  # noqa: E402


def rand_graph(rng, n, directed, weighted):
    nodes = [f"v{i}" for i in range(n)]
    edges = []
    for i in range(n):
        for j in range(n):
            if i == j or (not directed and j < i):
                continue
            if rng.random() < 0.4:
                edges.append([nodes[i], nodes[j], rng.randint(1, 5) if weighted else 1])
    return nodes, edges


def permute(nodes, edges, perm):
    mp = {nodes[i]: f"p{perm[i]}" for i in range(len(nodes))}
    return list(mp.values()), [[mp[u], mp[v], w] for u, v, w in edges]


class CanonicalGraph(unittest.TestCase):
    def test_permutation_invariance(self):
        rng = random.Random(9)
        for _ in range(150):
            n = rng.randint(3, 6)
            d = rng.random() < 0.5
            w = rng.random() < 0.5
            nodes, edges = rand_graph(rng, n, d, w)
            c1 = C.canonical_graph(nodes, edges, d)
            perm = list(range(n)); rng.shuffle(perm)
            nn, ne = permute(nodes, edges, perm)
            self.assertEqual(c1, C.canonical_graph(nn, ne, d))

    def test_nonisomorphic_distinct(self):
        rng = random.Random(10)
        for _ in range(80):
            n = rng.randint(3, 5)
            n1, e1 = rand_graph(rng, n, False, True)
            n2, e2 = rand_graph(rng, n, False, True)
            c1 = C.canonical_graph(n1, e1, False)
            c2 = C.canonical_graph(n2, e2, False)
            if c1 == c2:
                def norm(es):
                    return sorted((min(a, b), max(a, b), w) for a, b, w in es)
                e2n = norm(e2)
                iso = any(norm([(mp[u], mp[v], w) for u, v, w in e1]) == e2n
                          for p in itertools.permutations(range(n))
                          for mp in [{n1[i]: n2[p[i]] for i in range(n)}])
                self.assertTrue(iso, "规范编码碰撞但非同构")

    def test_weight_distinguishes(self):
        nodes = ["a", "b", "c"]
        e1 = [["a", "b", 1], ["b", "c", 1]]
        e2 = [["a", "b", 1], ["b", "c", 2]]
        self.assertNotEqual(C.canonical_graph(nodes, e1), C.canonical_graph(nodes, e2))

    def test_marks_role_preserving(self):
        nodes = ["s", "a", "t"]
        edges = [["s", "a", 1], ["a", "t", 1]]
        c1 = C.canonical_graph(nodes, edges, True, marks=["s", "t"])
        nn, ne = permute(nodes, edges, [2, 0, 1])
        # 置换后 source/sink 角色随顶点移动
        mp = {nodes[i]: nn[i] for i in range(3)}
        c2 = C.canonical_graph(nn, ne, True, marks=[mp["s"], mp["t"]])
        self.assertEqual(c1, c2)


class CanonicalTree(unittest.TestCase):
    def test_ahu_rooted(self):
        ch = {0: [1, 2], 1: [3, 4], 2: [], 3: [], 4: []}
        self.assertEqual(C.canonical_tree(ch, 0), "((()())())")

    def test_undirected_permutation_invariance(self):
        rng = random.Random(11)
        for _ in range(100):
            nodes = [f"t{i}" for i in range(rng.randint(3, 7))]
            edges = [[nodes[i], nodes[rng.randint(0, i - 1)]] for i in range(1, len(nodes))]
            c1 = C.canonical_undirected_tree(nodes, edges)
            perm = list(range(len(nodes))); rng.shuffle(perm)
            mp = {nodes[i]: f"u{perm[i]}" for i in range(len(nodes))}
            ne = [[mp[u], mp[v]] for u, v in edges]
            self.assertEqual(c1, C.canonical_undirected_tree(list(mp.values()), ne))

    def test_nonisomorphic_trees(self):
        # 路径 vs 星形（4 节点）
        path = (["a", "b", "c", "d"], [["a", "b"], ["b", "c"], ["c", "d"]])
        star = (["a", "b", "c", "d"], [["a", "b"], ["a", "c"], ["a", "d"]])
        self.assertNotEqual(C.canonical_undirected_tree(*path), C.canonical_undirected_tree(*star))


if __name__ == "__main__":
    unittest.main()