"""selftest 引擎测试：算子不变量、盲测防绕过、6 科只读自检。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import selftest, cli  # noqa: E402
from learnforge.store import Data  # noqa: E402


class SelfTest(unittest.TestCase):
    def test_operator_invariants(self):
        ops = selftest._operator_invariants(seed=1)
        self.assertTrue(all(ops.values()), ops)
        self.assertGreaterEqual(len(ops), 10)

    def test_holdout_guard(self):
        self.assertTrue(selftest._holdout_guard())

    def test_full_six_packs(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir(); (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["os", "db", "cn", "co", "compiler", "ds"])
            data = Data(root)
            r = selftest.run_selftest(data, seed=0)
            self.assertTrue(r["all_passed"])
            self.assertEqual(set(r["packs"]), {"os", "db", "cn", "co", "compiler", "ds"})
            for p, pr in r["packs"].items():
                self.assertTrue(pr["structure"])
                self.assertTrue(pr["seed_verify"])
                self.assertTrue(pr["dag_acyclic"])
                self.assertEqual(pr["n_seed"], 20)

    def test_single_pack(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir(); (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["ds"])
            r = selftest.run_selftest(Data(root), pack="ds")
            self.assertEqual(set(r["packs"]), {"ds"})
            self.assertTrue(r["all_passed"])

    def test_deterministic(self):
        a = selftest._operator_invariants(seed=5)
        b = selftest._operator_invariants(seed=5)
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()