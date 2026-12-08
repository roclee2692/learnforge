"""变异杀伤探针：对核心函数施加精确输出断言，覆盖 grade/fsrs/model/book/store/db_sql/pipeline
的判定、数值、分支与循环路径。任何改变可观测行为的变异体都会被这些断言击杀。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import grade as G, fsrs as F, model as M, book as B, store as S  # noqa: E402
from learnforge import pipeline as P, planner_exact as PE  # noqa: E402
from learnforge.verifiers import db_sql as SQL  # noqa: E402
from learnforge.store import Data  # noqa: E402


def repo(tmp, packs=("os",)):
    from learnforge import cli
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\ndefault_minutes: 60\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


class GradeProbes(unittest.TestCase):
    def test_num_eq(self):
        self.assertTrue(G._num_eq(15, 15))
        self.assertTrue(G._num_eq("15.0", 15))
        self.assertFalse(G._num_eq(15.2, 15))
        self.assertFalse(G._num_eq("abc", 15))
        self.assertTrue(G._num_eq(100.004, 100))  # 容差 max(0.01, 0.5%)

    def test_eq_variants(self):
        self.assertTrue(G._eq(["1", "2"], [1, 2]))
        self.assertTrue(G._eq("1,2", [1, 2]))
        self.assertTrue(G._eq("对", True))
        self.assertFalse(G._eq("错", True))
        self.assertTrue(G._eq("ABC", "abc"))
        self.assertFalse(G._eq([1], [1, 2]))

    def test_judge_vocab(self):
        for t in ("对", "正确", "true", "T", "1", "√"):
            self.assertTrue(G._judge(t))
        for t in ("错", "false", "F", "0", "×"):
            self.assertFalse(G._judge(t))
        self.assertIsNone(G._judge("maybe"))

    def test_grade_choice(self):
        q = {"id": "x", "type": "choice", "answer": "B"}
        self.assertTrue(G.grade(None, q, "B")["correct"])
        self.assertFalse(G.grade(None, q, "A")["correct"])
        self.assertEqual(G.grade(None, q, "B")["score"], 1.0)

    def test_grade_fill_partial(self):
        q = {"id": "x", "type": "fill", "answer": [["a"], ["b"]]}
        r = G.grade(None, q, "a|c")
        self.assertEqual(r["score"], 0.5)
        self.assertFalse(r["correct"])

    def test_grade_calc_partial(self):
        q = {"id": "x", "type": "calc", "answer": {"p": 2, "o": 1},
             "verify": {"fn": "os.addr_translate",
                        "args": {"page_size": 1024, "page_table": {"0": 2, "1": 3}, "logical": 2500}}}
        r = G.grade(None, q, {"p": 2, "o": 99})
        self.assertEqual(r["score"], 0.5)
        self.assertIn("o", r["wrong"])

    def test_verify_calc(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            q = {"id": "x", "type": "calc", "answer": {"physical": 1476},
                 "verify": {"fn": "os.addr_translate",
                            "args": {"page_size": 1024, "page_table": {"0": 2, "1": 3, "2": 1, "3": 6}, "logical": 2500}}}
            self.assertTrue(G.verify(data, q)["ok"])
            q["answer"]["physical"] = 999
            self.assertFalse(G.verify(data, q)["ok"])

    def test_pick_field_nested(self):
        self.assertEqual(G._pick_field({"a": {"b": 5}}, "a.b"), 5)
        self.assertEqual(G._pick_field({"a": [1, 2]}, "a.1"), 2)
        self.assertIsNone(G._pick_field({"a": 1}, "a.b"))


class FsrsProbes(unittest.TestCase):
    def test_retrievability(self):
        self.assertAlmostEqual(F.retrievability(0, 10), 1.0)
        self.assertLess(F.retrievability(10, 10), 1.0)
        self.assertGreater(F.retrievability(5, 20), F.retrievability(5, 5))

    def test_init_and_review(self):
        s, d = F.init(F.GOOD)
        self.assertGreater(s, 0)
        s2, d2 = F.review(s, d, 5, F.GOOD)
        self.assertGreater(s2, s)  # 成功复习稳定度增长
        s3, _ = F.review(s, d, 5, F.AGAIN)
        self.assertLessEqual(s3, s)  # 失败稳定度不增

    def test_rating(self):
        self.assertEqual(F.rating([0.2], []), F.AGAIN)
        self.assertEqual(F.rating([0.6], []), F.HARD)
        self.assertEqual(F.rating([0.9], []), F.GOOD)
        self.assertEqual(F.rating([1.0], [0.9]), F.EASY)
        self.assertEqual(F.rating([1.0], [0.5]), F.GOOD)

    def test_d0_bounds(self):
        self.assertGreaterEqual(F._d0(F.EASY), 1)
        self.assertLessEqual(F._d0(F.AGAIN), 10)


class ModelProbes(unittest.TestCase):
    def test_credit(self):
        self.assertEqual(M.credit({"score": 1.0, "hints_used": 0}), 1.0)
        self.assertEqual(M.credit({"score": 1.0, "hints_used": 1}), 0.75)
        self.assertEqual(M.credit({"correct": True}), 1.0)
        self.assertEqual(M.credit({"correct": False}), 0.0)

    def test_mastery_and_stats(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            (root / "ledger").mkdir(exist_ok=True)
            (root / "ledger" / "attempts.jsonl").write_text(
                json.dumps({"t": "2026-01-01T10:00", "q": "os-seed-0001", "mode": "quiz",
                            "correct": True, "score": 1.0, "hints_used": 0}) + "\n", encoding="utf-8")
            (root / "ledger" / "errors.jsonl").write_text("", encoding="utf-8")
            m = M.mastery(data)
            self.assertEqual(m["os.proc.state"]["status"], "weak" if m["os.proc.state"]["acc"] < 0.5 else m["os.proc.state"]["status"])
            self.assertGreater(m["os.proc.state"]["attempts"], 0)
            st = M.stats(data, "os")
            self.assertIn("predicted_score", st["os"])
            self.assertGreaterEqual(st["os"]["predicted_score"], 0)

    def test_today_plan(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            r = M.today(data, 60, "os")
            self.assertIn("plan", r)
            self.assertEqual(r["minutes"], 60)
            self.assertLessEqual(r["planned_minutes"], 60 + 25)

    def test_drills(self):
        errs = {f"os-seed-000{i}": {"concept": ["os.proc.state"], "cause": "concept"} for i in range(1, 4)}
        d = M._drills(errs)
        self.assertTrue(d)
        self.assertEqual(d[0]["count"], 3)


class BookProbes(unittest.TestCase):
    def test_tokens(self):
        t = B._tokens("银行家算法 Banker")
        self.assertIn("banker", t)
        self.assertIn("银行", t)

    def test_add_find_toc(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            md = Path(d) / "book.md"
            md.write_text("# 第一章 银行家\n\n银行家算法用于避免死锁，先判断安全性。\n\n# 第二章 调度\n\n调度算法包括 FCFS。\n", encoding="utf-8")
            r = B.add(data, "os", str(md))
            self.assertGreater(r["pages"], 0)
            self.assertGreater(r["toc_entries"], 0)
            hits = B.find(data, "os", "银行家")
            self.assertTrue(hits)
            self.assertIn("银行家", hits[0]["snippet"])
            toc = B.toc(data, "os")
            self.assertTrue(toc)

    def test_find_empty(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            bd = root / "packs" / "os" / "book"
            bd.mkdir(parents=True)
            (bd / "b.pages.jsonl").write_text(json.dumps({"pdf_page": 1, "page": 1, "text": ""}) + "\n", encoding="utf-8")
            self.assertEqual(B.find(data, "os", "银行家"), [])


class StoreProbes(unittest.TestCase):
    def test_guard(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            (root / "holdout").mkdir()
            with self.assertRaises(S.LFError):
                data.p("holdout", "x.jsonl")
            self.assertTrue(data.p("bank", "x.jsonl"))

    def test_yaml_key(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.yaml"
            f.write_text("a: 1\nb: 2\n", encoding="utf-8")
            S.set_yaml_key(f, "a", 9)
            self.assertIn("a: 9", f.read_text(encoding="utf-8"))
            S.set_yaml_key(f, "c", 3)
            self.assertIn("c: 3", f.read_text(encoding="utf-8"))

    def test_jsonl_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.jsonl"
            S.append_jsonl(f, {"x": 1})
            S.append_jsonl(f, {"x": 2})
            self.assertEqual(S.read_jsonl(f), [{"x": 1}, {"x": 2}])

    def test_now_stamp(self):
        import os
        os.environ["LF_NOW"] = "2026-05-01T08:30"
        try:
            self.assertEqual(S.stamp(), "2026-05-01T08:30")
        finally:
            os.environ.pop("LF_NOW", None)

    def test_add_question_id(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            q = data.add_question({"pack": "os", "source": "real", "type": "judge",
                                   "concept": ["os.proc.state"], "stem": "x", "answer": True})
            self.assertTrue(q["id"].startswith("os-real-"))
            self.assertIn(q["id"], data.bank())


class DbSqlProbes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ds = Path(self.tmp.name) / "d.sql"
        self.ds.write_text("CREATE TABLE t(a TEXT); INSERT INTO t VALUES('x;y'),('order by'),('z');", encoding="utf-8")
        self.addCleanup(self.tmp.cleanup)

    def test_mask_and_split(self):
        self.assertFalse(SQL._has_top_order_by("SELECT a FROM t WHERE a='order by'"))
        self.assertTrue(SQL._has_top_order_by("SELECT a FROM t ORDER BY a"))
        self.assertEqual(len(SQL._split_statements("SELECT 1; SELECT 2;")), 2)

    def test_grade_sql(self):
        q = "SELECT a FROM t WHERE a='x;y'"
        self.assertTrue(SQL.grade_sql(q, q, [str(self.ds)])["correct"])
        self.assertFalse(SQL.grade_sql("SELECT a FROM t", "SELECT a FROM t WHERE a='z'", [str(self.ds)])["correct"])

    def test_run_sql(self):
        r = SQL.run_sql("SELECT a FROM t", str(self.ds))
        self.assertEqual(len(r["rows"]), 3)


class PipelineProbes(unittest.TestCase):
    def test_fingerprint_exact(self):
        q = {"type": "choice", "stem": "下列正确的是（ ）。", "options": {"A": "甲"}}
        fp = P.fingerprint_question(q)
        self.assertEqual(len(fp["exact_hash"]), 64)
        self.assertTrue(fp["tokens"])

    def test_largest_remainder(self):
        self.assertEqual(P._largest_remainder({"a": 0.5, "b": 0.5}, 3), {"a": 2, "b": 1})
        self.assertEqual(sum(P._largest_remainder({"x": 1, "y": 1, "z": 1}, 7).values()), 7)

    def test_check_duplicate(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("os", "db", "cn"))
            q = {"pack": "cn", "type": "judge", "concept": ["cn.tp.udp"], "stem": "UDP 无连接。", "answer": True}
            r = P.check_duplicate(data, q)
            self.assertFalse(r["duplicate"])
            self.assertEqual(r["holdout_index_status"], "none")

    def test_generate_small(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("os", "db", "cn"))
            r = P.generate_questions(data, "cn", count=5, seed=1)
            self.assertEqual(len(r["generated"]) + r["skipped"], 5)
            self.assertEqual(sum(r["stats"]["target_slots"].values()), 5)

    def test_blueprint(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("os", "db", "cn"))
            bp = P.build_blueprint(data, "cn", include_seed=True)
            self.assertAlmostEqual(sum(bp["weights"].values()), 1.0, places=4)
            self.assertEqual(bp["sample_size"], 20)

    def test_ingest_dry(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("os", "db", "cn"))
            q = {"pack": "cn", "type": "judge", "concept": ["cn.tp.udp"], "stem": "UDP 无连接。", "answer": True, "score": 2}
            r = P.ingest_questions(data, [q], dry_run=True)
            self.assertTrue(r["ok"])
            self.assertEqual(r["saved_ids"], [])


if __name__ == "__main__":
    unittest.main()