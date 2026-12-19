"""selftest 变异杀伤：聚合逻辑（seed_verify/pack_ok/all_passed 的 and→or）须被失败 pack 场景杀伤。

_operator_invariants 的随机抽样循环/种子/比例变异属等价变异（正确求解器下任意抽样均全 True，
输出不变），见 reports/equivalent_mutants.md。本文件聚焦可杀伤的判定聚合分支。
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import selftest, cli  # noqa: E402
from learnforge.store import Data  # noqa: E402


class SelftestMutationKills(unittest.TestCase):
    def test_failing_pack_aggregation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir(); (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["ds"])
            data = Data(root)
            # 令种子验算全部失败 → seed_verify/pack_ok/all_passed 须为 False
            with mock.patch("learnforge.grade.verify", return_value={"ok": False}):
                r = selftest.run_selftest(data, pack="ds")
            self.assertFalse(r["packs"]["ds"]["seed_verify"])
            self.assertGreater(r["packs"]["ds"]["n_bad"], 0)
            self.assertFalse(r["all_passed"])

    def test_passing_pack_aggregation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir(); (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["ds"])
            r = selftest.run_selftest(Data(root), pack="ds")
            self.assertTrue(r["packs"]["ds"]["seed_verify"])
            self.assertTrue(r["all_passed"])

    def test_operator_invariants_keys(self):
        ops = selftest._operator_invariants(seed=0)
        self.assertEqual(set(ops), {
            "ds.avl", "ds.rbtree", "ds.btree", "ds.kmp", "ds.mst", "ds.maxflow_mincut",
            "co.ieee754", "os.page_replace_opt", "db.closure_idempotent", "compiler.dfa_minimize"})
        self.assertTrue(all(ops.values()))


if __name__ == "__main__":
    unittest.main()