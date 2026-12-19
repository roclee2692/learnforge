"""变异杀伤精确探针 IV：击杀 store/model/db_sql/book/db_algos/pipeline/cn/co/compiler 残余测试缺口。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import store as S, model as M, book as B, pipeline as P  # noqa: E402
from learnforge.verifiers import db_algos as DB, db_sql as SQL, cn_algos as CN, co_algos as CO  # noqa: E402
from learnforge.verifiers import compiler_algos as CP  # noqa: E402
from learnforge.store import Data  # noqa: E402


def repo(tmp, packs=("os",)):
    from learnforge import cli
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\ndefault_minutes: 60\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


class StoreGap2(unittest.TestCase):
    def test_guard_returns_path(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bank" / "x.jsonl"
            self.assertEqual(S._guard(p), p)
            self.assertEqual(S._guard(p, allow_holdout=True), p)

    def test_data_root_config(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "config.yaml"
            target = Path(d) / "mydata"
            cfg.write_text(f"data: {target}\n", encoding="utf-8")
            old = S.CONFIG
            S.CONFIG = cfg
            os.environ.pop("LF_DATA", None)
            old_cwd = os.getcwd()
            os.chdir(d)  # 无 marker 的目录
            try:
                self.assertEqual(S.data_root(), target.resolve())
            finally:
                os.chdir(old_cwd)
                S.CONFIG = old

    def test_data_root_marker_walk(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            sub = root / "a" / "b"
            sub.mkdir(parents=True)
            os.environ.pop("LF_DATA", None)
            old = os.getcwd()
            os.chdir(sub)
            try:
                self.assertEqual(S.data_root(), root.resolve())
            finally:
                os.chdir(old)

    def test_add_question_pack_from_concept(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            q = data.add_question({"source": "real", "type": "judge",
                                   "concept": ["os.proc.state"], "stem": "x", "answer": True})
            self.assertTrue(q["id"].startswith("os-real-"))

    def test_yaml_key_count_one(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.yaml"
            f.write_text("a: 1\na: 2\n", encoding="utf-8")
            S.set_yaml_key(f, "a", 9)
            txt = f.read_text(encoding="utf-8")
            self.assertIn("a: 9", txt)
            self.assertIn("a: 2", txt)  # count=1 只改第一处


class ModelGap2(unittest.TestCase):
    def test_today_default_minutes(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            r = M.today(data, None, "os")
            self.assertEqual(r["minutes"], 60)

    def test_mastery_acc_two_attempts(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            (root / "ledger").mkdir(exist_ok=True)
            lines = [json.dumps({"t": f"2026-01-0{i}T10:00", "q": "os-seed-0001", "mode": "quiz",
                                 "correct": True, "score": 1.0, "hints_used": 0}) for i in (1, 2)]
            (root / "ledger" / "attempts.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
            (root / "ledger" / "errors.jsonl").write_text("", encoding="utf-8")
            m = M.mastery(data)
            self.assertEqual(m["os.proc.state"]["acc"], 1.0)

    def test_mastery_acc_half_not_weak(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            (root / "ledger").mkdir(exist_ok=True)
            lines = [json.dumps({"t": "2026-01-01T10:00", "q": "os-seed-0001", "mode": "quiz",
                                 "correct": True, "score": 1.0, "hints_used": 0}),
                     json.dumps({"t": "2026-01-01T11:00", "q": "os-seed-0001", "mode": "quiz",
                                 "correct": False, "score": 0.0, "hints_used": 0})]
            (root / "ledger" / "attempts.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
            (root / "ledger" / "errors.jsonl").write_text("", encoding="utf-8")
            m = M.mastery(data)
            self.assertEqual(m["os.proc.state"]["acc"], 0.5)
            self.assertNotEqual(m["os.proc.state"]["status"], "weak")


class DbSqlGap2(unittest.TestCase):
    def test_run_sql_default_limit_30(self):
        with tempfile.TemporaryDirectory() as d:
            ds = Path(d) / "d.sql"
            ds.write_text("CREATE TABLE t(a INT); " +
                          "INSERT INTO t VALUES " + ",".join(f"({i})" for i in range(35)) + ";", encoding="utf-8")
            self.assertEqual(len(SQL.run_sql("SELECT a FROM t", str(ds))["rows"]), 30)

    def test_mask_leading_literal(self):
        self.assertEqual(SQL._mask("'abc'"), "     ")
        self.assertTrue(SQL._has_top_order_by("ORDER BY a"))

    def test_grade_sql_order_reason(self):
        with tempfile.TemporaryDirectory() as d:
            ds = Path(d) / "d.sql"
            ds.write_text("CREATE TABLE t(a INT); INSERT INTO t VALUES(1),(2);", encoding="utf-8")
            r = SQL.grade_sql("SELECT a FROM t ORDER BY a DESC", "SELECT a FROM t ORDER BY a", [str(ds)])
            self.assertFalse(r["correct"])
            self.assertIn("顺序", r["details"][0]["reason"])


class BookGap2(unittest.TestCase):
    def test_add_offset_page(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            md = Path(d) / "b.md"
            md.write_text("# 第一章\n\n银行家算法内容。\n", encoding="utf-8")
            B.add(data, "os", str(md), offset=0)
            toc = B.toc(data, "os")
            self.assertEqual(toc[0]["page"], 1)

    def test_find_exact_score(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            bd = root / "packs" / "os" / "book"; bd.mkdir(parents=True)
            (bd / "b.pages.jsonl").write_text(
                json.dumps({"pdf_page": 1, "page": 1, "text": "银行家算法用于避免死锁。"}) + "\n", encoding="utf-8")
            hits = B.find(data, "os", "银行家")
            self.assertGreater(hits[0]["score"], 0)
            self.assertEqual(hits[0]["score"], round(hits[0]["score"], 2))

    def test_add_heading_toc(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            md = Path(d) / "b.md"
            md.write_text("# 甲\n\n内容甲足够长。\n\n# 乙\n\n内容乙足够长。\n", encoding="utf-8")
            r = B.add(data, "os", str(md))
            self.assertEqual(r["toc_entries"], 2)


class DbAlgosGap2(unittest.TestCase):
    def test_min_cover_first_redundant(self):
        self.assertEqual(DB.canonical_cover("A->C; A->B; B->C")["cover"], ["A->B", "B->C"])

    def test_check_decomposition_valid(self):
        r = DB.check_decomposition("AB;AC", "ABC", "A->B; A->C", target="3NF")
        self.assertTrue(r["correct"])

    def test_check_nf_correct(self):
        self.assertTrue(DB.check_nf("BCNF", "AB", "A->B")["correct"])
        self.assertFalse(DB.check_nf("1NF", "AB", "A->B")["correct"])

    def test_check_decomposition_bcnf_no_preserve(self):
        r = DB.check_decomposition("AB;BC", "ABC", "A->B; B->C", target="BCNF", need_preserve=False)
        self.assertIsInstance(r["correct"], bool)


class PipelineGap2(unittest.TestCase):
    def test_co_generate_exact_stems(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("os", "db", "cn", "co", "compiler"))
            a = P.generate_questions(data, "co", count=6, seed=5)
            b = P.generate_questions(data, "co", count=6, seed=5)
            self.assertEqual([q["stem"] for q in a["generated"]], [q["stem"] for q in b["generated"]])
            self.assertEqual([q["answer"] for q in a["generated"]], [q["answer"] for q in b["generated"]])

    def test_cn_mask_fill_exact(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("os", "db", "cn"))
            a = P.generate_questions(data, "cn", count=8, seed=3, concepts=["cn.net.ip"])
            self.assertTrue(a["generated"])
            for q in a["generated"]:
                self.assertIn("掩码", q["stem"])


class CnCoGap(unittest.TestCase):
    def test_subnet_hostbit_trace(self):
        r = CN.subnet("192.168.1.77/24", 2)
        self.assertTrue(any("主机位非零" in t.get("note", "") for t in r["trace"]))
        r2 = CN.subnet("192.168.1.0/24", 2)
        self.assertFalse(any("主机位非零" in t.get("note", "") for t in r2["trace"]))

    def test_co_storage_words_one(self):
        r = CO.storage(mode="interleave", banks=4, cycle_ns=200, bus_ns=50, words=1, word_bits=32)
        self.assertEqual(r["time_ns"], 200)

    def test_compiler_start_param(self):
        ff = CP.first_follow({"A": ["a"], "S": ["A"]}, "S")
        self.assertEqual(ff["start"], "S")


if __name__ == "__main__":
    unittest.main()