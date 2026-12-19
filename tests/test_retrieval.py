"""检索引擎测试：倒排 BM25 与朴素全扫描分数一致、RRF 融合、词元。"""
import math
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import retrieval as R  # noqa: E402


def naive_bm25(docs, query, k1=1.2, b=0.75):
    tfs = [Counter(R.tokens(t)) for _, t in docs]
    dl = [sum(c.values()) for c in tfs]
    n = len(docs)
    avg = sum(dl) / n if n else 1.0
    q = R.tokens(query)
    df = {t: sum(1 for c in tfs if t in c) for t in set(q)}
    scores = {}
    for di, c in enumerate(tfs):
        s = 0.0
        for t in q:
            if t in c:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * c[t] * (k1 + 1) / (c[t] + k1 * (1 - b + b * dl[di] / avg))
        if s > 0:
            scores[di] = s
    return sorted(scores.items(), key=lambda x: (-x[1], docs[x[0]][0]))


class Retrieval(unittest.TestCase):
    def setUp(self):
        self.docs = [("d1", "银行家算法避免死锁"), ("d2", "页面置换 FIFO LRU"),
                     ("d3", "子网划分 VLSM 路由"), ("d4", "银行家 安全性 序列"),
                     ("d5", "进程调度 FCFS SJF")]

    def test_bm25_matches_naive(self):
        idx = R.BM25Index(self.docs)
        for q in ["银行家", "调度", "子网 路由", "死锁"]:
            got = idx.search(q, k=5)
            naive = naive_bm25(self.docs, q)[:5]
            self.assertEqual([g[0] for g in got], [self.docs[d][0] for d, _ in naive], q)
            for (gid, gs), (nd, ns) in zip(got, naive):
                self.assertAlmostEqual(gs, ns, places=5)

    def test_rrf_fusion(self):
        r1 = [("a", 9), ("b", 5), ("c", 1)]
        r2 = [("b", 9), ("c", 5), ("d", 1)]
        fused = R.rrf_fuse([r1, r2], k=60, top=3)
        # b 在两路均靠前 → 融合最高
        self.assertEqual(fused[0][0], "b")
        self.assertEqual(len(fused), 3)

    def test_retrieve_returns_relevant(self):
        res = R.retrieve(self.docs, "银行家 死锁", k=3)
        self.assertIn(res[0][0], ("d1", "d4"))

    def test_tokens(self):
        t = R.tokens("银行家 Banker7")
        self.assertIn("banker7", t)
        self.assertIn("银行", t)

    def test_empty(self):
        idx = R.BM25Index([])
        self.assertEqual(idx.search("x"), [])


if __name__ == "__main__":
    unittest.main()