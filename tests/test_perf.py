"""性能链路测试（快速）：合成数据确定性、检索/规划/导出链路输出稳定与基本指标。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import perf, synth  # noqa: E402


class Perf(unittest.TestCase):
    def test_synth_deterministic(self):
        self.assertEqual(synth.synth_questions(100, seed=2), synth.synth_questions(100, seed=2))
        self.assertEqual(synth.synth_concepts(50, seed=1), synth.synth_concepts(50, seed=1))
        r1 = synth.synth_irt(20, 20, seed=3)
        r2 = synth.synth_irt(20, 20, seed=3)
        self.assertEqual(r1[0], r2[0])

    def test_retrieval_chain_deterministic(self):
        qs = synth.synth_questions(500, seed=2)
        a = perf.chain_retrieval(qs, n_queries=20, seed=10)
        b = perf.chain_retrieval(qs, n_queries=20, seed=10)
        self.assertEqual(a["output_hash"], b["output_hash"])
        self.assertEqual(a["rrf_top_hash"], b["rrf_top_hash"])
        self.assertGreater(a["p95_ms"], 0)

    def test_planner_chain(self):
        r = perf.chain_planner(n=60, seed=11, time_limit=0.5, mc_samples=50)
        self.assertGreaterEqual(r["upper_bound"], r["incumbent_value"])
        self.assertEqual(r["n"], 60)

    def test_export_verify_chain(self):
        qs = synth.synth_questions(200, seed=2)
        r = perf.chain_export_verify(qs)
        self.assertEqual(r["exported"], 200)
        self.assertEqual(r["verify_bad"], 0)
        self.assertGreater(r["verified"], 0)


if __name__ == "__main__":
    unittest.main()