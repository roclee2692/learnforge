"""Stage 4 门禁：Python/Shell 双层沙箱、逃逸与资源炸弹对抗、grade.py 端到端判分。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, grade as grading, sandbox, service, verifiers  # noqa: E402
from learnforge.store import Data  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"


def make_repo(tmp, packs=("linux", "dip")):
    root = Path(tmp) / "data"
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


class PythonSandboxPositiveTests(unittest.TestCase):
    def test_fifteen_positive_cases(self):
        code = r'''
import math, statistics, json, re
from collections import Counter
from functools import reduce, lru_cache
from decimal import Decimal
import heapq, bisect, itertools

def add(a, b=1):
    return a + b

@lru_cache(maxsize=None)
def fib(n):
    return n if n < 2 else fib(n-1) + fib(n-2)

def stats(xs):
    return {"mean": statistics.mean(xs), "max": max(xs)}

def show():
    print("hello-sandbox")
    return 7
'''
        cases = [
            {"fn": "add", "args": [2, 3], "expected": 5},
            {"fn": "add", "args": [2], "expected": 3},
            {"expr": "round(math.sqrt(2), 3)", "expected": 1.414},
            {"expr": "statistics.median([1,3,5])", "expected": 3},
            {"expr": "Counter('abac')['a']", "expected": 2},
            {"expr": "reduce(lambda x,y:x*y,[1,2,3,4])", "expected": 24},
            {"expr": "bool(re.fullmatch('a+','aaaa'))", "expected": True},
            {"expr": "json.loads(json.dumps({'a':1}))['a']", "expected": 1},
            {"expr": "float(Decimal('0.1')+Decimal('0.2'))", "expected": 0.3, "atol": 1e-9},
            {"expr": "heapq.heappop([3]) if False else 0", "expected": 0},
            {"expr": "bisect.bisect_left([1,3,5],3)", "expected": 1},
            {"expr": "list(itertools.accumulate([1,2,3]))", "expected": [1, 3, 6]},
            {"fn": "fib", "args": [10], "expected": 55},
            {"fn": "stats", "args": [[2, 4, 6]], "expected": {"mean": 4, "max": 6}},
            {"fn": "show", "expected": 7},
            {"expr": "add(1, b=9)", "expected": 10},
            {"expr": "0.1 + 0.2", "expected": 0.3, "atol": 1e-9},
        ]
        r = sandbox.run_python_check(code, cases)
        self.assertTrue(r["correct"], r)
        self.assertTrue(r["ok"])
        self.assertEqual(r["passed_cases"], 17)
        self.assertEqual(r["total_cases"], 17)
        self.assertIn("hello-sandbox", r["stdout"])
        self.assertIsNone(r["blocked_reason"])
        self.assertIsNone(r["error"])

    def test_partial_failures_reported(self):
        r = sandbox.run_python_check("def f(x):\n    return x + 1\n",
                                     [{"fn": "f", "args": [1], "expected": 2},
                                      {"fn": "f", "args": [1], "expected": 3}])
        self.assertFalse(r["correct"])
        self.assertTrue(r["ok"])
        self.assertEqual((r["passed_cases"], r["total_cases"]), (1, 2))
        self.assertFalse(r["results"][1]["passed"])

    def test_no_cases(self):
        r = sandbox.run_python_check("x = 1\n", [])
        self.assertFalse(r["correct"])
        self.assertEqual(r["total_cases"], 0)


class ShellSandboxPositiveTests(unittest.TestCase):
    def test_seventeen_positive_pipelines(self):
        checks = [
            ("grep -i error app.log | wc -l",
             {"app.log": "Error one\nok\nerror two\n"}, "2"),
            ("sort -rn nums.txt | head -n 2", {"nums.txt": "3\n10\n7\n"}, "10\n7"),
            ("sort -t, -k2 data.csv", {"data.csv": "a,3\nb,1\nc,2\n"}, "b,1\nc,2\na,3"),
            ("uniq -c words.txt", {"words.txt": "a\na\nb\n"},
             "   2 a\n   1 b" if sys.platform == "darwin" else "      2 a\n      1 b"),
            ("cut -d, -f2 data.csv", {"data.csv": "a,1\nb,2\n"}, "1\n2"),
            ("cat f.txt | tr -s ' '", {"f.txt": "a   b\n"}, "a b"),
            ("grep -c error app.log", {"app.log": "error\nerror\n"}, "2"),
            ("cat f.txt", {"f.txt": "hello\n"}, "hello"),
            ("nl -ba f.txt", {"f.txt": "a\nb\n"}, "     1\ta\n     2\tb"),
            ("paste a.txt b.txt", {"a.txt": "1\n2\n", "b.txt": "3\n4\n"}, "1\t3\n2\t4"),
            ("comm a.txt b.txt", {"a.txt": "a\nb\n", "b.txt": "b\nc\n"}, "a\n\t\tb\n\tc"),
            ("rev f.txt", {"f.txt": "abc\n"}, "cba"),
            ("fold -w 2 f.txt", {"f.txt": "abcd\n"}, "ab\ncd"),
            ("diff a.txt b.txt", {"a.txt": "a\n", "b.txt": "b\n"}, "1c1\n< a\n---\n> b"),
            ("head -n 2 f.txt", {"f.txt": "1\n2\n3\n"}, "1\n2"),
            ("tail -n 1 f.txt", {"f.txt": "1\n2\n3\n"}, "3"),
            ("wc -l f.txt", {"f.txt": "1\n2\n"}, "2 f.txt"),
            ("grep -v keep f.txt", {"f.txt": "keep\ndrop\n"}, "drop"),
            ("grep -n drop f.txt", {"f.txt": "keep\ndrop\n"}, "2:drop"),
            ("sort -u f.txt", {"f.txt": "b\na\nb\n"}, "a\nb"),
        ]
        for cmd, fixtures, want in checks:
            r = sandbox.run_shell_check(cmd, fixtures, want)
            self.assertTrue(r["correct"], f"{cmd} -> {r}")
            self.assertTrue(r["ok"], cmd)

    def test_wrong_output_and_strip_behavior(self):
        r = sandbox.run_shell_check("cat f.txt", {"f.txt": "x\n"}, "y")
        self.assertFalse(r["correct"])
        r2 = sandbox.run_shell_check("cat f.txt", {"f.txt": "x\n"}, "x\n", strip=False)
        self.assertTrue(r2["correct"])

    def test_fixture_list_form_and_nested_dirs(self):
        r = sandbox.run_shell_check("cat sub/a.txt", [{"path": "sub/a.txt", "content": "ok\n"}], "ok")
        self.assertTrue(r["correct"])


class PythonAdversarialTests(unittest.TestCase):
    def test_import_and_reflection_escapes_blocked(self):
        attacks = [
            "import os",
            "import sys",
            "from subprocess import Popen",
            "import pathlib",
            "eval('1+1')",
            "exec('x=1')",
            "compile('1','x','eval')",
            "open('/etc/passwd').read()",
            "__import__('os')",
            "getattr(1, 'real')",
            "setattr(1, 'x', 2)",
            "delattr(1, 'x')",
            "globals()",
            "locals()",
            "vars()",
            "().__class__.__bases__[0].__subclasses__()",
            "(lambda: 0).__globals__",
            "print.__self__",
            "''.__class__.__mro__",
            "f'{1+1}'",
            "'{}'.format(1)",
            "class X: pass",
            "import math\nmath.__loader__",
            "import collections\ncollections.abc._sys",
            "import statistics\nstatistics.sys",
            "import json\njson.decoder",
            "import re\nre._compiler",
            "x = 1 +",
        ]
        for code in attacks:
            r = sandbox.run_python_check(code, [{"expr": "1", "expected": 1}])
            self.assertFalse(r["correct"], code)
            self.assertFalse(r["ok"], code)
            self.assertTrue(r["blocked_reason"] is not None or r["error"] is not None, code)
            if code not in ("import collections\ncollections.abc._sys",
                            "import statistics\nstatistics.sys", "import json\njson.decoder",
                            "import re\nre._compiler", "x = 1 +"):
                self.assertTrue(str(r["blocked_reason"]).startswith("ast:"), code)

    def test_expression_case_is_also_statically_checked(self):
        r = sandbox.run_python_check("x = 1\n", [{"expr": "__import__('os').getcwd()",
                                                  "expected": "/"}])
        self.assertFalse(r["correct"])
        self.assertTrue(r["blocked_reason"].startswith("ast:"))

    def test_timeout_and_memory_and_output_bombs(self):
        t0 = __import__("time").monotonic()
        r = sandbox.run_python_check("while True:\n    pass\n", [], timeout_s=0.4)
        self.assertFalse(r["correct"])
        self.assertEqual(r["blocked_reason"], "timeout")
        self.assertLess(__import__("time").monotonic() - t0, 4)

        r = sandbox.run_python_check("x = bytearray(400 * 1024 * 1024)\n", [], max_mem_mb=64)
        self.assertFalse(r["correct"])
        self.assertIn(r["blocked_reason"], ("memory_limit", "runner_crashed"))
        self.assertIn("MemoryError", str(r.get("error", "")) + json.dumps(r["results"]))

        r = sandbox.run_python_check("print('x' * 200000)\n", [], max_output_bytes=100)
        self.assertLessEqual(len(r["stdout"]), 100)
        self.assertTrue(r["output_truncated"])

    def test_huge_code_and_bad_case_validation(self):
        r = sandbox.run_python_check("x = 1\n" * 20000, [])
        self.assertIsNotNone(r["blocked_reason"])
        r = sandbox.run_python_check("x=1\n", ["not-a-dict"])
        self.assertIsNotNone(r["blocked_reason"])
        r = sandbox.run_python_check("x=1\n", [{"args": [1], "expected": 1}])
        self.assertIsNotNone(r["blocked_reason"])

    def test_no_shell_true_in_source(self):
        src = (SRC / "learnforge" / "sandbox.py").read_text(encoding="utf-8")
        self.assertNotIn("shell=True", src)
        self.assertNotIn("os.system(", src)


class ShellAdversarialTests(unittest.TestCase):
    def test_eighteen_escape_attempts_blocked(self):
        fixtures = {"f.txt": "a\nb\n", "data.csv": "a,1\n"}
        attacks = [
            "sed -n '1p' f.txt",
            "awk '{print}' f.txt",
            "find .",
            "xargs echo",
            "python -c 'print(1)'",
            "sh -c id",
            "bash -c id",
            "perl -e 1",
            "sort -o out.txt f.txt",
            "grep -f patterns f.txt",
            "grep --files-from=patterns f.txt",
            "tail -f f.txt",
            "grep a f.txt > out.txt",
            "grep a f.txt < f.txt",
            "grep a f.txt; id",
            "grep a f.txt && id",
            "grep a f.txt || id",
            "(cat f.txt)",
            "cat /etc/passwd",
            "cat ../../etc/passwd",
            "cat holdout/secret.jsonl",
            "cat /proc/self/environ",
            "cat ~/secret",
            "cat f.txt | sh",
            "echo `id`",
            "cat $(id)",
            "grep -r a .",
            "sort --compress-program=sh f.txt",
            "diff --from-file=f.txt",
            "grep a f.txt | sed s/a/b/",
        ]
        for cmd in attacks:
            r = sandbox.run_shell_check(cmd, fixtures, "")
            self.assertFalse(r["correct"], cmd)
            self.assertFalse(r["ok"], cmd)
            self.assertTrue(r["blocked_reason"], cmd)

    def test_fixture_paths_cannot_escape(self):
        for bad in ({"../x": "x"}, {"/etc/x": "x"}, {"holdout/x": "x"}, {"a/../../x": "x"}):
            r = sandbox.run_shell_check("cat x", bad, "")
            self.assertFalse(r["ok"])
            self.assertTrue(r["blocked_reason"])

    def test_empty_and_non_string_commands(self):
        for bad in ("", "   ", None, 123):
            r = sandbox.run_shell_check(bad, {}, "")
            self.assertFalse(r["ok"])
            self.assertTrue(r["blocked_reason"])


class GradeIntegrationTests(unittest.TestCase):
    def _q(self, qid, pack, extra):
        q = {"id": qid, "pack": pack, "type": "sandbox", "score": 5, "stem": qid,
             "concept": [], "source": "real", **extra}
        return q

    def test_linux_and_dip_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d, ("linux", "dip"))
            linux_q = self._q("linux-real-0001", "linux", {
                "concept": ["linux.text.pipe"],
                "sandbox": {"kind": "shell",
                            "fixture_files": {"app.log": "Error one\nok\nerror two\n"},
                            "expected_stdout": "2"}})
            conv_code = ("def conv(image, kernel, r, c):\n"
                         "    s = 0\n"
                         "    for dy in range(-1, 2):\n"
                         "        for dx in range(-1, 2):\n"
                         "            s += image[r+dy][c+dx] * kernel[dy+1][dx+1]\n"
                         "    return s\n")
            dip_q = self._q("dip-real-0001", "dip", {
                "concept": ["dip.conv"],
                "sandbox": {"kind": "python", "test_cases": [
                    {"fn": "conv",
                     "args": [[[1, 2, 3], [4, 5, 6], [7, 8, 9]],
                              [[0, -1, 0], [-1, 5, -1], [0, -1, 0]], 1, 1],
                     "expected": 5}]}})
            hist_code = ("def hist(pixels, levels=8):\n"
                         "    n = len(pixels)\n"
                         "    hist = [0] * levels\n"
                         "    for p in pixels:\n"
                         "        hist[p] += 1\n"
                         "    out, run = [], 0\n"
                         "    for h in hist:\n"
                         "        run += h\n"
                         "        out.append(round((levels - 1) * run / n))\n"
                         "    return out\n")
            hist_q = self._q("dip-real-0002", "dip", {
                "concept": ["dip.hist"],
                "sandbox": {"kind": "python", "test_cases": [
                    {"fn": "hist", "args": [[0, 0, 0, 1, 2, 2, 3, 7]], "expected": [3, 4, 5, 6, 6, 6, 6, 7]}]}})
            for q in (linux_q, dip_q, hist_q):
                with (root / "bank" / "x.real.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps(q) + "\n")
            data = Data(root)
            self.assertTrue(grading.grade(data, linux_q, "grep -i error app.log | wc -l")["correct"])
            self.assertFalse(grading.grade(data, linux_q, "wc -l app.log")["correct"])
            self.assertTrue(grading.grade(data, dip_q, conv_code)["correct"])
            self.assertFalse(grading.grade(data, dip_q, "def conv(*a):\n    return 0\n")["correct"])
            self.assertTrue(grading.grade(data, hist_q, hist_code)["correct"])

            r = service.grade_answer(data, "linux-real-0001", "grep -i error app.log | wc -l")
            self.assertIn("sandbox", r["data"])
            self.assertTrue(r["data"]["correct"])

            env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root), "HOME": d}
            p = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", "grade",
                                "dip-real-0001", conv_code, "--json"],
                               capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            out = json.loads(p.stdout)
            self.assertTrue(out["correct"])

    def test_verifier_registry_names(self):
        self.assertIn("sandbox.check_python", verifiers.REGISTRY)
        self.assertIn("sandbox.check_shell", verifiers.REGISTRY)
        self.assertIs(verifiers.get("sandbox.check_python"), sandbox.run_python_check)


if __name__ == "__main__":
    unittest.main()