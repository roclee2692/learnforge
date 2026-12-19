"""retrieval 变异杀伤精确断言：Jaccard/RRF 精确值、缺省参数等价、单中文词元、多源装载分支。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import retrieval as R  # noqa: E402
from learnforge.store import Data  # noqa: E402

DOCS = [("d1", "算法 调度 算法"), ("d2", "树 图"), ("d3", "算法 树")]


class RetrievalMutationKills(unittest.TestCase):
    def test_jaccard_exact(self):
        self.assertEqual(R.jaccard_rank(DOCS, "算法", k=5), [("d1", 0.5), ("d3", 0.5)])

    def test_rrf_exact(self):
        fused = R.rrf_fuse([[("a", 9), ("b", 1)], [("b", 9), ("c", 1)]], k=60, top=5)
        self.assertEqual(fused, [("b", 0.032522), ("a", 0.016393), ("c", 0.016129)])

    def test_retrieve_returns_ranked(self):
        self.assertEqual(R.retrieve(DOCS, "算法", k=3), [("d1", 0.032787), ("d3", 0.032258)])
        self.assertEqual(R.retrieve_advanced(DOCS, "算法", k=3), [("d1", 0.032787), ("d3", 0.032258)])

    def test_multi_source_exact(self):
        out = R.multi_source_rrf([("s1", DOCS), ("s2", [("d4", "算法 算法")])], "算法", k=3)
        self.assertEqual(out, [("d1", 0.016393), ("d4", 0.016393), ("d3", 0.016129)])

    def test_default_args_equivalence(self):
        # k/top 缺省：用 >10 文档使截断生效（k=10→11 变异必改变结果数）
        docs12 = [(f"d{i:02d}", "算法 " + ("x " * i)) for i in range(12)]
        self.assertEqual(R.jaccard_rank(docs12, "算法"), R.jaccard_rank(docs12, "算法", k=10))
        self.assertEqual(len(R.jaccard_rank(docs12, "算法")), 10)
        rk = [[(f"d{i}", 1.0 / (i + 1)) for i in range(12)]]
        self.assertEqual(R.rrf_fuse(rk), R.rrf_fuse(rk, k=60, top=10))
        self.assertEqual(len(R.rrf_fuse(rk)), 10)
        self.assertEqual(R.retrieve(docs12, "算法"), R.retrieve(docs12, "算法", k=10))
        self.assertEqual(R.retrieve_advanced(docs12, "算法"),
                         R.retrieve_advanced(docs12, "算法", k=10, delta=1.0))
        src12 = [("s", docs12)]
        self.assertEqual(R.multi_source_rrf(src12, "算法"),
                         R.multi_source_rrf(src12, "算法", k=10, delta=1.0, rrf_k=60))
        # delta 缺省：用多项查询使 δ 改变 BM25+ 排名（delta=1.0→2.0 变异必改变融合输出）
        dd = [("d0", "树 cache 算法 图"), ("d1", "cpu 树"), ("d2", "树 算法"),
              ("d3", "算法 调度 图 图 cache cpu"), ("d4", "调度")]
        q = "cpu cache 树"
        self.assertEqual(R.retrieve_advanced(dd, q), R.retrieve_advanced(dd, q, k=10, delta=1.0))
        self.assertNotEqual(R.retrieve_advanced(dd, q, delta=1.0), R.retrieve_advanced(dd, q, delta=2.0))
        self.assertEqual(R.multi_source_rrf([("s1", dd)], q),
                         R.multi_source_rrf([("s1", dd)], q, k=10, delta=1.0, rrf_k=60))
        self.assertNotEqual(R.multi_source_rrf([("s1", dd)], q, delta=1.0),
                            R.multi_source_rrf([("s1", dd)], q, delta=2.0))

    def test_single_chinese_token(self):
        self.assertEqual(R.tokens("树"), ["树"])
        self.assertEqual(R.tokenize_advanced("树"), ["树"])


class LoadSourcesMutationKills(unittest.TestCase):
    def test_all_three_sources_loaded(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            pk = root / "packs" / "os"
            (pk / "book").mkdir(parents=True)
            (pk / "skills").mkdir()
            (pk / "book" / "ch1.pages.jsonl").write_text(
                json.dumps({"page": 1, "text": "进程调度算法"}) + "\n", encoding="utf-8")
            (pk / "experiences.jsonl").write_text(
                json.dumps({"id": "e1", "title": "调度经验", "summary": "优先级"}) + "\n", encoding="utf-8")
            (pk / "skills" / "s1.json").write_text(
                json.dumps({"id": "s1", "title": "技能", "versions": [{"steps": ["画甘特图"]}]}),
                encoding="utf-8")
            sources = R.load_pack_sources(Data(root), "os")
            names = {n for n, _ in sources}
            self.assertEqual(names, {"book", "experiences", "skills"})
            self.assertIsInstance(sources, list)


if __name__ == "__main__":
    unittest.main()