"""检索升级测试：高级分词、BM25+ δ、缓存、多源 RRF。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import retrieval as R  # noqa: E402


class AdvancedTokenizer(unittest.TestCase):
    def test_camelcase(self):
        self.assertEqual(R.tokenize_advanced("getUserName"), ["get", "user", "name"])

    def test_underscore(self):
        self.assertEqual(R.tokenize_advanced("foo_bar_baz"), ["foo", "bar", "baz"])

    def test_abbreviation(self):
        self.assertEqual(R.tokenize_advanced("HTTPServer"), ["http", "server"])

    def test_chinese(self):
        t = R.tokenize_advanced("银行家算法")
        self.assertIn("银行", t)
        self.assertIn("算法", t)

    def test_mixed(self):
        t = R.tokenize_advanced("CPU调度 cpuScheduler")
        self.assertIn("cpu", t)
        self.assertIn("scheduler", t)


class BM25Plus(unittest.TestCase):
    def test_delta_lower_bound(self):
        docs = [("d1", "算法 算法 算法"), ("d2", "算法")]
        base = R.BM25Index(docs).search("算法", 2)
        plus = R.BM25Index(docs, delta=1.0).search("算法", 2)
        # BM25+ 对低 tf 文档加 δ 下界，分数更高
        plus_d2 = dict(plus)["d2"]
        base_d2 = dict(base)["d2"]
        self.assertGreater(plus_d2, base_d2)

    def test_cache_hit(self):
        idx = R.BM25Index([("d1", "银行家"), ("d2", "调度")])
        r1 = idx.search("银行家", 5)
        r2 = idx.search("银行家", 5)
        self.assertEqual(r1, r2)
        self.assertIn(("银行家", 5), idx._cache)

    def test_empty_docs(self):
        idx = R.BM25Index([])
        self.assertEqual(idx.search("x"), [])
        idx2 = R.BM25Index([("d1", "")])
        self.assertEqual(idx2.avgdl, 1.0)  # 空文档保护


class MultiSource(unittest.TestCase):
    def test_rrf_fusion(self):
        sources = [("book", [("b1", "银行家算法"), ("b2", "调度")]),
                   ("exp", [("e1", "银行家 经验技巧")])]
        res = R.multi_source_rrf(sources, "银行家", 5)
        ids = [r[0] for r in res]
        self.assertIn("b1", ids)
        self.assertIn("e1", ids)

    def test_advanced_beats_baseline_camel(self):
        docs = [("d1", "cpu_scheduler 进程调度"), ("d2", "page_replace 页面置换")]
        base = R.BM25Index(docs).search("cpuScheduler", 5)
        adv = R.BM25Index(docs, delta=1.0, tokenizer=R.tokenize_advanced).search("cpuScheduler", 5)
        self.assertEqual(base, [])  # 基线不分驼峰
        self.assertEqual(adv[0][0], "d1")  # 高级分词命中


if __name__ == "__main__":
    unittest.main()