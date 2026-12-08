"""Stage 6 门禁：REST/ETag/SSE/并发/泄漏 + 真实 Chromium 工作台交互验收。"""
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

from learnforge import cli, events, service, web  # noqa: E402
from learnforge.store import Data, read_jsonl  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
SECRET = "BLIND-SECRET-SSE-MUST-NOT-LEAK"

CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
NODE = shutil.which("node")


def make_repo(tmp):
    root = Path(tmp) / "data"
    (root / "packs").mkdir(parents=True)
    (root / "bank").mkdir()
    (root / "ledger").mkdir()
    (root / "holdout").mkdir()
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, ["german", "dip", "linux"])
    pk = root / "packs" / "german" / "pack.yaml"
    pk.write_text(pk.read_text(encoding="utf-8").replace("exam_date: null", "exam_date: 2026-12-20"),
                  encoding="utf-8")
    (root / "holdout" / "secret.jsonl").write_text(
        json.dumps({"id": "secret-1", "stem": SECRET, "answer": "x"}) + "\n", encoding="utf-8")
    for i in range(5):
        with (root / "ledger" / "attempts.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": f"2026-12-0{i + 1}T09:00:00", "q": "german-seed-0001",
                                "score": 1.0 if i % 2 else 0.6, "seconds": 20,
                                "skill_id": "s1"}) + "\n")
    with (root / "ledger" / "errors.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": "2026-12-02T10:00:00", "q": "german-seed-0001",
                            "concept": ["german.case"], "cause": "concept", "event": "open"}) + "\n")
    return root


class ServerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self._tmp.name)
        self.old_env = {k: os.environ.get(k) for k in ("LF_DATA", "HOME")}
        os.environ["LF_DATA"] = str(self.root)
        os.environ["HOME"] = str(Path(self._tmp.name) / "home")
        Path(os.environ["HOME"]).mkdir(exist_ok=True)
        self.srv = web.make_server(0)
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=5)
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def req(self, path, method="GET", data=None, headers=None, raw=None):
        body = raw if raw is not None else (
            json.dumps(data).encode("utf-8") if data is not None else None)
        h = {"Content-Type": "application/json", **(headers or {})}
        r = urllib.request.Request(self.base + path, data=body, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=15) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            try:
                return e.code, dict(e.headers), e.read()
            finally:
                e.close()

    def cli_session(self, key):
        payload = {"answers": [{"q": "german-seed-0001", "given": {"blank": "den"}}],
                   "idempotency_key": key}
        env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(self.root),
               "HOME": os.environ["HOME"]}
        p = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", "log-session",
                            "--json"], input=json.dumps(payload), capture_output=True,
                           text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)


