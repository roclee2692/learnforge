"""calibration 引擎测试：冷启动不发散、Elo 相关、盲测零读取误差分解、多策略仿真。"""
import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import calibration as CAL, irt, synth  # noqa: E402
from learnforge.store import Data  # noqa: E402

_OPENED = []
_HOOK = [False]


def _audit(ev, args):
    if _HOOK[0] and ev == "open":
        _OPENED.append(str(args[0]))


sys.addaudithook(_audit)


class IRT(unittest.TestCase):
    def test_cold_start_no_divergence(self):
        resp = [[1] * 5 + [0] * 5 for _ in range(20)]
        f = CAL.calibrate_irt(resp, model="1pl", l2=0.5)
        self.assertTrue(all(math.isfinite(x) for x in f["b"]))
        self.assertTrue(all(math.isfinite(x) for x in f["theta"]))
        self.assertLess(max(f["b"]), 10)
        self.assertGreater(min(f["b"]), -10)

    def test_1pl_recovery_small(self):
        rng = random.Random(1)
        U, I = 800, 60
        tb = [rng.uniform(-1.5, 1.5) for _ in range(I)]
        tt = [rng.gauss(0, 1) for _ in range(U)]
        resp = [[1 if rng.random() < 1 / (1 + math.exp(-(tt[u] - tb[i]))) else 0 for i in range(I)] for u in range(U)]
        f = CAL.calibrate_irt(resp, model="1pl", l2=0.05, n_iter=60, n_nodes=25)
        self.assertLess(irt.recovery_rmse(f["b"], tb), 0.12)
        self.assertLess(f["ece"], 0.05)
        self.assertEqual(len(f["se_b"]), I)

    def test_2pl_runs_and_se(self):
        resp, ta, tb, tt = synth.synth_irt(150, 60, seed=2)
        f = CAL.calibrate_irt(resp, model="2pl", l2=0.1, n_iter=60)
        self.assertEqual(len(f["a"]), 60)
        self.assertEqual(len(f["se_b"]), 60)
        self.assertLess(f["ece"], 0.06)

    def test_elo_correlation(self):
        resp, _, _, tt = synth.synth_irt(120, 60, seed=3)
        elo = CAL.elo_baseline(resp)
        f = CAL.calibrate_irt(resp, model="1pl", n_iter=60)
        import statistics
        mx, my = statistics.mean(elo["learner_elo"]), statistics.mean(f["theta"])
        cov = sum((a - mx) * (b - my) for a, b in zip(elo["learner_elo"], f["theta"]))
        corr = cov / math.sqrt(sum((a - mx) ** 2 for a in elo["learner_elo"]) * sum((b - my) ** 2 for b in f["theta"]))
        self.assertGreater(corr, 0.9)

    def test_invalid_model(self):
        with self.assertRaises(ValueError):
            CAL.calibrate_irt([[1, 0]], model="3pl")


class Holdout(unittest.TestCase):
    def test_zero_read_and_metrics(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "ledger").mkdir(); (root / "holdout").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            (root / "holdout" / "os.jsonl").write_text('{"id":"os-h-1","stem":"秘密"}\n', encoding="utf-8")
            rng = random.Random(5)
            recs = []
            for i in range(500):
                p = 0.2 + 0.6 * rng.random()
                a = 1 if rng.random() < p else 0
                recs.append({"q": f"os-h-{i}", "score": a, "pred": round(p, 3),
                             "concept": ["os.proc.state"], "type": "choice", "pack": "os"})
            (root / "ledger" / "holdout.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
            data = Data(root)
            _OPENED.clear(); _HOOK[0] = True
            try:
                h = CAL.calibrate_holdout(data, "os")
            finally:
                _HOOK[0] = False
            bad = [p for p in _OPENED if "holdout" in Path(p).parts and "holdout_index" not in p]
            self.assertEqual(bad, [])
            self.assertTrue(h["zero_read"])
            self.assertEqual(h["n"], 500)
            for k in ("mae", "rmse", "brier", "ece", "conservative_score", "by_concept", "by_type"):
                self.assertIn(k, h)
            self.assertLess(h["ece"], 0.08)

    def test_empty_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "ledger").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            data = Data(root)
            h = CAL.calibrate_holdout(data, "os")
            self.assertEqual(h["n"], 0)


class Simulate(unittest.TestCase):
    def test_four_strategies_and_pareto(self):
        concepts = [{"id": f"K{i}", "weight": (i % 5) + 1, "cost": 5 + (i % 4) * 3,
                     "prereq": [f"K{i-1}"] if i > 0 else [], "stability": 5.0} for i in range(10)]
        sim = CAL.simulate_schedule(concepts, days=10, budget=60, seed=1, n_sim=80)
        self.assertEqual(set(sim["strategies"]), {"random", "weight", "heuristic", "exact"})
        for s in sim["strategies"].values():
            self.assertEqual(len(s["daily_mean"]), 10)
            self.assertEqual(len(s["ci90"]), 10)
            for lo, hi in s["ci90"]:
                self.assertLessEqual(lo, hi)
        self.assertTrue(sim["pareto_front"])
        # exact 应不劣于 random
        self.assertGreaterEqual(sim["strategies"]["exact"]["total_expected"],
                                sim["strategies"]["random"]["total_expected"])

    def test_deterministic(self):
        concepts = [{"id": f"K{i}", "weight": i + 1, "cost": 10, "prereq": [], "stability": 5.0} for i in range(6)]
        a = CAL.simulate_schedule(concepts, days=7, seed=3, n_sim=50)
        b = CAL.simulate_schedule(concepts, days=7, seed=3, n_sim=50)
        self.assertEqual(a["strategies"], b["strategies"])


if __name__ == "__main__":
    unittest.main()