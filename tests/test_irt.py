"""IRT 标定测试：小样本校准/ECE/概率恢复 + 充分样本 Rasch 难度参数恢复 RMSE<0.08。"""
import math
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import irt, synth  # noqa: E402


class IRT(unittest.TestCase):
    def test_small_calibration(self):
        resp, ta, tb, tt = synth.synth_irt(120, 120, seed=3)
        fit = irt.calibrate(resp, n_iter=80, n_nodes=31, tol=1e-9)
        self.assertLess(fit["ece"], 0.05)
        prmse = irt.probability_rmse(resp, fit["a"], fit["b"], fit["theta"], ta, tb, tt)
        self.assertLess(prmse, 0.08)
        self.assertEqual(len(fit["a"]), 120)
        self.assertEqual(len(fit["theta"]), 120)

    def test_rasch_parameter_recovery(self):
        # 充分样本（1500 学习者×100 题）Rasch 难度参数恢复 RMSE<0.08
        rng = random.Random(7)
        U, I = 1500, 100
        tb = [rng.uniform(-1.5, 1.5) for _ in range(I)]
        tt = [rng.gauss(0, 1) for _ in range(U)]
        resp = [[1 if rng.random() < 1 / (1 + math.exp(-(tt[u] - tb[i]))) else 0
                 for i in range(I)] for u in range(U)]
        fit = irt.calibrate(resp, n_iter=50, n_nodes=21, tol=1e-8, fix_a=1.0)
        self.assertLess(irt.recovery_rmse(fit["b"], tb), 0.08)
        self.assertLess(fit["ece"], 0.05)
        self.assertTrue(all(abs(a - 1.0) < 1e-9 for a in fit["a"]))

    def test_ece_perfect_calibration(self):
        # 用真实参数计算 ECE 应很小
        resp, ta, tb, tt = synth.synth_irt(200, 200, seed=3)
        ece = irt.calibration_ece(resp, ta, tb, tt)
        self.assertLess(ece, 0.05)

    def test_sigmoid_bounds(self):
        self.assertAlmostEqual(irt._sigmoid(0), 0.5)
        self.assertGreater(irt._sigmoid(10), 0.99)
        self.assertLess(irt._sigmoid(-10), 0.01)


if __name__ == "__main__":
    unittest.main()