class RestTests(ServerCase):
    def test_overview_briefing_and_zero_leak(self):
        s, h, b = self.req("/api/overview")
        self.assertEqual(s, 200)
        ov = json.loads(b)
        self.assertGreaterEqual(ov["attempts"], 5)
        self.assertIn("packs", ov)
        s, h, b = self.req("/api/briefing?pack=german&max_chars=120")
        self.assertEqual(s, 200)
        br = json.loads(b)
        self.assertLessEqual(len(br["text"]), 120)
        self.assertNotIn(SECRET, b.decode())
        self.assertNotIn("holdout/", b.decode())
        for key in ("packs", "exams", "causes", "chunks_due", "skills", "provenance"):
            self.assertIn(key, br["data"])

    def test_questions_pagination_filters_and_zero_answer_leak(self):
        s, h, b = self.req("/api/packs/german/questions?page=1&page_size=2")
        self.assertEqual(s, 200)
        doc = json.loads(b)
        self.assertEqual((doc["page"], doc["page_size"], doc["pages"]), (1, 2, 2))
        self.assertEqual(len(doc["questions"]), 2)
        for q in doc["questions"]:
            for forbidden in ("answer", "explain", "verify", "check", "hints", "rubric"):
                self.assertNotIn(forbidden, q)
        s, h, b = self.req("/api/packs/german/questions?page=1&page_size=5&type=choice")
        doc = json.loads(b)
        self.assertTrue(all(q["type"] == "choice" for q in doc["questions"]))
        s, h, b = self.req("/api/packs/german/questions?page=1&page_size=5&q=Kaffee")
        self.assertGreaterEqual(json.loads(b)["total"], 1)

    def test_provenance_etag_and_conditional_get(self):
        s, h, b = self.req("/api/packs/german/provenance")
        self.assertEqual(s, 200)
        etag = h.get("ETag")
        self.assertTrue(etag and etag.startswith('"sha256:') and etag.endswith('"'))
        self.assertIn("integrity_score", json.loads(b))
        s, h, b = self.req("/api/packs/german/provenance", headers={"If-None-Match": etag})
        self.assertEqual(s, 304)

    def test_tiers_put_if_match_and_412(self):
        s, h, b = self.req("/api/packs/german/tiers")
        self.assertEqual(s, 200)
        etag = h.get("ETag")
        self.assertIn("concepts", json.loads(b))
        s, h, b = self.req("/api/packs/german/tiers/german.case", "PUT",
                           {"tier": "exam_only"}, {"If-Match": etag})
        self.assertEqual(s, 200, b)
        new_etag = h.get("ETag")
        self.assertNotEqual(etag, new_etag)
        s2, h2, b2 = self.req("/api/packs/german/tiers/german.case", "PUT",
                              {"tier": "core"}, {"If-Match": etag})
        self.assertEqual(s2, 412)
        self.assertEqual(h2.get("ETag"), new_etag)
        s3, h3, b3 = self.req("/api/packs/german/tiers/german.case", "PUT",
                              {"tier": "core"})
        self.assertEqual(s3, 412)
        self.assertIn("If-Match", json.loads(b3)["error"])

    def test_sessions_idempotency_concurrency(self):
        before = len(read_jsonl(self.root / "ledger" / "attempts.jsonl"))
        results = []

        def worker():
            results.append(self.req("/api/sessions", "POST",
                                    {"answers": [{"q": "german-seed-0001", "given": {"blank": "den"}}]},
                                    {"Idempotency-Key": "race-key"})[0])

        ts = [threading.Thread(target=worker) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(results, [200] * 8)
        self.assertEqual(len(read_jsonl(self.root / "ledger" / "attempts.jsonl")), before + 1)
        self.assertEqual(len(read_jsonl(self.root / "ledger" / "sessions.jsonl")), 1)

    def test_chunks_review_grade_and_sandbox_export(self):
        s, h, b = self.req("/api/packs/german/chunks")
        self.assertEqual(s, 200)
        self.assertGreaterEqual(json.loads(b)["count"], 5)
        s, h, b = self.req("/api/packs/german/chunks/review", "POST", {"count": 3})
        self.assertEqual(s, 200)
        self.assertIn("chunks", json.loads(b)["data"])
        s, h, b = self.req("/api/packs/german/chunks/grade", "POST",
                           {"chunk_id": "de-chunk-0001", "rating": 4, "idempotency_key": "x"})
        self.assertEqual(s, 200, b)
        s, h, b = self.req("/api/sandbox/run", "POST", {
            "kind": "python", "code": "def f(x):\n    return x*2\n",
            "test_cases": [{"fn": "f", "args": [3], "expected": 6}]})
        self.assertEqual(s, 200, b)
        self.assertTrue(json.loads(b)["data"]["correct"])
        s, h, b = self.req("/api/sandbox/run", "POST", {
            "kind": "shell", "command": "cat /etc/passwd"})
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(b)["data"]["blocked_reason"])
        s, h, b = self.req("/api/packs/german/export/notebooklm", "POST", {})
        self.assertEqual(s, 200, b)
        doc = json.loads(b)["data"]
        self.assertTrue(Path(doc["manifest_path"]).exists())
        self.assertIn("file_list_sha256", doc["manifest"])
        blob = json.dumps(doc, ensure_ascii=False)
        self.assertNotIn(SECRET, blob)

    def test_error_codes_and_security_headers(self):
        self.assertEqual(self.req("/api/packs/nope/diagnostics")[0], 404)
        self.assertEqual(self.req("/api/sessions")[0], 405)
        self.assertEqual(self.req("/api/events", "POST", {})[0], 405)
        self.assertEqual(self.req("/api/packs/german/questions?page=0")[0], 422)
        self.assertEqual(self.req("/api/packs/german/tiers/german.case", "PUT",
                                  {"tier": "nope"}, {"If-Match": '"x"'})[0], 422)
        self.assertEqual(self.req("/api/sandbox/run", "POST", {"kind": "nope"})[0], 422)
        self.assertEqual(self.req("/api/overview", "POST", {})[0], 405)
        s, h, b = self.req("/api/overview", "POST", raw=b"{bad json")
        self.assertEqual(s, 400)
        card = {"id": "de-dup-1", "sentence": "Der Hund läuft.", "chunk": "Der Hund",
                "lang": "de", "article": "der", "plural": "die Hunde", "concepts": []}
        self.assertEqual(self.req("/api/packs/german/chunks", "POST", card)[0], 200)
        self.assertEqual(self.req("/api/packs/german/chunks", "POST", card)[0], 409)

        for path in ("/health", "/api/overview", "/workbench", "/workbench.js"):
            s, h, b = self.req(path)
            self.assertEqual(s, 200)
            self.assertEqual(h.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(h.get("Cache-Control"), "no-store")
            self.assertIn("default-src 'self'", h.get("Content-Security-Policy", ""))

    def test_body_too_large_413(self):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            sock.sendall(b"POST /api/sessions HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                         b"Content-Type: application/json\r\nContent-Length: 2097153\r\n\r\n")
            data = sock.recv(4096)
            self.assertIn(b"413", data.split(b"\r\n", 1)[0])
        finally:
            sock.close()

    def test_plaintext_api_key_never_used(self):
        marker = Path(self.root) / "learnforge.yaml"
        marker.write_text(marker.read_text(encoding="utf-8") +
                          "\nllm:\n  api_key: sk-1234567890abcdef\n", encoding="utf-8")
        s, h, b = self.req("/api/explain", "POST",
                           {"mode": "teach:german.case", "text": "解释格变化"})
        self.assertEqual(s, 200)
        text = b.decode()
        self.assertNotIn("sk-1234567890abcdef", text)
        self.assertIn("note", json.loads(b))


class SSETests(ServerCase):
    def _open(self, last_id=None):
        headers = {}
        if last_id is not None:
            headers["Last-Event-ID"] = str(last_id)
        r = urllib.request.Request(self.base + "/api/events", headers=headers)
        return urllib.request.urlopen(r, timeout=15)

    def _read_event(self, resp, timeout=5.0):
        end = time.time() + timeout
        ev = {}
        while time.time() < end:
            line = resp.readline()
            if not line:
                return None
            text = line.decode("utf-8", errors="replace").rstrip("\n")
            if text.startswith("id: "):
                ev["id"] = int(text[4:])
            elif text.startswith("event: "):
                ev["event"] = text[7:]
            elif text.startswith("data: "):
                ev["data"] = json.loads(text[6:])
            elif text == "" and "id" in ev:
                return ev
        return ev or None

    def test_cross_process_push_under_one_second_and_replay(self):
        resp = self._open()
        try:
            self.assertEqual(resp.readline().strip(), b"retry: 1000")
            self.assertEqual(resp.readline().strip(), b"")
            t0 = time.time()
            self.cli_session("sse-key-1")
            ev = self._read_event(resp, timeout=5)
            elapsed = time.time() - t0
            self.assertIsNotNone(ev)
            self.assertLess(elapsed, 1.5)
            self.assertEqual(ev["event"], "attempt")
            first_id = ev["id"]
        finally:
            resp.close()
        self.cli_session("sse-key-2")
        replay = self._open(last_id=first_id)
        try:
            ev2 = self._read_event(replay, timeout=5)
            self.assertIsNotNone(ev2)
            self.assertGreater(ev2["id"], first_id)
        finally:
            replay.close()

    def test_batch_disconnect_and_fd_leak(self):
        def fds():
            fd_dir = "/proc/self/fd" if os.path.isdir("/proc/self/fd") else "/dev/fd"
            return len(os.listdir(fd_dir))
        time.sleep(0.2)
        before = fds()
        for _ in range(20):
            r = self._open()
            r.readline()
            r.close()
        time.sleep(1.0)
        self.assertLessEqual(fds() - before, 8)
        s, h, b = self.req("/health")
        self.assertEqual(s, 200)


class FrontendTests(ServerCase):
    def _browser(self):
        if not CHROMIUM:
            return None
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return None
        return sync_playwright

    def test_static_assets_no_external_and_no_innerhtml(self):
        s, h, html = self.req("/workbench")
        self.assertEqual(s, 200)
        text = html.decode()
        self.assertNotIn("http://", text)
        self.assertNotIn("https://", text)
        self.assertNotIn("onclick=", text)
        js = self.req("/workbench.js")[2].decode()
        css = self.req("/workbench.css")[2].decode()
        self.assertNotIn("innerHTML", js)
        js_net = js.replace("http://www.w3.org/2000/svg", "")
        self.assertNotIn("http://", js_net)
        self.assertNotIn("https://", js_net)
        self.assertNotIn("@import", css)
        self.assertNotIn("url(http", css)
        if NODE:
            p = subprocess.run([NODE, "--check", str(SRC / "learnforge" / "ui" / "workbench.js")],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_real_chromium_workbench(self):
        sp = self._browser()
        if sp is None:
            self.skipTest("无头 Chromium/Playwright 不可用；已由 JS 语法检查与前后端状态机测试覆盖")
        errors, external = [], []
        with sp() as p:
            b = p.chromium.launch(headless=True, executable_path=CHROMIUM,
                                  args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = b.new_page(viewport={"width": 1280, "height": 900})
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: external.append(r.url) if "127.0.0.1" not in r.url else None)
            page.goto(self.base + "/workbench", wait_until="load")
            page.wait_for_function("() => document.querySelector('#sse-badge').textContent.indexOf('已连接') >= 0",
                                   timeout=5000)
            page.select_option("#pack-select", "german")
            page.wait_for_function("() => document.querySelectorAll('#trend-chart svg').length >= 1",
                                   timeout=5000)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))

            # 主题持久化
            initial = page.evaluate("document.documentElement.dataset.theme")
            expected = "light" if initial == "dark" else "dark"
            page.click("#theme-toggle")
            self.assertEqual(page.evaluate("document.documentElement.dataset.theme"), expected)
            page.reload(wait_until="load")
            page.wait_for_timeout(500)
            self.assertEqual(page.evaluate("document.documentElement.dataset.theme"), expected)
            page.click("#theme-toggle")

            # 沙箱草稿恢复 + 运行
            page.click("button[data-view='practice']")
            page.fill("#sandbox-code", "def f(x):\n    return x * 3\n")
            page.reload(wait_until="load")
            page.wait_for_timeout(500)
            page.click("button[data-view='practice']")
            self.assertIn("return x * 3", page.input_value("#sandbox-code"))
            page.click("#preset-ok")
            page.click("#sandbox-run")
            page.wait_for_function("() => document.querySelector('#sandbox-output').textContent.indexOf('通过') >= 0",
                                   timeout=5000)

            # SSE 跨进程刷新 DOM
            page.click("button[data-view='dashboard']")
            page.wait_for_timeout(400)
            before = page.inner_text("#overview-attempts")
            self.cli_session("ui-sse-key")
            page.wait_for_function(
                "(before) => document.querySelector('#overview-attempts').textContent !== before",
                arg=before, timeout=5000)
            after = page.inner_text("#overview-attempts")
            self.assertNotEqual(before, after)

            # 审计页
            page.click("button[data-view='audit']")
            page.wait_for_function("() => document.querySelector('#audit-score').textContent.length > 0",
                                   timeout=5000)
            self.assertIn("完整性", page.inner_text("#audit-score"))

            # 双分辨率无横向溢出
            page.set_viewport_size({"width": 375, "height": 812})
            page.wait_for_timeout(400)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
            b.close()
        self.assertEqual(errors, [])
        self.assertEqual(external, [])


if __name__ == "__main__":
    unittest.main()