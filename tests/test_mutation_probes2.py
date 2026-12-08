"""变异杀伤精确探针 II：断言精确数值/返回值/异常，击杀常数、算术、索引、返回值与校验分支变异体。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import fsrs as F, model as M, pipeline as P, store as S  # noqa: E402
from learnforge.verifiers import os_algos as OS, co_algos as CO, cn_algos as CN  # noqa: E402
from learnforge.store import Data  # noqa: E402


class FsrsExact(unittest.TestCase):
    def test_init_exact(self):
        self.assertEqual(F.init(F.AGAIN)[0], 0.4872)
        self.assertEqual(F.init(F.HARD)[0], 1.4003)
        self.assertEqual(F.init(F.GOOD)[0], 3.7145)
        self.assertEqual(F.init(F.EASY)[0], 13.8206)

    def test_d0_exact(self):
        self.assertEqual(F._d0(3), 5.1618)  # W[4]
        self.assertEqual(F._d0(4), max(5.1618 - 1.2298, 1))

    def test_retrievability_exact(self):
        self.assertEqual(F.retrievability(0, 10), 1.0)
        self.assertAlmostEqual(F.retrievability(10, 10), (1 + 19 / 81) ** -0.5, places=9)

    def test_review_difficulty_exact(self):
        s, d = F.init(F.GOOD)
        s2, d2 = F.review(s, d, 0, F.GOOD)
        # g=3 → d2 = W[7]*_d0(3) + (1-W[7])*d
        expect_d = 0.031 * F._d0(3) + (1 - 0.031) * d
        self.assertAlmostEqual(d2, min(max(expect_d, 1), 10), places=9)
        s3, d3 = F.review(s, d, 0, F.AGAIN)
        self.assertLessEqual(s3, s)

    def test_rating_boundaries(self):
        self.assertEqual(F.rating([0.4999], []), F.AGAIN)
        self.assertEqual(F.rating([0.5], []), F.HARD)
        self.assertEqual(F.rating([0.7499], []), F.HARD)
        self.assertEqual(F.rating([0.75], []), F.GOOD)
        self.assertEqual(F.rating([1.0], [0.8]), F.EASY)


class HelperReturn(unittest.TestCase):
    def test_co_helpers_return_used(self):
        self.assertEqual(CO._pos_int(5, "x"), 5)
        self.assertEqual(CO._pow2(8, "x"), 8)
        self.assertEqual(CO._bits_str("101", "x"), "101")
        with self.assertRaises(ValueError):
            CO._pos_int(0, "x")
        with self.assertRaises(ValueError):
            CO._pos_int(True, "x")
        with self.assertRaises(ValueError):
            CO._pos_int(1.5, "x")
        with self.assertRaises(ValueError):
            CN._frac("bad", "x")

    def test_os_helpers_return_used(self):
        self.assertEqual(OS._pos_int(5, "x"), 5)
        self.assertEqual(OS._num(5), 5)
        self.assertEqual(OS._num(3.14159), 3.14159)

    def test_booth_default_bits(self):
        r = CO.booth(3, -3)  # 默认 bits=8
        self.assertEqual(r["product"], -9)
        self.assertEqual(len(r["trace"]), 9)  # 初始化 + 8 轮

    def test_validation_raises(self):
        with self.assertRaises(ValueError):
            OS.page_replace(3, [1], "BAD")
        with self.assertRaises(ValueError):
            OS.cpu_sched([{"name": "A", "arrive": 0, "burst": 1}], "BAD")
        with self.assertRaises(ValueError):
            OS.banker([1], [[1]], [])
        with self.assertRaises(ValueError):
            CO.booth(1, "x", 4)


class ModelExact(unittest.TestCase):
    def test_predicted_all_unseen(self):
        with tempfile.TemporaryDirectory() as d:
            from learnforge import cli
            root = Path(d)
            (root / "packs").mkdir(); (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["os"])
            data = Data(root)
            st = M.stats(data, "os")
            self.assertEqual(st["os"]["predicted_score"], 25.0)  # 全未学 prob 0.25 × 100

    def test_credit_exact(self):
        self.assertEqual(M.credit({"score": 0.8, "hints_used": 2}), 0.4)
        self.assertEqual(M.credit({"score": None, "correct": True}), 1.0)

    def test_days_to_exam(self):
        import os
        os.environ["LF_NOW"] = "2026-01-01T00:00"
        try:
            self.assertEqual(M._days_to_exam({"exam_date": "2026-01-11"}), 10)
            self.assertIsNone(M._days_to_exam({}))
        finally:
            os.environ.pop("LF_NOW", None)


class PipelineExact(unittest.TestCase):
    def test_norm_text(self):
        self.assertEqual(P._norm_text("ＡＢＣ 123！"), "abc123")
        self.assertEqual(P._norm_text("Hello, World!"), "helloworld")

    def test_mask_entities(self):
        self.assertEqual(P._mask_entities("进程A 和 进程B"), "ENT0 和 ENT1")

    def test_canon_cpu_sched(self):
        args = {"procs": [{"name": "A", "arrive": 0, "burst": 4}], "algo": "FCFS"}
        c = P._canon_args("os.cpu_sched", args)
        self.assertEqual(c["procs"], [{"arrive": 0, "burst": 4}])

    def test_fingerprint_deterministic(self):
        q = {"type": "choice", "stem": "题", "options": {"A": "甲"}}
        self.assertEqual(P.fingerprint_question(q)["exact_hash"],
                         P.fingerprint_question(dict(q))["exact_hash"])

    def test_tokens(self):
        t = P._tokens("银行家 Banker")
        self.assertIn("banker", t)
        self.assertIn("银行", t)


class StoreExact(unittest.TestCase):
    def test_jsonl_bad_line_number(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.jsonl"
            f.write_text('{"x":1}\n{bad}\n', encoding="utf-8")
            with self.assertRaises(S.LFError) as ctx:
                S.read_jsonl(f)
            self.assertIn("第 2 行", str(ctx.exception))

    def test_add_question_numbering(self):
        with tempfile.TemporaryDirectory() as d:
            from learnforge import cli
            root = Path(d)
            (root / "packs").mkdir(); (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["os"])
            data = Data(root)
            q1 = data.add_question({"pack": "os", "source": "real", "type": "judge",
                                    "concept": ["os.proc.state"], "stem": "x", "answer": True})
            q2 = data.add_question({"pack": "os", "source": "real", "type": "judge",
                                    "concept": ["os.proc.state"], "stem": "y", "answer": True})
            self.assertEqual(q1["id"], "os-real-0001")
            self.assertEqual(q2["id"], "os-real-0002")

    def test_guard_relative(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "holdout" / "data"
            root.mkdir(parents=True)
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            data = Data(root)
            self.assertTrue(data.p("bank", "x.jsonl"))  # 父目录名 holdout 不误拦


if __name__ == "__main__":
    unittest.main()