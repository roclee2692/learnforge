"""calibration 变异杀伤精确断言：缺省参数等价、收敛迭代数、ECE/Elo 精确值、盲测误差分解、帕累托。"""
import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import calibration as CAL  # noqa: E402
from learnforge.store import Data  # noqa: E402

R2 = [[1, 0, 1, 0], [1, 1, 0, 0], [0, 0, 1, 0], [1, 0, 1, 1], [0, 1, 0, 0]]


class CalibrateMutationKills(unittest.TestCase):
    def test_default_args_equivalence(self):
        # 缺省常数变异（l2/n_nodes/tol）必与显式原值输出不一致 → 杀伤
        a = CAL.calibrate_irt(R2, model="1pl")
        b = CAL.calibrate_irt(R2, model="1pl", l2=0.1, n_iter=120, n_nodes=31, tol=1e-9)
        self.assertEqual(a, b)

    def test_default_b_reference(self):
        f = CAL.calibrate_irt(R2, model="1pl")
        for got, want in zip(f["b"], [-0.44561, 0.41147, -0.44561, 1.38303]):
            self.assertAlmostEqual(got, want, places=4)
        self.assertEqual(f["iterations"], 15)

    def test_convergence_not_premature(self):
        rng = random.Random(1)
        U, I = 800, 60
        tb = [rng.uniform(-1.5, 1.5) for _ in range(I)]
        tt = [rng.gauss(0, 1) for _ in range(U)]
        resp = [[1 if rng.random() < 1 / (1 + math.exp(-(tt[u] - tb[i]))) else 0
                 for i in range(I)] for u in range(U)]
        f = CAL.calibrate_irt(resp, model="1pl", l2=0.05, n_iter=60, n_nodes=25)
        # 收敛循环/阈值变异致提前中断 → 迭代数骤降被杀伤
        self.assertGreaterEqual(f["iterations"], 5)

    def test_empty_and_ragged(self):
        self.assertEqual(CAL.calibrate_irt([])["b"], [])
        self.assertEqual(CAL.calibrate_irt([[]])["iterations"], 0)
        self.assertEqual(len(CAL.calibrate_irt([[1, 0, 1]])["b"]), 3)

    def test_elo_default_equivalence_and_exact(self):
        resp = [[1, 0], [0, 1]]
        self.assertEqual(CAL.elo_baseline(resp), CAL.elo_baseline(resp, k=32, init=1500.0))
        e = CAL.elo_baseline(resp)
        self.assertAlmostEqual(e["learner_elo"][0], 1499.2637, places=3)
        self.assertAlmostEqual(e["learner_elo"][1], 1500.8004, places=3)

    def test_ece_exact_and_default(self):
        p, a = [0.1, 0.9, 0.2, 0.8], [0, 1, 0, 1]
        self.assertAlmostEqual(CAL._ece(p, a), 0.15, places=6)
        self.assertEqual(CAL._ece(p, a), CAL._ece(p, a, n_bins=10))
        self.assertAlmostEqual(CAL._ece([0.95], [1]), 0.05, places=6)
        # 同箱聚合对 n_bins 敏感：n_bins=10→11 缺省变异必改变 ECE
        self.assertAlmostEqual(CAL._ece([0.11, 0.19], [0, 1]), 0.35, places=6)
        self.assertNotEqual(CAL._ece([0.11, 0.19], [0, 1]), CAL._ece([0.11, 0.19], [0, 1], n_bins=11))


def _ledger(root, recs):
    (root / "ledger").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    (root / "ledger" / "holdout.jsonl").write_text(
        "\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    return Data(root)


class HoldoutMutationKills(unittest.TestCase):
    def test_metrics_exact(self):
        with tempfile.TemporaryDirectory() as d:
            recs = [{"q": "a", "score": 0, "pred": 0.2, "concept": "os.proc", "type": "choice"},
                    {"q": "b", "score": 1, "pred": 0.8, "concept": "os.proc", "type": "choice"}]
            h = CAL.calibrate_holdout(_ledger(Path(d), recs), "os")
            self.assertEqual(h["n"], 2)
            self.assertAlmostEqual(h["mae"], 0.2, places=5)
            self.assertAlmostEqual(h["conservative_score"], 0.268069, places=5)
            self.assertLess(h["conservative_score"], 0.5)
            self.assertIn("os.proc", h["by_concept"])

    def test_missing_field_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            recs = [{"q": "a", "score": 0, "pred": 0.2},
                    {"q": "b", "score": 1, "pred": 0.8},
                    {"q": "c", "score": 1}]  # 缺 pred → 须跳过
            h = CAL.calibrate_holdout(_ledger(Path(d), recs), "os")
            self.assertEqual(h["n"], 2)

    def test_list_concept_first(self):
        with tempfile.TemporaryDirectory() as d:
            recs = [{"q": "a", "score": 0, "pred": 0.2, "concept": ["os.proc", "os.mem"]}]
            h = CAL.calibrate_holdout(_ledger(Path(d), recs), "os")
            self.assertIn("os.proc", h["by_concept"])


class ParetoMutationKills(unittest.TestCase):
    def test_pareto_front_exact(self):
        concepts = [{"id": f"K{i}", "weight": i + 1, "cost": 10,
                     "prereq": [f"K{i-1}"] if i > 0 else [], "stability": 5.0} for i in range(10)]
        sim = CAL.simulate_schedule(concepts, days=14, budget=60, seed=1, n_sim=200)
        self.assertEqual(sim["pareto_front"], ["random", "exact"])
        # 被支配策略不得进入前沿
        self.assertNotIn("weight", sim["pareto_front"])
        self.assertNotIn("heuristic", sim["pareto_front"])


if __name__ == "__main__":
    unittest.main()