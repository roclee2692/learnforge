"""变异引擎自身测试：≥8 算子、生成可执行变异体、击杀非等价/存活等价变异体。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import mutation_engine as ME  # noqa: E402


class MutationEngine(unittest.TestCase):
    def test_eight_operators(self):
        src = ME.module_source("learnforge.verifiers.cn_algos")
        ms = ME.generate_mutants(src, max_per_op=3)
        ops = {m["op"] for m in ms}
        self.assertGreaterEqual(len(ops), 8)
        self.assertTrue({"arith", "compare", "logic", "const", "index", "branch", "return", "loop"} <= ops)

    def test_mutants_compile_and_differ(self):
        src = ME.module_source("learnforge.fsrs")
        ms = ME.generate_mutants(src, max_per_op=2)
        self.assertTrue(ms)
        for m in ms:
            compile(m["source"], "<m>", "exec")
            self.assertNotEqual(m["source"], src)

    def test_kills_non_equivalent(self):
        # fsrs W[0] 常数变异改变 init 稳定度 → 被精确探针击杀
        src = ME.module_source("learnforge.fsrs")
        ms = ME.generate_mutants(src, ops=["const"])
        target = next(m for m in ms if m["line"] == 10)
        r = ME.run_mutant("learnforge.fsrs", target["source"],
                          ["tests.test_mutation_probes2.FsrsExact"], timeout=30)
        self.assertEqual(r["status"], "killed")

    def test_survives_equivalent(self):
        # sql_rewrite._render 死代码 return 变异 → 存活（等价）
        src = ME.module_source("learnforge.sql_rewrite")
        ms = ME.generate_mutants(src, ops=["return"])
        target = next(m for m in ms if m["line"] == 108)
        r = ME.run_mutant("learnforge.sql_rewrite", target["source"],
                          ["tests.test_sql_rewrite"], timeout=30)
        self.assertEqual(r["status"], "survived")


if __name__ == "__main__":
    unittest.main()