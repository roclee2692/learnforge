"""v0.3 边界治理回归测试：每个用例对应一个在 v0.2 基线上真实失败（崩溃、算错或泄露）的缺陷。

运行：PYTHONPATH=src python3 -B -m unittest discover -s tests -v
缺陷清单与根因见 docs/CHANGELOG_AUDIT.md。
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import book, grade, model, store  # noqa: E402
from learnforge.verifiers import db_algos as db  # noqa: E402
from learnforge.verifiers import db_sql as sql  # noqa: E402
from learnforge.verifiers import os_algos as os_  # noqa: E402


def make_root(tmp, marker=True):
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    if marker:
        (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    return root


class OSParamValidation(unittest.TestCase):
    """非法参数必须抛 ValueError，而不是 IndexError / ZeroDivisionError / 死循环 / 错值。"""

    def test_page_replace_bad_frames(self):
        for bad in (0, -1, 2.5, True):
            with self.assertRaises(ValueError):
                os_.page_replace(bad, [1, 2, 3])

    def test_cpu_sched_bad_procs(self):
        with self.assertRaises(ValueError):  # 基线：ZeroDivisionError
            os_.cpu_sched([])
        with self.assertRaises(ValueError):  # 基线：min() 空序列崩溃
            os_.cpu_sched([{"name": "A", "arrive": 0, "burst": 0}])
        with self.assertRaises(ValueError):  # 基线：重名导致完成记账错乱后崩溃
            os_.cpu_sched([{"name": "A", "arrive": 0, "burst": 1},
                           {"name": "A", "arrive": 0, "burst": 2}])
        with self.assertRaises(ValueError):
            os_.cpu_sched([{"name": "A", "arrive": -1, "burst": 1}])
        with self.assertRaises(ValueError):
            os_.cpu_sched([{"name": "A", "arrive": 0, "burst": 1}], "NOPE")
        with self.assertRaises(ValueError):
            os_.cpu_sched([{"name": "A", "arrive": 0, "burst": 1}], "PRIO")

    def test_cpu_sched_bad_quantum(self):
        p = [{"name": "A", "arrive": 0, "burst": 3}]
        for bad in (0, -1, 1.5):
            with self.assertRaises(ValueError):
                os_.cpu_sched(p, "RR", quantum=bad)

    def test_banker_bad_matrices(self):
        with self.assertRaises(ValueError):  # 基线：need 为负仍判“安全”
            os_.banker([1], [[1]], [[2]])
        with self.assertRaises(ValueError):  # 基线：zip 静默截断，维度错也算出结果
            os_.banker([1, 2], [[1]], [[0]])
        with self.assertRaises(ValueError):  # 基线：IndexError
            os_.banker([1], [[1]], [[0]], request={"proc": 5, "vec": [1]})
        with self.assertRaises(ValueError):
            os_.banker([1], [[1]], [[0]], request={"proc": 0, "vec": [-1]})
        with self.assertRaises(ValueError):
            os_.banker([-1], [[1]], [[0]])
        with self.assertRaises(ValueError):
            os_.banker([1], [[1]], [[0]], names=["P0", "P1"])

    def test_disk_bad_direction(self):
        with self.assertRaises(ValueError):  # 基线：未知方向被静默当成 down
            os_.disk_sched(100, [50, 150], "SCAN", direction="left")
        with self.assertRaises(ValueError):
            os_.disk_sched(100, [50, 300], "SCAN", to_end=True, max_cyl=199)

    def test_addr_bad_args(self):
        with self.assertRaises(ValueError):  # 基线：ZeroDivisionError
            os_.addr_translate(0, {"0": 1}, 100)
        with self.assertRaises(ValueError):  # 基线：负地址被当成“缺页”
            os_.addr_translate(1024, {"0": 1}, -5)

    def test_eat_bad_rate(self):
        with self.assertRaises(ValueError):  # 基线：h=1.5 算出 70 的错值
            os_.eat(100, 1.5, 20)
        with self.assertRaises(ValueError):
            os_.eat(100, 0.8, 20, levels=0)

    def test_page_table_levels_bad(self):
        with self.assertRaises(ValueError):  # 基线：非 2 的幂算出错位宽
            os_.page_table_levels(32, 1000, 4)
        with self.assertRaises(ValueError):  # 基线：levels=-30
            os_.page_table_levels(32, 4, 8)
        with self.assertRaises(ValueError):
            os_.page_table_levels(8, 4096, 4)

    def test_inode_bad(self):
        with self.assertRaises(ValueError):  # 基线：k=0 静默算错
            os_.inode_max(4, 8, 10)
        with self.assertRaises(ValueError):  # 基线：ZeroDivisionError
            os_.inode_locate(10 ** 7, 4, 8, 10)
        with self.assertRaises(ValueError):  # 基线：负偏移返回负块号
            os_.inode_locate(-100, 1024, 4, 10)

    def test_bitmap_bad(self):
        with self.assertRaises(ValueError):  # 基线：col 越界静默算错块号
            os_.bitmap(16, row=1, col=20)
        with self.assertRaises(ValueError):  # 基线：TypeError
            os_.bitmap(16)
        with self.assertRaises(ValueError):  # 基线：block<base 算出 0 行
            os_.bitmap(16, block=0)
        with self.assertRaises(ValueError):
            os_.bitmap(16, block=5, row=1, col=1)


class DBBoundary(unittest.TestCase):
    def test_fds_malformed(self):
        with self.assertRaises(ValueError):  # 基线：unpack 崩溃信息不可读
            db.closure("A", "AB")
        with self.assertRaises(ValueError):  # 基线：空左部被静默接受
            db.keys("AB", "->A")
        with self.assertRaises(ValueError):
            db.closure("A", "A->")

    def test_serializable_garbage(self):
        for bad in ("", "hello world"):
            with self.assertRaises(ValueError):  # 基线：解析不到操作仍返回 serializable=True
                db.serializable(bad)

    def test_recovery_checkpoint_active_list(self):
        # 基线：只在检查点活跃列表里出现的 T1 被漏掉，不进 UNDO
        r = db.recovery(["<checkpoint T1,T2>", "<T2 commit>"])
        self.assertEqual(r["undo"], ["T1"])
        self.assertEqual(r["redo"], ["T2"])

    def test_recovery_abort_semantics(self):
        # 基线：检查点之前已中止（回滚完成）的 T1 被错误列入 UNDO
        r = db.recovery(["<T1 start>", "<T1 abort>", "<checkpoint>", "<T2 start>"])
        self.assertEqual(r["ignore"], ["T1"])
        self.assertEqual(r["undo"], ["T2"])
        # 检查点之后才 abort 的仍要 UNDO
        r = db.recovery(["<T1 start>", "<checkpoint>", "<T1 abort>"])
        self.assertEqual(r["undo"], ["T1"])

    def test_check_set_string_expected(self):
        # 基线：expected 字符串被按字符拆开，判分必错
        self.assertTrue(db.check_set("T1,T2", "T1,T2")["correct"])
        self.assertTrue(db.check_set(["T2", "T1"], "T1; T2")["correct"])
        self.assertFalse(db.check_set("T1", "T1,T2")["correct"])


class SQLParsing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ds = Path(self.tmp.name) / "d.sql"
        self.ds.write_text("CREATE TABLE t(a TEXT); INSERT INTO t VALUES('x;y'),('order by'),('z');",
                           encoding="utf-8")
        self.addCleanup(self.tmp.cleanup)

    def test_semicolon_in_literal(self):
        q = "SELECT a FROM t WHERE a='x;y'"
        r = sql.grade_sql(q, q, [str(self.ds)])  # 基线：参考答案执行失败 ValueError
        self.assertTrue(r["correct"])
        self.assertEqual(sql.run_sql("SELECT ';' FROM t", str(self.ds))["rows"], [(";",)] * 3)

    def test_order_by_in_literal_not_ordered(self):
        # 基线：字面量里的 order by 被当成顶层排序
        self.assertFalse(sql._has_top_order_by("SELECT a FROM t WHERE a='order by'"))
        self.assertTrue(sql._has_top_order_by("SELECT a FROM t ORDER BY a"))

    def test_order_by_in_comment_not_ordered(self):
        # 基线：注释里的 order by 触发按序比较，行多重集相同但顺序不同被误判
        ref = "SELECT a FROM t -- order by\n"
        given = "SELECT a FROM t ORDER BY a DESC"
        self.assertTrue(sql.grade_sql(given, ref, [str(self.ds)])["correct"])
        self.assertFalse(sql._has_top_order_by("SELECT a FROM t /* order by */"))

    def test_comment_only_tail_statement(self):
        r = sql.run_sql("SELECT a FROM t; -- done;", str(self.ds))
        self.assertEqual(len(r["rows"]), 3)

    def test_escaped_quote_literal(self):
        self.ds.write_text("CREATE TABLE t(a TEXT); INSERT INTO t VALUES('it''s;ok');", encoding="utf-8")
        q = "SELECT a FROM t WHERE a='it''s;ok'"
        self.assertTrue(sql.grade_sql(q, q, [str(self.ds)])["correct"])


class GradeNormalization(unittest.TestCase):
    def test_judge_string_answer(self):
        # 基线：answer="错" 被 bool() 成 True，答“错”反而判错
        q = {"id": "x", "type": "judge", "answer": "错"}
        self.assertTrue(grade.grade(None, q, "错")["correct"])
        self.assertFalse(grade.grade(None, q, "对")["correct"])
        q = {"id": "x", "type": "judge", "answer": "false"}
        self.assertTrue(grade.grade(None, q, "F")["correct"])

    def test_choice_list_answer(self):
        # 基线：answer=["A","C"] 时 str(list) 的括号引号混进比对串，永远判错
        q = {"id": "x", "type": "choice", "answer": ["A", "C"]}
        self.assertTrue(grade.grade(None, q, "AC")["correct"])
        self.assertTrue(grade.grade(None, q, "C,A")["correct"])
        self.assertFalse(grade.grade(None, q, "A")["correct"])

    def test_choice_chinese_decorations(self):
        # 基线：中文 isalpha() 为真，“答案A”里的汉字混进选项串
        q = {"id": "x", "type": "choice", "answer": "A"}
        self.assertTrue(grade.grade(None, q, "答案A")["correct"])
        self.assertTrue(grade.grade(None, q, "选 A")["correct"])
        self.assertFalse(grade.grade(None, q, "答案B")["correct"])

    def test_fill_empty_answer(self):
        with self.assertRaises(store.LFError):  # 基线：ZeroDivisionError
            grade.grade(None, {"id": "x", "type": "fill", "answer": []}, "x")


class BookRetrieval(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(self.tmp.name)
        (self.root / "packs" / "os" / "book").mkdir(parents=True)
        self.data = store.Data(self.root)
        self.addCleanup(self.tmp.cleanup)

    def _pages(self, texts):
        lines = [json.dumps({"pdf_page": i + 1, "page": i + 1, "text": t}, ensure_ascii=False)
                 for i, t in enumerate(texts)]
        (self.root / "packs" / "os" / "book" / "b.pages.jsonl").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")

    def test_snippet_case_insensitive(self):
        text = "前言略。" + "x" * 200 + " The Banker algorithm avoids deadlock. " + "y" * 200
        self._pages([text])
        hits = book.find(self.data, "os", "BANKER")
        # 基线：大小写不同定位失败，片段从页首开始
        self.assertIn("Banker", hits[0]["snippet"])

    def test_empty_pages_no_crash(self):
        self._pages(["", "   "])
        self.assertEqual(book.find(self.data, "os", "银行家"), [])
        self._pages(["", "银行家算法用于避免死锁，先判断安全性。"])
        self.assertTrue(book.find(self.data, "os", "银行家"))


class PathGuard(unittest.TestCase):
    def test_parent_named_holdout_not_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "holdout" / "mydata"
            root.mkdir(parents=True)
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            (root / "bank").mkdir()
            data = store.Data(root)  # 基线：这里就抛 LFError
            store.append_jsonl(data.p("bank", "os.real.jsonl"), {"id": "os-real-0001"})
            self.assertEqual(len(store.read_jsonl(data.p("bank", "os.real.jsonl"))), 1)

    def _repo_with_holdout(self, d):
        root = make_root(d)
        (root / "holdout").mkdir()
        (root / "holdout" / "os.jsonl").write_text('{"id":"os-h-1","stem":"secret"}\n', encoding="utf-8")
        return root, store.Data(root)

    def test_symlink_bypass_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._repo_with_holdout(d)
            os.symlink(root / "holdout", root / "bank" / "link")
            with self.assertRaises(store.LFError):  # 基线：经符号链接读到盲测原文
                store.read_jsonl(data.p("bank", "link", "os.jsonl"))
            os.symlink(root / "holdout" / "os.jsonl", root / "bank" / "f.jsonl")
            with self.assertRaises(store.LFError):
                store.read_jsonl(data.p("bank", "f.jsonl"))

    def test_dotdot_traversal_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._repo_with_holdout(d)
            with self.assertRaises(store.LFError):
                store.read_jsonl(data.p("bank", "..", "holdout", "os.jsonl"))
            with self.assertRaises(store.LFError):
                store.read_jsonl(data.p("bank", "../holdout/os.jsonl"))

    def test_direct_holdout_still_blocked_and_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._repo_with_holdout(d)
            with self.assertRaises(store.LFError):
                store.read_jsonl(data.p("holdout", "os.jsonl"))
            self.assertEqual(len(store.read_jsonl(root / "holdout" / "os.jsonl", allow_holdout=True)), 1)


class VerifyBeforeWrite(unittest.TestCase):
    def test_bad_calc_rejected_no_dirty_record(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d)
            from learnforge import cli
            cli.install_packs(root, ["os"])
            data = store.Data(root)
            bad = {"pack": "os", "source": "real", "concept": ["os.vm.replace"], "type": "calc",
                   "stem": "FIFO 缺页次数？", "answer": {"faults": 999},
                   "verify": {"fn": "os.page_replace",
                              "args": {"frames": 3, "refs": [1, 2, 3, 1], "algo": "FIFO"},
                              "pick": {"faults": "faults"}}}
            with self.assertRaises(store.LFError):  # 基线：先落盘后验算，脏记录残留
                data.add_question(dict(bad))
            bank_file = root / "bank" / "os.real.jsonl"
            self.assertFalse(bank_file.exists() and bank_file.read_text(encoding="utf-8").strip())

    def test_good_calc_still_saved(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d)
            from learnforge import cli
            cli.install_packs(root, ["os"])
            data = store.Data(root)
            good = {"pack": "os", "source": "real", "concept": ["os.vm.replace"], "type": "calc",
                    "stem": "FIFO 缺页次数？", "answer": {"faults": 3},
                    "verify": {"fn": "os.page_replace",
                               "args": {"frames": 3, "refs": [1, 2, 3, 1], "algo": "FIFO"},
                               "pick": {"faults": "faults"}}}
            q = data.add_question(good)
            self.assertIn(q["id"], data.bank())


class ModelStats(unittest.TestCase):
    def test_fixed_true_event_not_counted(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_root(d)
            from learnforge import cli
            cli.install_packs(root, ["os"])
            (root / "ledger").mkdir(exist_ok=True)
            (root / "ledger" / "attempts.jsonl").write_text("", encoding="utf-8")
            (root / "ledger" / "errors.jsonl").write_text(
                json.dumps({"t": "2026-01-01T10:00", "q": "os-seed-0001", "fixed": True}) + "\n",
                encoding="utf-8")
            data = store.Data(root)
            # 基线：fixed=True（无 event 键）的记录触发 KeyError: 'cause'
            self.assertEqual(model.stats(data, "os")["os"]["error_causes"], {})


if __name__ == "__main__":
    unittest.main()