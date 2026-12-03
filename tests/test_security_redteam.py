"""安全红队攻防测试（≥12 向量）：先攻后防再复验，全部确定性拦截。

覆盖：符号链接逃逸、路径穿越、父目录误判、SQLite ATTACH/DETACH/PRAGMA/load_extension/递归 CTE DoS、
YAML 构造对象攻击、正则 ReDoS（子集爆炸）、盲测零读取、错因词表篡改、SQL 字面量注入、JSONL 注入。
"""
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import store as S, model as M, pipeline as P  # noqa: E402
from learnforge.verifiers import db_sql as SQL, compiler_algos as CP  # noqa: E402
from learnforge.store import Data, LFError  # noqa: E402
from learnforge import yamlcompat as yaml  # noqa: E402

_OPENED = []
_HOOK = [False]


def _audit(event, args):
    if _HOOK[0] and event == "open":
        _OPENED.append(str(args[0]))


sys.addaudithook(_audit)


def repo(tmp):
    from learnforge import cli
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, ["os"])
    return root, Data(root)


class PathSecurity(unittest.TestCase):
    def test_01_symlink_escape(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            (root / "holdout").mkdir()
            (root / "holdout" / "os.jsonl").write_text('{"id":"os-h-1","stem":"secret"}\n', encoding="utf-8")
            os.symlink(root / "holdout", root / "bank" / "link")
            with self.assertRaises(LFError):
                S.read_jsonl(data.p("bank", "link", "os.jsonl"))

    def test_02_path_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            (root / "holdout").mkdir()
            (root / "holdout" / "os.jsonl").write_text("{}\n", encoding="utf-8")
            with self.assertRaises(LFError):
                S.read_jsonl(data.p("bank", "..", "holdout", "os.jsonl"))

    def test_03_parent_dir_holdout_not_false_positive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "holdout" / "data"
            root.mkdir(parents=True)
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            data = Data(root)
            self.assertTrue(data.p("bank", "x.jsonl"))  # 合法路径不误拦


class SqlSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ds = Path(self.tmp.name) / "d.sql"
        self.ds.write_text("CREATE TABLE t(a INT); INSERT INTO t VALUES(1);", encoding="utf-8")
        self.addCleanup(self.tmp.cleanup)

    def test_04_attach_database(self):
        evil = Path(self.tmp.name) / "evil.db"
        r = SQL.run_sql(f"ATTACH DATABASE '{evil}' AS evil;", str(self.ds))
        self.assertIn("error", r)
        self.assertFalse(evil.exists())

    def test_05_detach(self):
        r = SQL.run_sql("DETACH DATABASE main;", str(self.ds))
        self.assertIn("error", r)

    def test_06_pragma_write(self):
        r = SQL.run_sql("PRAGMA writable_schema=ON;", str(self.ds))
        self.assertIn("error", r)

    def test_07_load_extension(self):
        r = SQL.run_sql("SELECT load_extension('/tmp/evil.so');", str(self.ds))
        self.assertIn("error", r)

    def test_08_recursive_cte_dos(self):
        t = time.time()
        r = SQL.run_sql("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT count(*) FROM c",
                        str(self.ds))
        self.assertIn("error", r)
        self.assertLess(time.time() - t, 10)  # 预算内中断，不挂起

    def test_09_sql_literal_injection(self):
        self.ds.write_text("CREATE TABLE t(a TEXT); INSERT INTO t VALUES('x;y'),('z');", encoding="utf-8")
        q = "SELECT a FROM t WHERE a='x;y'"
        self.assertTrue(SQL.grade_sql(q, q, [str(self.ds)])["correct"])


class YamlSecurity(unittest.TestCase):
    def _assert_no_code_exec(self, payload):
        from unittest import mock
        with mock.patch("os.system", side_effect=AssertionError("代码被执行")) as m:
            try:
                yaml.safe_load(payload)
            except yaml.YAMLError:
                pass  # PyYAML 拒绝构造对象
            # 回退解析器把标签当普通字符串，绝不执行代码
            m.assert_not_called()

    def test_10_python_object_apply(self):
        self._assert_no_code_exec("!!python/object/apply:os.system ['echo pwned']")

    def test_11_python_name(self):
        self._assert_no_code_exec("!!python/name:os.system ''")


class RegexSecurity(unittest.TestCase):
    def test_12_subset_explosion_redos(self):
        # (a|b)*a(a|b)^15 → 子集构造 2^15 状态，超过上限被拒
        rex = "(a|b)*a" + "(a|b)" * 15
        with self.assertRaises(ValueError):
            CP.regex_dfa(rex)

    def test_13_malformed_regex(self):
        for bad in ("(a", "a)", "*a", "a||b"):
            with self.assertRaises(ValueError):
                CP.regex_dfa(bad)


class HoldoutAndIntegrity(unittest.TestCase):
    def test_14_holdout_zero_read(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            (root / "holdout").mkdir()
            (root / "holdout" / "os.jsonl").write_text(
                '{"id":"os-h-1","type":"judge","concept":["os.proc.state"],"stem":"盲测","answer":true}\n', encoding="utf-8")
            P.reindex_holdout(data, "os")
            _OPENED.clear()
            _HOOK[0] = True
            try:
                P.check_duplicate(data, {"pack": "os", "type": "judge", "concept": ["os.proc.state"],
                                         "stem": "新题", "answer": True})
                P.generate_questions(data, "os", count=3, seed=1)
            finally:
                _HOOK[0] = False
            bad = [p for p in _OPENED if "holdout" in Path(p).parts]
            self.assertEqual(bad, [])

    def test_15_cause_vocab_fixed(self):
        from learnforge import service
        before = dict(M.CAUSES)
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            with self.assertRaises(LFError):
                service.tag_error(data, "os-seed-0001", "hacked", "篡改错因")
        self.assertEqual(M.CAUSES, before)
        self.assertEqual(set(M.CAUSES), {"concept", "confusion", "procedure", "reading", "calc", "time", "format"})

    def test_16_malformed_jsonl(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "bad.jsonl"
            f.write_text('{"x":1}\n{invalid}\n', encoding="utf-8")
            with self.assertRaises(LFError):
                S.read_jsonl(f)


if __name__ == "__main__":
    unittest.main()