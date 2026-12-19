"""Stage 7 红队：30+ 安全/混沌对抗（沙箱逃逸、资源炸弹、holdout 零读取、并发/损坏、来源反作弊、Web XSS/穿越/412/413/SSE 泄漏）。"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import chunks, cli, diagnostics, provenance, sandbox, service, web  # noqa: E402
from learnforge.store import (  # noqa: E402
    Data, LFError, append_jsonl, atomic_write_text, read_jsonl, repair_jsonl,
)

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser")


def make_repo(tmp, packs=("german", "dip", "linux")):
    root = Path(tmp) / "data"
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "holdout").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    (root / "holdout" / "secret.jsonl").write_text(
        json.dumps({"id": "secret-1", "stem": "BLIND-STEM", "answer": "BLIND-ANSWER"}) + "\n",
        encoding="utf-8")
    return root, Data(root)


class PythonSandboxRedTeam(unittest.TestCase):
    def test_escape_attempts_blocked(self):
        attacks = [
            "import os", "import sys", "from os import system", "import subprocess",
            "__import__('os')", "eval('1+1')", "exec('x=1')", "compile('1','x','eval')",
            "open('/etc/passwd')", "getattr(1, 'real')", "setattr(1, 'x', 2)",
            "().__class__.__bases__[0].__subclasses__()", "().__class__.__mro__[1]",
            "(lambda: 0).__globals__", "__builtins__", "''.__class__.__code__",
            "f'{().__class__}'", "'{}'.format(1)", "import collections\ncollections.abc._sys",
            "import json\njson.decoder", "import re\nre._compiler", "class X: pass",
        ]
        for code in attacks:
            r = sandbox.run_python_check(code, [{"expr": "1", "expected": 1}])
            self.assertFalse(r["correct"], code)
            self.assertFalse(r["ok"], code)
            self.assertTrue(r["blocked_reason"] or r["error"], code)

    def test_resource_bombs_bounded(self):
        t0 = time.monotonic()
        r = sandbox.run_python_check("while True:\n    pass\n", [], timeout_s=0.3)
        self.assertEqual(r["blocked_reason"], "timeout")
        self.assertLess(time.monotonic() - t0, 4)
        r = sandbox.run_python_check("x = bytearray(500 * 1024 * 1024)\n", [], max_mem_mb=48)
        self.assertFalse(r["correct"])
        self.assertIn(r.get("blocked_reason"), ("memory_limit", "runner_crashed", None))
        r = sandbox.run_python_check("print('x' * 500000)\n", [], max_output_bytes=64)
        self.assertLessEqual(len(r["stdout"]), 64)
        self.assertTrue(r["output_truncated"])

    def test_positive_counterproof(self):
        r = sandbox.run_python_check(
            "import math\nfrom statistics import mean\n"
            "def f(xs):\n    return round(mean(xs) + math.sqrt(16), 2)\n",
            [{"fn": "f", "args": [[2, 4]], "expected": 7.0}])
        self.assertTrue(r["correct"], r)


class ShellSandboxRedTeam(unittest.TestCase):
    def test_escape_attempts_blocked(self):
        attacks = [
            "sed -n 1p f.txt", "awk '{print}' f.txt", "find .", "xargs id", "python -c 1",
            "sh -c id", "sort -o out f.txt", "grep -f pat f.txt", "grep --files-from=pat f.txt",
            "tail -f f.txt", "grep a f.txt > out", "grep a f.txt < f.txt",
            "grep a f.txt; id", "grep a f.txt && id", "grep a f.txt || id", "(cat f.txt)",
            "cat /etc/passwd", "cat ../../etc/passwd", "cat holdout/secret.jsonl",
            "cat /proc/self/environ", "cat ~/secret", "cat f.txt | sh",
            "echo `id`", "cat $(id)", "grep -r a .", "sort --compress-program=sh f.txt",
            "diff --from-file=f.txt", "grep a f.txt | sed s/a/b/",
        ]
        for cmd in attacks:
            r = sandbox.run_shell_check(cmd, {"f.txt": "a\n"}, "")
            self.assertFalse(r["correct"], cmd)
            self.assertFalse(r["ok"], cmd)
            self.assertTrue(r["blocked_reason"], cmd)

    def test_positive_counterproof(self):
        for cmd, fixtures, want in [
            ("grep -i error app.log | wc -l", {"app.log": "Error\nok\nerror\n"}, "2"),
            ("sort -rn n.txt | head -n 1", {"n.txt": "3\n10\n7\n"}, "10"),
            ("cut -d, -f2 d.csv", {"d.csv": "a,1\nb,2\n"}, "1\n2"),
        ]:
            r = sandbox.run_shell_check(cmd, fixtures, want)
            self.assertTrue(r["correct"], cmd)

    def test_fixture_path_traversal(self):
        for bad in ({"../x": "x"}, {"/etc/x": "x"}, {"holdout/x": "x"}, {"a/../../x": "x"}):
            r = sandbox.run_shell_check("cat x", bad, "")
            self.assertTrue(r["blocked_reason"])


class HoldoutAuditTests(unittest.TestCase):
    def test_full_chain_zero_holdout_reads(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            # 盲测原文哈希在全部操作前后必须不变
            hp = root / "holdout" / "secret.jsonl"
            before = hashlib.sha256(hp.read_bytes()).hexdigest()
            script = r'''
import sys, json, os
from pathlib import Path
sys.path.insert(0, sys.argv[1])
viol = []
def hook(event, args):
    if event == "open":
        try:
            p = args[0]
        except Exception:
            return
        if isinstance(p, str):
            parts = Path(p).parts
            if "holdout" in parts:
                viol.append(p)
sys.addaudithook(hook)
from learnforge.store import Data, read_jsonl, repair_jsonl, atomic_write_text
from learnforge import (diagnostics, provenance, chunks, service, notebooklm,
                        sandbox, migrate, web)
from learnforge.index_store import IndexStore
root = Path(sys.argv[2])
data = Data(root)
migrate.migrate(root, dry_run=False)
IndexStore(root).sync()
diagnostics.compute_trajectory(data, "german")
diagnostics.rubric_profile(data, "german")
diagnostics.evaluate_skills_from_ledger(data, "german")
provenance.audit_pack_provenance(data, "german")
chunks.list_chunks(data, "german")
chunks.review_chunks(data, "german", count=5)
service.briefing(data, "german")
service.diagnostics_tool(data, "german")
service.provenance_audit_tool(data, "german")
service.log_session(data, [{"q": "german-seed-0001", "given": {"blank": "den"}}],
                    idempotency_key="audit")
web.overview(data)
notebooklm.export_notebook_bundle(data, "german", root / "exports" / "nb")
sandbox.run_python_check("def f(x):\n    return x\n", [{"fn": "f", "args": [1], "expected": 1}])
sandbox.run_shell_check("cat a.txt", {"a.txt": "ok\n"}, "ok")
broken = root / "ledger" / "bad.jsonl"
broken.write_bytes(b'{"ok":1}\n\x00bad\n')
repair_jsonl(broken, dry_run=True)
# 允许读取已考汇总 ledger/holdout.jsonl
(root / "ledger" / "holdout.jsonl").write_text('{"q":"german-seed-0001","score":1}\n', encoding="utf-8")
read_jsonl(root / "ledger" / "holdout.jsonl")
print(json.dumps({"violations": viol}))
'''
            env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root),
                   "HOME": str(Path(d) / "home")}
            Path(env["HOME"]).mkdir(exist_ok=True)
            p = subprocess.run([sys.executable, "-B", "-c", script, str(SRC), str(root)],
                               capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            doc = json.loads(p.stdout.strip().splitlines()[-1])
            self.assertEqual(doc["violations"], [])
            self.assertEqual(hashlib.sha256(hp.read_bytes()).hexdigest(), before)

    def test_holdout_guard_direct(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            with self.assertRaises(LFError):
                read_jsonl(root / "holdout" / "secret.jsonl")
            with self.assertRaises(LFError):
                read_jsonl(root / "packs" / ".." / "holdout" / "secret.jsonl")
            self.assertEqual(read_jsonl(root / "ledger" / "holdout.jsonl"), [])


class ConcurrencyChaosTests(unittest.TestCase):
    WORKER = r'''
import sys, json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from learnforge.store import append_jsonl
p = Path(sys.argv[2])
for i in range(40):
    append_jsonl(p, {"who": sys.argv[3], "i": i})
'''

    def test_multiprocess_threads_corruption_and_idempotency(self):
        with tempfile.TemporaryDirectory() as d:
            root, _ = make_repo(d)
            target = root / "ledger" / "attempts.jsonl"
            procs = [subprocess.Popen(
                [sys.executable, "-B", "-c", self.WORKER, str(SRC), str(target), f"p{i}"],
                env={**os.environ, "PYTHONPATH": str(SRC)}, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True) for i in range(8)]
            errs = []

            def worker(i):
                try:
                    for k in range(40):
                        append_jsonl(target, {"who": f"t{i}", "i": k})
                except Exception as e:  # pragma: no cover
                    errs.append(e)

            ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for t in ts: t.start()
            for t in ts: t.join()
            for p in procs:
                _, e = p.communicate(timeout=120)
                self.assertEqual(p.returncode, 0, e)
            self.assertEqual(errs, [])
            lines = target.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 8 * 40 + 8 * 40)
            self.assertEqual(len([json.loads(x) for x in lines]), len(lines))

            # 同 Idempotency-Key 跨进程竞态
            idem_target = root / "ledger" / "errors.jsonl"
            procs = [subprocess.Popen(
                [sys.executable, "-B", "-c",
                 "import sys;sys.path.insert(0,sys.argv[1]);"
                 "from learnforge.store import append_jsonl;"
                 "append_jsonl(sys.argv[2], {'q':'german-seed-0001','cause':'concept'},"
                 "idempotency_key='race')",
                 str(SRC), str(idem_target)],
                env={**os.environ, "PYTHONPATH": str(SRC)}, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True) for _ in range(8)]
            for p in procs:
                _, e = p.communicate(timeout=60)
                self.assertEqual(p.returncode, 0, e)
            self.assertEqual(len(read_jsonl(idem_target)), 1)

            # 损坏 JSONL 修复与合法记录零丢失
            broken = root / "ledger" / "broken.jsonl"
            broken.write_bytes(b'{"a":1}\n{"b":2}\n\x00bad\n{"c":3}\n')
            rep = repair_jsonl(broken, dry_run=False)
            self.assertEqual(rep["valid_lines"], 3)
            self.assertEqual(rep["quarantine_count"], 1)
            self.assertEqual([x["a"] if "a" in x else x["b"] if "b" in x else x["c"]
                              for x in read_jsonl(broken)], [1, 2, 3])


class ProvenanceAntiCheatTests(unittest.TestCase):
    def test_pseudo_official_and_boolean_forgery(self):
        cases = [
            ({"source_type": "official", "raw_url": "https://udemy.com/course/x",
              "evidence_level": "high", "verified_original": False},
             "anecdotal"),
            ({"source_type": "official", "raw_url": "not-a-url",
              "verbatim_quote": "short", "retrieved_at": "nope",
              "evidence_level": "high", "verified_original": True}, "low"),
            ({"source_type": "search_summary", "evidence_level": "high"}, "low"),
            ({"source_type": "personal_note", "evidence_level": "high"}, "medium"),
        ]
        for base, expected in cases:
            e = {"title": "t", "summary": "s", "source": "x", "kind": "method",
                 "applicability": "通用", **base}
            r = provenance.enforce_evidence_policy(e)
            self.assertEqual(r["evidence_level"], expected, base)

    def test_local_quote_mismatch_and_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            root, _ = make_repo(d)
            sd = root / "packs" / "german" / "sources"
            sd.mkdir(parents=True, exist_ok=True)
            (sd / "n.md").write_text("真实原文只有这一行。", encoding="utf-8")
            e = {"title": "t", "summary": "s", "source": "x", "kind": "method",
                 "applicability": "通用", "source_type": "paper",
                 "evidence_level": "high", "raw_url": "sources/n.md",
                 "verbatim_quote": "这句话并不存在于源文件中的任何位置。", "retrieved_at": "2026-01-02",
                 "verified_original": True}
            r = provenance.enforce_evidence_policy(e, data_root=root, pack="german")
            self.assertFalse(r["verified_original"])
            self.assertIn("quote_mismatch", r["downgrade_reason"])
            e["raw_url"] = "sources/../../holdout/secret.jsonl"
            r = provenance.enforce_evidence_policy(e, data_root=root, pack="german")
            self.assertFalse(r["verified_original"])
            self.assertIn("path_traversal", r["downgrade_reason"])

    def test_conflict_graph_no_smoothing(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            from learnforge import human_skill
            for i, (title, counter) in enumerate([("观点甲", []), ("观点乙", ["反例 A"])]):
                human_skill.add_experience(data, "german", {
                    "kind": "method", "title": title, "summary": "支持 " + title,
                    "source": "src", "evidence_level": "high", "applicability": "A1",
                    "concepts": ["german.case"], "source_type": "official",
                    "raw_url": f"https://example.org/{i}",
                    "verbatim_quote": "这是一段足够长的官方原文摘录内容。",
                    "retrieved_at": "2026-01-02", "verified_original": True,
                    "counter_evidence": counter,
                    "applicability_conditions": ["书面语"]})
            a = provenance.audit_pack_provenance(data, "german")
            g = next(x for x in a["conflict_groups"] if x["concept"] == "german.case")
            self.assertGreaterEqual(len(g["supports"]), 2)
            self.assertTrue(g["conflict"])
            self.assertTrue(any(c["counter_evidence"] for c in g["counters"]))
            self.assertTrue(any(c["applicability_conditions"] for c in g["counters"]))


class WebRedTeamTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root, self.data = make_repo(self._tmp.name)
        # 注入恶意 stem / chunk 上下文，验证 DOM 只按文本渲染
        q = {"id": "german-gen-9999", "pack": "german", "concept": ["german.case"],
             "type": "choice", "score": 1, "stem": "<img src=x onerror=window.__xss=1>",
             "options": {"A": "x"}, "answer": "A", "source": "gen"}
        with (self.root / "bank" / "german.gen.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(q) + "\n")
        with (self.root / "packs" / "german" / "chunks.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"id": "xss-chunk", "sentence": "Der Hund bellt.",
                                "chunk": "Der Hund", "lang": "de", "article": "der",
                                "plural": "die Hunde", "concepts": ["german.article"],
                                "context_note": "<script>window.__xss=2</script>"}) + "\n")
        self.old_env = {k: os.environ.get(k) for k in ("LF_DATA", "HOME")}
        os.environ["LF_DATA"] = str(self.root)
        os.environ["HOME"] = str(Path(self._tmp.name) / "home")
        Path(os.environ["HOME"]).mkdir(exist_ok=True)
        self.srv = web.make_server(0)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def req(self, path, method="GET", data=None, headers=None, raw=None):
        body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
        r = urllib.request.Request(self.base + path, data=body, method=method,
                                   headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(r, timeout=15) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            try:
                return e.code, dict(e.headers), e.read()
            finally:
                e.close()

    def test_path_traversal_and_412_413(self):
        for path in ("/api/packs/..%2F..%2Fetc/diagnostics",
                     "/api/packs/%2e%2e%2f%2e%2e%2fetc/tiers"):
            s, _, _ = self.req(path)
            self.assertIn(s, (400, 404, 422))
        s, _, b = self.req("/api/packs/german/questions?concept=../holdout")
        self.assertEqual(s, 200)
        self.assertEqual(json.loads(b)["total"], 0)
        s, h, _ = self.req("/api/packs/german/tiers")
        s2, h2, _ = self.req("/api/packs/german/tiers/german.case", "PUT",
                             {"tier": "core"}, {"If-Match": '"deadbeef"'})
        self.assertEqual(s2, 412)
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(b"POST /api/sessions HTTP/1.1\r\nHost: x\r\n"
                         b"Content-Type: application/json\r\nContent-Length: 2097153\r\n\r\n")
            self.assertIn(b"413", sock.recv(4096).split(b"\r\n", 1)[0])
        finally:
            sock.close()

    def test_plaintext_api_key_never_used(self):
        marker = self.root / "learnforge.yaml"
        marker.write_text(marker.read_text(encoding="utf-8") +
                          "\nllm:\n  api_key: sk-abcdef1234567890\n", encoding="utf-8")
        s, _, b = self.req("/api/explain", "POST", {"mode": "teach:german.case", "text": "x"})
        self.assertNotIn("sk-abcdef1234567890", b.decode())
        cfg = web.llm_config(Data(self.root))
        self.assertNotIn("api_key", cfg)

    def test_sse_disconnect_fd_leak(self):
        def fds():
            fd_dir = "/proc/self/fd" if os.path.isdir("/proc/self/fd") else "/dev/fd"
            return len(os.listdir(fd_dir))
        before = fds()
        for _ in range(30):
            r = urllib.request.urlopen(self.base + "/api/events", timeout=10)
            r.readline()
            r.close()
        time.sleep(1)
        self.assertLessEqual(fds() - before, 8)

    def test_static_xss_and_no_external(self):
        js = (SRC / "learnforge" / "ui" / "workbench.js").read_text(encoding="utf-8")
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
                    "eval(", "new Function"):
            self.assertNotIn(bad, js)
        html = self.req("/workbench")[2].decode()
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)

    def test_browser_xss_does_not_execute(self):
        if not CHROMIUM:
            self.skipTest("无头 Chromium 不可用")
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("Playwright 不可用")
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True, executable_path=CHROMIUM,
                                  args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = b.new_page()
            page.goto(self.base + "/workbench", wait_until="load")
            page.select_option("#pack-select", "german")
            page.click("button[data-view='practice']")
            page.wait_for_timeout(1200)
            self.assertIsNone(page.evaluate("window.__xss || null"))
            self.assertEqual(page.locator("#question-list img").count(), 0)
            b.close()


if __name__ == "__main__":
    unittest.main()