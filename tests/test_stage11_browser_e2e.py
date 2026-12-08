"""Stage 11 门禁：真实 `lf serve` + 系统 Chromium 的四大业务流与四组合界面审计。

本测试不使用内存 WSGI/模拟 DOM：它启动独立 `python -m learnforge.cli serve` 进程，
用 Playwright 驱动容器内 Chromium 访问 `/workbench`，真实读取 REST/SSE/下载/剪贴板，
并在浅色/深色 × 1280×900/375×812 四组合下检查溢出、重叠、键盘焦点、无障碍名称、
CSP、XSS 不执行、console/pageerror 与外部请求零出现。SSE 旅程还会 SIGKILL 服务进程后
在同一端口重启，验证 EventSource 自动携带 Last-Event-ID 重连并继续接收增量事件。
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, notebooklm  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
SECRET = "STAGE11-BLIND-HOLDOUT-MUST-NEVER-LEAK"
XSS = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>'


def free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def count_lines(path):
    try:
        return sum(1 for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip())
    except OSError:
        return 0


def add_question(root, qid, pack, concept, difficulty, stem=None, typ="choice"):
    q = {"id": qid, "pack": pack, "concept": [concept], "type": typ, "score": 1,
         "stem": stem or qid, "options": {"A": "正确选项", "B": "错误选项"}, "answer": "A",
         "difficulty": {"est": difficulty}, "source": "stage11-fixture"}
    with (root / "bank" / f"{pack}.stage11.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(q, ensure_ascii=False) + "\n")


def add_attempt(root, qid, t, score=1.0, skill=None, rubric=None):
    rec = {"t": t, "q": qid, "score": score, "seconds": 20, "hints_used": 0}
    if skill:
        rec["skill_id"] = skill
    if rubric:
        rec["rubric_scores"] = rubric
    with (root / "ledger" / "attempts.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def add_error(root, qid, t, cause):
    with (root / "ledger" / "errors.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": t, "q": qid, "cause": cause, "event": "open"}) + "\n")


def make_repo(tmp):
    root = Path(tmp) / "data"
    root.mkdir()
    (root / "ledger").mkdir()
    (root / "holdout").mkdir()
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, ["german", "linux", "dip"])

    # 德语：fake_rise + 隐进步 + 过自信 + 4 维 rubric + winner/inconclusive 技能
    add_question(root, "german-tune-hard", "german", "german.case", 0.9)
    add_question(root, "german-tune-easy", "german", "german.shadowing", 0.2)
    add_question(root, "german-tune-verb", "german", "german.verb", 0.5)
    for i in range(120):
        add_attempt(root, "german-tune-hard", f"2026-01-{1 + i % 4:02d}T09:00:{i % 60:02d}", 0.0)
    add_attempt(root, "german-tune-easy", "2026-01-01T09:00:00", 0.0)
    add_attempt(root, "german-tune-hard", "2026-01-07T09:00:00", 0.5)
    for i in range(120):
        add_attempt(root, "german-tune-easy", f"2026-01-{7 + i % 4:02d}T09:00:{i % 60:02d}", 1.0)
    # 4 维 rubric 最近窗口
    rub = {"FC": 0.8, "LR": 0.55, "GRA": 0.7, "P": 0.65}
    for i in range(8):
        add_attempt(root, "german-tune-easy", f"2026-01-{1 + i:02d}T18:00:00", 0.9,
                    rubric=rub)
    # A/B：good 显著胜出；tiny 样本不足为 inconclusive
    for i in range(24):
        add_attempt(root, "german-tune-verb", f"2026-01-{1 + i % 10:02d}T12:00:00", 1.0, "good")
    for i in range(24):
        add_attempt(root, "german-tune-verb", f"2026-01-{1 + i % 10:02d}T12:30:00", 0.5, "baseline")
    for i in range(5):
        add_attempt(root, "german-tune-easy", f"2026-01-{1 + i:02d}T13:00:00", 1.0, "tiny")
    # 隐进步：前半硬缺口，后半执行失误
    for d in range(10):
        if d < 4:
            add_error(root, "german-tune-hard", f"2026-01-{d + 1:02d}T10:00:00", "concept")
            add_error(root, "german-tune-easy", f"2026-01-{d + 1:02d}T10:10:00", "confusion")
        else:
            add_error(root, "german-tune-hard", f"2026-01-{d + 1:02d}T10:00:00", "reading")
            add_error(root, "german-tune-easy", f"2026-01-{d + 1:02d}T10:10:00", "calc")
    # 盲测：预测高、实得 0 → overconfident
    (root / "ledger" / "holdout.jsonl").write_text(
        json.dumps({"q": "german-tune-hard", "score": 0.0}) + "\n", encoding="utf-8")
    # 独立盲测原文标记，页面/API 都不得出现
    (root / "holdout" / "stage11-secret.jsonl").write_text(
        json.dumps({"id": "blind-1", "stem": SECRET, "answer": "x"}) + "\n", encoding="utf-8")

    # Linux：fake_drop，用于切换学科验证坐标真实重绘
    add_question(root, "linux-tune-hard", "linux", "linux.pipe", 0.9)
    add_question(root, "linux-tune-easy", "linux", "linux.env", 0.2)
    add_attempt(root, "linux-tune-hard", "2026-01-01T09:00:00", 0.0)
    for i in range(120):
        add_attempt(root, "linux-tune-easy", f"2026-01-{1 + i % 4:02d}T09:00:{i % 60:02d}", 0.9)
    for i in range(120):
        add_attempt(root, "linux-tune-hard", f"2026-01-{7 + i % 4:02d}T09:00:{i % 60:02d}", 0.5)
    add_attempt(root, "linux-tune-easy", "2026-01-07T09:00:00", 0.0)

    # XSS 载荷进入题干 / 语块 / 经验标题与摘要（全部必须按文本渲染）
    add_question(root, "german-xss-0001", "german", "german.case", 0.5,
                 stem="XSS 题干：" + XSS, typ="choice")
    card = {"id": "de-xss-0001", "sentence": "XSS " + XSS + " 示例", "chunk": XSS,
            "lang": "de", "article": "der", "plural": "die XSS", "concepts": ["german.case"],
            "context_note": XSS, "source_ref": "exp-0001"}
    with (root / "packs" / "german" / "chunks.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(card, ensure_ascii=False) + "\n")

    exps = [
        {"id": "exp-9001", "kind": "resource", "evidence_level": "high", "media_type": "text",
         "stage": "raw", "uri": "https://www.udemy.com/course/german-magic?utm_source=x",
         "title": "限时优惠德语速成 " + XSS,
         "summary": "扫码加微信领取优惠券，购买链接见下。 " + XSS,
         "source": "商业课程软文", "applicability": "营销样本",
         "concepts": ["german.case"], "tags": ["ad"], "created": "2026-01-01T00:00",
         "source_type": "official", "raw_url": "https://www.udemy.com/course/german-magic?utm_source=x",
         "verbatim_quote": "限时优惠扫码加微信领取优惠券购买链接", "retrieved_at": "2026-01-01T00:00:00",
         "verified_original": True},
        {"id": "exp-9002", "kind": "method", "evidence_level": "medium", "media_type": "text",
         "stage": "raw", "uri": "https://example.edu/german-input",
         "title": "反证：可理解输入需要门槛", "summary": "纯背景听力对零基础几乎无效。",
         "source": "教学研究笔记", "applicability": "输入法边界",
         "concepts": ["german.case"], "tags": ["counter"], "created": "2026-01-01T00:00",
         "source_type": "community_consensus", "raw_url": "https://example.edu/german-input",
         "verbatim_quote": "", "retrieved_at": "2026-01-01T00:00:00",
         "verified_original": False,
         "counter_evidence": ["零基础背景听力无显著收益"],
         "applicability_conditions": ["至少 90% 可理解输入"]},
        {"id": "exp-9003", "kind": "tip", "evidence_level": "high", "media_type": "text",
         "stage": "raw", "uri": "", "title": "本地经验 " + XSS,
         "summary": "摘要也应安全渲染。 " + XSS, "source": "本地", "applicability": "通用",
         "concepts": ["german.case"], "tags": ["xss"], "created": "2026-01-01T00:00",
         "source_type": "personal_note", "verified_original": True},
    ]
    with (root / "packs" / "german" / "experiences.jsonl").open("a", encoding="utf-8") as f:
        for e in exps:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return root


class Stage11BrowserE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not CHROMIUM:
            raise unittest.SkipTest("未找到系统 Chromium，无法执行真实浏览器 E2E")
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("Playwright 未安装，无法执行真实浏览器 E2E")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = make_repo(self._tmp.name)
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        self.proc = None
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.old_env = {k: os.environ.get(k) for k in ("LF_DATA", "HOME")}
        os.environ["LF_DATA"] = str(self.root)
        os.environ["HOME"] = str(self.home)
        self.start_server()

    def tearDown(self):
        self.stop_server()
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def start_server(self):
        env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(self.root),
               "HOME": str(self.home), "PYTHONHASHSEED": "0"}
        self.proc = subprocess.Popen(
            [sys.executable, "-B", "-m", "learnforge.cli", "serve", "--port", str(self.port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        end = time.time() + 15
        while time.time() < end:
            try:
                with urllib.request.urlopen(self.base + "/health", timeout=1) as r:
                    if r.status == 200:
                        return
            except Exception:
                time.sleep(0.08)
        self.fail(f"lf serve 未在 15s 内就绪（port={self.port}）")

    def stop_server(self):
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=5)
            except Exception:
                pass
            self.proc = None

    def req(self, path, method="GET", payload=None, headers=None):
        data = json.dumps(payload).encode() if payload is not None else None
        h = {"Content-Type": "application/json", **(headers or {})}
        r = urllib.request.Request(self.base + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=15) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            try:
                return e.code, dict(e.headers), e.read()
            finally:
                e.close()

    def cli(self, args, payload=None, timeout=30):
        env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(self.root),
               "HOME": str(self.home), "PYTHONHASHSEED": "0"}
        p = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", *args],
                           input=json.dumps(payload) if payload is not None else None,
                           capture_output=True, text=True, env=env, timeout=timeout)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip().startswith("{") else p.stdout

    def test_11_four_journeys_and_visual_matrix(self):
        from playwright.sync_api import sync_playwright

        console_errors, page_errors, external, sse_headers = [], [], [], []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=CHROMIUM,
                                         args=["--no-sandbox", "--disable-dev-shm-usage"])
            context = browser.new_context(viewport={"width": 1280, "height": 900},
                                          accept_downloads=True)
            try:
                context.grant_permissions(["clipboard-read", "clipboard-write"], origin=self.base)
            except Exception:
                pass
            page = context.new_page()

            def on_console(m):
                if m.type == "error":
                    console_errors.append(m.text)

            def on_request(r):
                if r.url.startswith("http") and "127.0.0.1" not in r.url:
                    external.append(r.url)
                if "/api/events" in r.url:
                    sse_headers.append({k.lower(): v for k, v in dict(r.headers).items()})

            page.on("console", on_console)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("request", on_request)

            page.goto(self.base + "/workbench", wait_until="load")
            page.wait_for_function("() => document.querySelector('#sse-badge').textContent.indexOf('已连接') >= 0",
                                   timeout=8000)
            page.select_option("#pack-select", "german")
            page.wait_for_function("() => document.querySelectorAll('#trend-chart svg').length >= 1",
                                   timeout=8000)
            page.wait_for_timeout(300)

            # ---------------- 旅程 A：体检 / 简报 / 双向悖论 / 校准 / 导出 / 复制
            self.assertIn("虚高", page.inner_text("#simpson-banner"))
            self.assertIn("隐进步", page.inner_text("#convergence"))
            rubric_text = page.inner_text("#rubric-chart")
            for dim in ("FC", "LR", "GRA", "P"):
                self.assertIn(dim, rubric_text)
            cal_text = page.inner_text("#calibration-chart")
            self.assertIn("过自信", cal_text)
            self.assertIn("预测", cal_text)
            # SVG 实际图形：非零尺寸、无 NaN/Infinity
            dims = page.evaluate("""() => {
              const s = document.querySelector('#trend-chart svg');
              const r = s.getBoundingClientRect();
              const bad = [...s.querySelectorAll('*')].filter(n =>
                [...n.attributes].some(a => /NaN|Infinity/.test(a.value))).length;
              return [r.width, r.height, bad];
            }""")
            self.assertGreater(dims[0], 200)
            self.assertGreater(dims[1], 80)
            self.assertEqual(dims[2], 0)
            self.assertGreaterEqual(page.locator("#rubric-chart svg rect.bar").count(), 4)
            # 时间窗切换：真实重绘坐标
            before_points = page.get_attribute("#trend-chart polyline.line-median", "points")
            page.select_option("#window-select", "7")
            page.wait_for_function(
                "(old) => document.querySelector('#trend-chart polyline.line-median') && "
                "document.querySelector('#trend-chart polyline.line-median').getAttribute('points') !== old",
                arg=before_points, timeout=8000)
            after_points = page.get_attribute("#trend-chart polyline.line-median", "points")
            self.assertNotEqual(before_points, after_points)
            # 切换学科：方向与坐标都真实变化
            page.select_option("#pack-select", "linux")
            page.wait_for_function(
                "() => document.querySelector('#simpson-banner').textContent.indexOf('表面下滑') >= 0",
                timeout=8000)
            linux_points = page.get_attribute("#trend-chart polyline.line-median", "points")
            self.assertNotEqual(after_points, linux_points)
            page.select_option("#pack-select", "german")
            page.wait_for_function(
                "() => document.querySelector('#simpson-banner').textContent.indexOf('虚高') >= 0",
                timeout=8000)
            page.wait_for_timeout(300)
            # 导出 JSON / CSV 均为真实非空文件
            with page.expect_download(timeout=8000) as dl:
                page.click("#dashboard-export-json")
            js_path = dl.value.path()
            js_doc = json.loads(Path(js_path).read_text(encoding="utf-8"))
            self.assertTrue(js_doc.get("data", {}).get("trajectory", {}).get("days"))
            with page.expect_download(timeout=8000) as dl2:
                page.click("#dashboard-export-csv")
            csv_lines = Path(dl2.value.path()).read_text(encoding="utf-8").splitlines()
            self.assertGreater(len(csv_lines), 2)
            self.assertTrue(csv_lines[0].startswith("date,attempts"))
            # 复制简报：长度 ≤300，且不含盲测原文
            brief = page.inner_text("#briefing-text")
            self.assertLessEqual(len(brief), 300)
            self.assertNotIn(SECRET, brief)
            page.click("#copy-briefing")
            page.wait_for_timeout(300)
            try:
                clip = page.evaluate("navigator.clipboard.readText()")
            except Exception:
                clip = None
            self.assertIsNotNone(clip, "无法读取剪贴板（Chromium 剪贴板权限失败）")
            self.assertEqual(clip, brief)
            self.assertNotIn(SECRET, page.content())

            # ---------------- 旅程 B：分页脱敏 / 草稿恢复 / 双击幂等 / 语块 / 沙箱
            page.click("button[data-view='practice']")
            page.wait_for_function("() => document.querySelectorAll('#question-list .q-card').length > 0",
                                   timeout=8000)
            # 网络返回绝不含答案字段
            with page.expect_response(lambda r: "/questions?" in r.url and r.status == 200) as resp_info:
                page.fill("#question-search", "german")
                page.click("#question-search-btn")
            qdoc = resp_info.value.json()
            for q in qdoc["questions"]:
                for forbidden in ("answer", "explain", "verify", "check", "hints", "rubric"):
                    self.assertNotIn(forbidden, q)
            # 取第一张选择题，作答后真实 reload，确认 localStorage 草稿精准恢复
            card = page.locator("#question-list .q-card:has(input[type=radio])").first
            qid = card.get_attribute("data-qid")
            radio = card.locator("input[type=radio]").first
            value = radio.get_attribute("value")
            radio.check()
            page.wait_for_timeout(250)
            page.reload(wait_until="load")
            page.wait_for_function("() => document.querySelector('#sse-badge').textContent.indexOf('已连接') >= 0",
                                   timeout=8000)
            page.click("button[data-view='practice']")
            page.wait_for_function("(qid) => !!document.querySelector('.q-card[data-qid=\"' + qid + '\"]')",
                                   arg=qid, timeout=8000)
            restored = page.evaluate(
                """(x) => {
                  const c = document.querySelector('.q-card[data-qid="' + x.qid + '"]');
                  const r = c && c.querySelector('input[type=radio][value="' + x.value + '"]');
                  return !!(r && r.checked);
                }""", {"qid": qid, "value": value})
            self.assertTrue(restored, "页面刷新后草稿未恢复")
            # 双击交卷：请求键保持一致且仅落盘 1 条 attempt / 1 条 session
            attempts_before = count_lines(self.root / "ledger" / "attempts.jsonl")
            sessions_before = count_lines(self.root / "ledger" / "sessions.jsonl")
            keys = []
            page.on("request", lambda r: keys.append(r.headers.get("idempotency-key"))
                    if "/api/sessions" in r.url and r.method == "POST" else None)
            page.dblclick("#submit-answers")
            page.wait_for_function("() => document.querySelector('#session-output').textContent.indexOf('分') >= 0",
                                   timeout=8000)
            page.wait_for_timeout(300)
            self.assertEqual(count_lines(self.root / "ledger" / "attempts.jsonl"), attempts_before + 1)
            self.assertEqual(count_lines(self.root / "ledger" / "sessions.jsonl"), sessions_before + 1)
            self.assertTrue(keys)
            self.assertEqual(len(set(keys)), 1, f"双击产生了不同 Idempotency-Key: {keys}")
            # FSRS 语块评分真实落盘
            reviews_before = count_lines(self.root / "ledger" / "chunk_reviews.jsonl")
            first_chunk = page.locator("#chunk-list .chunk-card").first
            self.assertGreater(first_chunk.count(), 0)
            first_chunk.get_by_role("button", name="评分 3").click()
            page.wait_for_timeout(500)
            self.assertEqual(count_lines(self.root / "ledger" / "chunk_reviews.jsonl"),
                             reviews_before + 1)
            # Shell 合法预设通过；Python __subclasses__ 攻击被拦截
            page.select_option("#sandbox-kind", "shell")
            page.click("#preset-ok")
            page.click("#sandbox-run")
            page.wait_for_function("() => document.querySelector('#sandbox-output').textContent.indexOf('通过') >= 0",
                                   timeout=8000)
            page.select_option("#sandbox-kind", "python")
            page.fill("#sandbox-code", "().__class__.__base__.__subclasses__()")
            page.click("#sandbox-run")
            page.wait_for_function(
                "() => document.querySelector('#sandbox-output').textContent.indexOf('拦截') >= 0",
                timeout=8000)

            # ---------------- 旅程 C：来源降级/反证 / A-B CI / 真实 412 / NotebookLM
            page.click("button[data-view='audit']")
            page.wait_for_function("() => document.querySelector('#audit-score').textContent.indexOf('完整性') >= 0",
                                   timeout=8000)
            audit_text = page.inner_text("#audit-downgrades")
            self.assertIn("降级原因", audit_text)
            self.assertIn("anecdotal", audit_text)
            self.assertIn("反证", page.inner_text("#conflict-groups"))
            self.assertGreaterEqual(page.locator("#conflict-groups .split .side").count(), 2)
            page.wait_for_function("() => document.querySelectorAll('#ab-chart svg .err').length >= 1",
                                   timeout=8000)
            ab_text = page.inner_text("#ab-list")
            self.assertIn("winner", ab_text)
            self.assertIn("inconclusive", ab_text)
            self.assertGreaterEqual(page.locator("#ab-chart svg circle").count(), 2)
            # 真实 412：后台先用旧 ETag 改一次，再让页面用已过期 ETag 保存
            s, h, b = self.req("/api/packs/german/tiers")
            self.assertEqual(s, 200)
            stale_etag = h.get("ETag")
            s, h2, b2 = self.req("/api/packs/german/tiers/german.case", "PUT",
                                 {"tier": "exam_only"}, {"If-Match": stale_etag})
            self.assertEqual(s, 200, b2)
            page.select_option("#tier-concept", "german.case")
            page.wait_for_timeout(200)
            page.click("#tier-save")
            page.wait_for_function("() => document.querySelector('#tier-status').textContent.indexOf('412') >= 0",
                                   timeout=8000)
            self.assertIn("已刷新 ETag", page.inner_text("#tier-status"))
            page.click("#tier-save")
            page.wait_for_function("() => document.querySelector('#tier-status').textContent.indexOf('已保存') >= 0",
                                   timeout=8000)
            # NotebookLM 一键导出 + manifest 校验预览
            page.click("#export-btn")
            page.wait_for_function(
                "() => document.querySelector('#export-preview').textContent.indexOf('manifest_sha256') >= 0",
                timeout=12000)
            manifest = json.loads(page.inner_text("#export-preview"))
            self.assertTrue(manifest.get("manifest_sha256"))
            self.assertTrue(manifest.get("file_list_sha256"))
            self.assertTrue(manifest.get("files"))
            verify = notebooklm.verify_bundle(self.root / "exports" / "notebooklm" / "german")
            self.assertTrue(all(verify.get(k) for k in
                                ("ok", "file_list_sha256_ok", "manifest_sha256_ok")), verify)
            self.assertNotIn(SECRET, json.dumps(manifest, ensure_ascii=False))

            # 进入矩阵前，A/B/C 旅程本身也不得有 console/pageerror/外部请求
            # 真实 412 由浏览器网络层记录一条资源失败日志，这是预期内的协议证据；
            # 除此之外 A/B/C 不得有任何 console 错误。
            unexpected = [e for e in console_errors if "412" not in e and "Precondition Failed" not in e]
            self.assertEqual(unexpected, [], "旅程 A/B/C 出现意外 console 错误")
            self.assertEqual(page_errors, [], "旅程 A/B/C 出现 pageerror")
            self.assertEqual(external, [], "旅程 A/B/C 出现外部网络请求")

            # ---------------- 四组合视觉/无障碍/XSS 矩阵
            matrix_start_errors = len(console_errors)
            matrix_start_external = len(external)
            page.click("button[data-view='dashboard']")
            page.wait_for_function("() => document.querySelectorAll('#trend-chart svg').length >= 1",
                                   timeout=8000)
            for theme in ("light", "dark"):
                for width, height in ((1280, 900), (375, 812)):
                    page.set_viewport_size({"width": width, "height": height})
                    cur = page.evaluate("document.documentElement.dataset.theme")
                    if cur != theme:
                        page.click("#theme-toggle")
                    page.wait_for_function("(t) => document.documentElement.dataset.theme === t",
                                           arg=theme, timeout=4000)
                    page.wait_for_timeout(300)
                    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    self.assertLessEqual(overflow, 1, f"{theme}/{width} 横向溢出 {overflow}px")
                    geom = page.evaluate("""() => {
                      const sels = ['#pack-select','#window-select','#theme-toggle','#copy-briefing','#help-btn',
                                    ...Array.from(document.querySelectorAll('.tab')).map((x,i)=>'.tab:nth-child(' + (i+1) + ')')];
                      const rs = [];
                      for (const s of sels) {
                        const e = document.querySelector(s);
                        if (!e) continue;
                        const r = e.getBoundingClientRect();
                        rs.push({s, l:r.left, r:r.right, t:r.top, b:r.bottom, w:r.width, h:r.height});
                      }
                      let overlaps = [];
                      for (let i=0;i<rs.length;i++) for (let j=i+1;j<rs.length;j++) {
                        const a=rs[i], b=rs[j];
                        if (Math.min(a.r,b.r) - Math.max(a.l,b.l) > 1 &&
                            Math.min(a.b,b.b) - Math.max(a.t,b.t) > 1) overlaps.push([a.s,b.s]);
                      }
                      const clipped = rs.filter(x => x.l < -1 || x.r > window.innerWidth + 1 || x.t < -1 || x.w < 1 || x.h < 1).map(x=>x.s);
                      const names = {};
                      for (const s of ['#pack-select','#window-select','#theme-toggle','#copy-briefing','#help-btn']) {
                        const e = document.querySelector(s);
                        names[s] = ((e.getAttribute('aria-label') || e.innerText || '').trim());
                      }
                      for (const t of document.querySelectorAll('.tab')) {
                        names['tab:' + t.dataset.view] = (t.getAttribute('aria-label') || t.innerText || '').trim();
                      }
                      return {overlaps, clipped, names};
                    }""")
                    self.assertEqual(geom["overlaps"], [], f"{theme}/{width} 控件重叠")
                    self.assertEqual(geom["clipped"], [], f"{theme}/{width} 控件裁剪")
                    self.assertTrue(all(geom["names"].values()), f"{theme}/{width} 无障碍名称缺失 {geom['names']}")
                    # 键盘 Tab 可达与 Escape 关闭帮助弹层
                    page.evaluate("document.activeElement && document.activeElement.blur()")
                    focused = []
                    for _ in range(12):
                        page.keyboard.press("Tab")
                        focused.append(page.evaluate(
                            "() => { const e=document.activeElement; return e ? (e.id || e.className || e.tagName) : ''; }"))
                    self.assertGreaterEqual(len({x for x in focused if x and x != "BODY"}), 4,
                                            f"{theme}/{width} Tab 焦点过少: {focused}")
                    self.assertTrue(any(x in focused for x in ("pack-select", "window-select", "theme-toggle",
                                                               "copy-briefing", "help-btn", "tab is-active")),
                                    f"{theme}/{width} 核心控件不可达: {focused}")
                    page.click("#help-btn")
                    page.wait_for_function("() => !document.querySelector('#help-modal').hidden", timeout=4000)
                    dialog = page.evaluate("""() => {
                      const m=document.querySelector('#help-modal');
                      const d=m.querySelector('[role=dialog]');
                      return {modal: !m.hidden, aria: d && d.getAttribute('aria-modal'),
                              labelled: !!(d && document.getElementById(d.getAttribute('aria-labelledby')))};
                    }""")
                    self.assertEqual(dialog["modal"], True)
                    self.assertEqual(dialog["aria"], "true")
                    self.assertTrue(dialog["labelled"])
                    page.keyboard.press("Escape")
                    page.wait_for_function("() => document.querySelector('#help-modal').hidden", timeout=4000)
                    # 键盘快捷键 ? 打开、Escape 关闭弹层
                    page.evaluate("document.activeElement && document.activeElement.blur()")
                    page.keyboard.press("?")
                    page.wait_for_function("() => !document.querySelector('#help-modal').hidden", timeout=4000)
                    page.keyboard.press("Escape")
                    page.wait_for_function("() => document.querySelector('#help-modal').hidden", timeout=4000)
                    # XSS 不执行（切换页签 + reload 后仍无全局副作用）
                    for view in ("practice", "audit", "dashboard"):
                        page.click(f"button[data-view='{view}']")
                        page.wait_for_timeout(180)
                    page.reload(wait_until="load")
                    page.wait_for_function("() => document.querySelector('#sse-badge').textContent.indexOf('已连接') >= 0",
                                           timeout=8000)
                    self.assertIsNone(page.evaluate("window.__xss"))
                    self.assertNotIn(SECRET, page.content())
            # CSP 与外部请求/错误门禁
            s, h, body = self.req("/workbench")
            self.assertIn("default-src 'self'", h.get("Content-Security-Policy", ""))
            self.assertIn("script-src 'self'", h.get("Content-Security-Policy", ""))
            self.assertEqual(external[matrix_start_external:], [], "出现外部网络请求")
            self.assertEqual(console_errors[matrix_start_errors:], [], "矩阵阶段出现 console 错误")
            self.assertEqual(page_errors, [], "出现 pageerror")

            # ---------------- 旅程 D：跨进程 SSE + SIGKILL 重启 + Last-Event-ID 增量
            page.click("button[data-view='dashboard']")
            page.wait_for_function("() => document.querySelector('#sse-badge').textContent.indexOf('已连接') >= 0",
                                   timeout=8000)
            before = page.inner_text("#overview-attempts")
            t0 = time.time()
            self.cli(["log-session", "--json"], {
                "answers": [{"q": "german-tune-easy", "given": "A"}],
                "idempotency_key": "stage11-sse-1"})
            page.wait_for_function(
                "(old) => document.querySelector('#overview-attempts').textContent !== old",
                arg=before, timeout=2000)
            self.assertLess(time.time() - t0, 2.0, "跨进程 SSE 更新超过 2s")
            # 先收到一个事件，确保浏览器持有 Last-Event-ID
            page.wait_for_timeout(300)
            # SIGKILL 服务进程，观察 SSE 重连状态
            self.proc.kill()
            self.proc.wait(timeout=5)
            page.wait_for_function(
                "() => document.querySelector('#sse-badge').textContent.indexOf('重连') >= 0",
                timeout=8000)
            self.start_server()
            page.wait_for_function(
                "() => document.querySelector('#sse-badge').textContent.indexOf('已连接') >= 0",
                timeout=10000)
            # 自动重连请求携带 Last-Event-ID
            self.assertTrue(any(h.get("last-event-id") for h in sse_headers),
                            f"重连未携带 Last-Event-ID: {sse_headers}")
            # 重启后增量事件仍更新 DOM
            before2 = page.inner_text("#overview-attempts")
            t1 = time.time()
            self.cli(["log-session", "--json"], {
                "answers": [{"q": "german-tune-easy", "given": "A"}],
                "idempotency_key": "stage11-sse-2"})
            page.wait_for_function(
                "(old) => document.querySelector('#overview-attempts').textContent !== old",
                arg=before2, timeout=2000)
            self.assertLess(time.time() - t1, 2.0, "重启后 SSE 更新超过 2s")
            # 跨进程 chunk add 同样触发语块计数刷新
            page.click("button[data-view='practice']")
            page.wait_for_function("() => document.querySelector('#chunk-count').textContent.indexOf('张') >= 0",
                                   timeout=8000)
            count_before = page.inner_text("#chunk-count")
            chunk = {"id": "de-chunk-sse-9001", "sentence": "Der Test ist sichtbar.",
                     "chunk": "Der Test", "lang": "de", "article": "der", "plural": "die Tests",
                     "concepts": ["german.article"], "source_ref": "exp-0001"}
            t2 = time.time()
            self.cli(["chunk", "add", "german", "--card", json.dumps(chunk, ensure_ascii=False)])
            page.wait_for_function(
                "(old) => document.querySelector('#chunk-count').textContent !== old",
                arg=count_before, timeout=2000)
            self.assertLess(time.time() - t2, 2.0, "跨进程 chunk add SSE 刷新超过 2s")
            self.assertEqual(page_errors, [])
            browser.close()


if __name__ == "__main__":
    unittest.main()
