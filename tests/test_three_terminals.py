"""CLI / MCP / Web 三端状态闭环、安全加固与纯白主题验收测试。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, mcp_server, web  # noqa: E402
from learnforge.store import Data, LFError  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def _http_req(url: str, data: bytes | None = None, headers: dict | None = None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8")
        finally:
            e.close()


class ThreeTerminalsTests(unittest.TestCase):
    def setUp(self):
        self._old_env = {k: os.environ.get(k) for k in ("LF_DATA", "HOME", "LF_MCP_NO_WEB", "LF_MCP_NO_LOG", "DEEPSEEK_API_KEY")}

    def tearDown(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_cli_mcp_web_restart_consistency(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "data"
            (root / "packs").mkdir(parents=True)
            (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["os", "db", "cn"])

            os.environ["LF_DATA"] = str(root)
            os.environ["HOME"] = d
            os.environ["LF_MCP_NO_WEB"] = "1"
            os.environ["LF_MCP_NO_LOG"] = "1"

            # 1. CLI 写入一道真题
            real_q = {
                "concept": ["os.sched.algos"], "type": "short", "score": 5,
                "stem": "简述周转时间与带权周转时间的定义区别。",
                "answer": "周转时间=完成-到达；带权周转时间=周转时间/服务时间。",
                "rubric": ["周转时间定义正确", "带权周转时间定义正确"],
            }
            q_file = Path(d) / "real.json"
            q_file.write_text(json.dumps(real_q, ensure_ascii=False), encoding="utf-8")
            env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
            p = subprocess.run(
                [sys.executable, "-m", "learnforge.cli", "ingest", str(q_file), "--pack", "os", "--save", "--json"],
                env=env, capture_output=True, text=True, check=True,
            )
            ing = json.loads(p.stdout)
            self.assertTrue(ing["ok"])
            qid = ing["saved_ids"][0]

            # 2. MCP 服务检查工具清单、蓝图、脱敏出题与 NotebookLM 导出（且不自动拉起 Web）
            srv = mcp_server.Server(data=Data(root), auto_web=False)
            tool_names = {t["name"] for t in srv.handle({"method": "tools/list"})["tools"]}
            for required in ("lf_ingest", "lf_dedup", "lf_blueprint", "lf_gen", "lf_study_plan", "lf_notebooklm_export"):
                self.assertIn(required, tool_names)

            bp_resp = srv.handle({"method": "tools/call", "params": {"name": "lf_blueprint", "arguments": {"pack": "os"}}})
            self.assertFalse(bp_resp.get("isError"))
            self.assertEqual(bp_resp["structuredContent"]["sample_size"], 1)

            gen_resp = srv.handle({"method": "tools/call", "params": {"name": "lf_gen", "arguments": {"pack": "cn", "count": 3, "seed": 9}}})
            self.assertFalse(gen_resp.get("isError"))
            for gq in gen_resp["structuredContent"]["questions"]:
                for forbidden in ("answer", "explain", "verify", "check", "hints", "rubric"):
                    self.assertNotIn(forbidden, gq)

            nb_resp = srv.handle({"method": "tools/call", "params": {"name": "lf_notebooklm_export", "arguments": {"pack": "os"}}})
            self.assertFalse(nb_resp.get("isError"))
            self.assertTrue(Path(nb_resp["structuredContent"]["manifest_path"]).exists())

            # 3. 启动本地 Web 服务，检查纯白主题、脱敏查题、错答与标错因
            httpd = web.make_server(0)
            port = httpd.server_address[1]
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            try:
                st, html = _http_req(f"http://127.0.0.1:{port}/")
                self.assertEqual(st, 200)
                self.assertIn("prefers-color-scheme: dark", html)
                self.assertIn(":root[data-theme=dark]", html)
                self.assertIn('id="themeToggle"', html)
                self.assertIn("蓝图与出题", html)
                self.assertIn("技能与 NotebookLM", html)

                # Web 标错因
                st, body = _http_req(
                    f"http://127.0.0.1:{port}/api/call",
                    data=json.dumps({"name": "lf_tag_error", "arguments": {"q": qid, "cause": "concept", "detail": "忘了除以服务时间"}}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(st, 200)
                self.assertNotIn("error", json.loads(body))

                # 畸形 JSON 返回 400 而非未捕获 500
                st_bad, body_bad = _http_req(
                    f"http://127.0.0.1:{port}/api/call",
                    data=b"{not-valid-json",
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(st_bad, 400)
                self.assertIn("error", json.loads(body_bad))
            finally:
                httpd.shutdown()
                httpd.server_close()

            # 4. CLI 立即看见 Web 记下的未订正错因
            p_err = subprocess.run([sys.executable, "-m", "learnforge.cli", "err", "list", "--json"],
                                   env=env, capture_output=True, text=True, check=True)
            err_ids = [e["q"] for e in json.loads(p_err.stdout)]
            self.assertIn(qid, err_ids)

            # 5. MCP 主观题满分批改自动关闭错因
            fix_resp = srv.handle({"method": "tools/call", "params": {
                "name": "lf_grade_subjective", "arguments": {"q": qid, "score": 1.0, "given": "正确回答"}
            }})
            self.assertFalse(fix_resp.get("isError"))
            self.assertTrue(fix_resp["structuredContent"]["fixed"])

            # 6. 重启一个新的 Web 实例，验证错因已持久关闭
            httpd2 = web.make_server(0)
            port2 = httpd2.server_address[1]
            th2 = threading.Thread(target=httpd2.serve_forever, daemon=True)
            th2.start()
            try:
                st, body = _http_req(
                    f"http://127.0.0.1:{port2}/api/call",
                    data=json.dumps({"name": "lf_dashboard", "arguments": {"pack": "os"}}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                self.assertEqual(st, 200)
                self.assertEqual(Data(root).open_errors(), {})
            finally:
                httpd2.shutdown()
                httpd2.server_close()

    def test_web_rejects_plaintext_api_key_in_config(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "data"
            (root / "packs").mkdir(parents=True)
            (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text(
                "llm:\n  api_key: sk-plaintext-should-never-be-used\n  api_key_env: LF_TEST_NONEXISTENT_KEY\n",
                encoding="utf-8",
            )
            os.environ["LF_DATA"] = str(root)
            os.environ["HOME"] = d
            os.environ.pop("LF_TEST_NONEXISTENT_KEY", None)

            cfg = web.llm_config(Data(root))
            self.assertNotIn("api_key", cfg)
            self.assertTrue(cfg.get("_plaintext_key_ignored"))
            with self.assertRaises(LFError):
                web.call_llm(cfg, "hello")
            with self.assertRaises(LFError):
                web.call_llm({"api_key": "sk-direct-forbidden", "api_key_env": "LF_TEST_NONEXISTENT_KEY"}, "hello")


if __name__ == "__main__":
    unittest.main()
