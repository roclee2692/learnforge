"""Stage 5 门禁：三端一致服务层、lf_briefing 快照、真实 MCP stdio JSON-RPC 零上下文交接。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, model, service  # noqa: E402
from learnforge.store import Data, LFError, append_jsonl, read_jsonl  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
SECRET = "BLIND-SECRET-STEM-DO-NOT-LEAK"


def make_repo(tmp, packs=("german", "dip", "linux"), attempts=True, exam=True):
    root = Path(tmp) / "data"
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "holdout").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    if exam:
        pk = root / "packs" / "german" / "pack.yaml"
        txt = pk.read_text(encoding="utf-8").replace("exam_date: null", "exam_date: 2026-12-20")
        pk.write_text(txt, encoding="utf-8")
    (root / "holdout" / "secret.jsonl").write_text(
        json.dumps({"id": "secret-1", "stem": SECRET, "answer": "x"}) + "\n", encoding="utf-8")
    if attempts:
        for day in range(4):
            append_jsonl(root / "ledger" / "attempts.jsonl",
                         {"t": f"2026-12-0{day + 1}T09:00:00",
                          "q": "german-seed-0001" if day % 2 else "german-seed-0002",
                          "score": 0.5 if day % 2 else 1.0, "seconds": 20,
                          "skill_id": "s1" if day % 3 else None})
        append_jsonl(root / "ledger" / "errors.jsonl",
                     {"t": "2026-12-02T10:00:00", "q": "german-seed-0002",
                      "concept": ["german.verb"], "cause": "concept", "event": "open"})
        append_jsonl(root / "ledger" / "errors.jsonl",
                     {"t": "2026-12-03T10:00:00", "q": "german-seed-0001",
                      "concept": ["german.case"], "cause": "reading", "event": "open"})
        sd = root / "packs" / "german" / "skills"
        sd.mkdir(exist_ok=True)
        (sd / "s1.json").write_text(json.dumps({
            "id": "s1", "title": "冠词三步法", "status": "active", "current_version": 1,
            "versions": [{"version": 1, "title": "冠词三步法", "steps": ["看性", "看格", "变冠词"]}],
            "outcomes": []}, ensure_ascii=False), encoding="utf-8")
    return root, Data(root)


def run_cli(root, home, args, stdin_text=None, timeout=60):
    env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root), "HOME": str(home)}
    p = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", *args],
                       input=stdin_text, capture_output=True, text=True, env=env, timeout=timeout)
    return p


class MCPClient:
    def __init__(self, root, home):
        env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root),
               "HOME": str(home), "LF_MCP_NO_WEB": "1", "LF_MCP_NO_LOG": "1"}
        self.p = subprocess.Popen(
            [sys.executable, "-B", "-m", "learnforge.cli", "mcp"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env)
        self.next_id = 1

    def send(self, method, params=None):
        i = self.next_id
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": i, "method": method}
        if params is not None:
            msg["params"] = params
        self.p.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise AssertionError(f"MCP 无响应；stderr={self.p.stderr.read()}")
        return json.loads(line)

    def call(self, name, arguments):
        return self.send("tools/call", {"name": name, "arguments": arguments})

    def close(self):
        self.p.stdin.close()
        code = self.p.wait(timeout=15)
        err = self.p.stderr.read()
        self.p.stdout.close()
        self.p.stderr.close()
        return code, err


class MCPServiceTests(unittest.TestCase):
    def test_tool_registry_and_schema_contract(self):
        names = {t["name"] for t in service.TOOLS}
        for required in ("lf_briefing", "lf_log_session", "lf_chunk_add", "lf_chunk_review",
                         "lf_chunk_grade", "lf_diagnostics", "lf_provenance_audit",
                         "lf_skill_ab", "lf_sandbox_verify", "lf_migrate", "lf_repair_jsonl"):
            self.assertIn(required, names)
        for t in service.TOOLS:
            schema = t["schema"]
            self.assertEqual(schema.get("type"), "object", t["name"])
            self.assertIsInstance(schema.get("properties"), dict, t["name"])
            req = schema.get("required") or []
            self.assertTrue(set(req) <= set(schema["properties"]), t["name"])

    def test_causes_table_unchanged(self):
        self.assertEqual(set(model.CAUSES),
                         {"concept", "confusion", "procedure", "reading", "calc", "time", "format"})

    def test_briefing_snapshot_and_zero_holdout_leak(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = service.briefing(data, "german")
            self.assertLessEqual(len(r["text"]), 300)
            self.assertIn("距考", r["text"])
            self.assertIn("底线", r["text"])
            self.assertIn("Top错因", r["text"])
            self.assertIn("硬缺口", r["text"])
            self.assertIn("执行", r["text"])
            self.assertIn("待复习语块", r["text"])
            self.assertGreater(r["data"]["chunks_due"], 0)
            self.assertEqual(r["data"]["skills"]["active"], 1)
            blob = json.dumps(r, ensure_ascii=False)
            self.assertNotIn(SECRET, blob)
            self.assertNotIn("holdout/", blob)
            short = service.briefing(data, "german", max_chars=60)
            self.assertLessEqual(len(short["text"]), 60)
            with self.assertRaises(LFError):
                service.briefing(data, "german", max_chars=10)

    def test_log_session_roundtrip_idempotency_and_validation(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            payload = [
                {"q": "german-seed-0001", "given": {"blank": "den"}},
                {"q": "german-seed-0002", "score": 0.5, "cause": "concept",
                 "rubric_scores": {"FC": 6, "LR": 4}, "seconds": 30},
            ]
            before = len(read_jsonl(root / "ledger" / "attempts.jsonl"))
            r1 = service.log_session(data, payload, pack="german", skill_id="s1",
                                     rubric_scores={"FC": 5}, idempotency_key="session-key")
            self.assertEqual(r1["data"]["recorded"], 2)
            self.assertEqual(len(read_jsonl(root / "ledger" / "attempts.jsonl")), before + 2)
            recs = read_jsonl(root / "ledger" / "attempts.jsonl")[-2:]
            self.assertTrue(all(x["skill_id"] == "s1" for x in recs))
            self.assertEqual(recs[1]["rubric_scores"], {"FC": 6.0, "LR": 4.0})
            r2 = service.log_session(data, payload, pack="german", skill_id="s1",
                                     rubric_scores={"FC": 5}, idempotency_key="session-key")
            self.assertTrue(r2["data"]["idempotent"])
            self.assertEqual(r2["data"]["session_id"], r1["data"]["session_id"])
            self.assertEqual(len(read_jsonl(root / "ledger" / "attempts.jsonl")), before + 2)
            self.assertEqual(len(read_jsonl(root / "ledger" / "sessions.jsonl")), 1)

            with self.assertRaises(LFError):
                service.log_session(data, [{"q": "german-seed-0001", "given": {"blank": "den"},
                                            "cause": "nope"}])
            with self.assertRaises(LFError):
                service.log_session(data, [{"q": "german-seed-0001", "given": {"blank": "den"},
                                            "rubric_scores": {"FC": 11}}])
            with self.assertRaises(LFError):
                # 主观题不给 score 必须拒绝，不能静默记 0
                service.log_session(data, [{"q": "linux-seed-0004", "given": "自由文本"}])

    def test_chunk_tools(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = make_repo(d, attempts=False)
            r = service.chunk_add(data, "german", {
                "id": "de-api-0001", "sentence": "Der Hund schläft.", "chunk": "Der Hund",
                "lang": "de", "article": "der", "plural": "die Hunde",
                "concepts": ["german.article"]})
            self.assertEqual(r["data"]["id"], "de-api-0001")
            rev = service.chunk_review(data, "german", count=100)
            self.assertIn("de-api-0001", {c["id"] for c in rev["data"]["chunks"]})
            g1 = service.chunk_grade(data, "german", "de-api-0001", 4, idempotency_key="ck")
            g2 = service.chunk_grade(data, "german", "de-api-0001", 4, idempotency_key="ck")
            self.assertEqual(g1["data"]["stability"], g2["data"]["stability"])
            self.assertEqual(len([e for e in read_jsonl(data.root / "ledger" / "chunk_reviews.jsonl")
                                  if e["chunk_id"] == "de-api-0001"]), 1)

    def test_diag_audit_ab_sandbox_tools(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = make_repo(d)
            diag = service.diagnostics_tool(data, "german")
            self.assertIn("trajectory", diag["data"])
            self.assertIn("rubric", diag["data"])
            self.assertIn("skills_ab", diag["data"])
            audit = service.provenance_audit_tool(data, "german")
            self.assertIn("integrity_score", audit["data"])
            self.assertNotIn("audit_rows", audit["data"])
            ab = service.skill_ab_tool(data, "german")
            self.assertIn("skills", ab["data"])
            py = service.sandbox_verify_tool(data, "python", code="def f(x):\n    return x+1\n",
                                             test_cases=[{"fn": "f", "args": [1], "expected": 2}])
            self.assertTrue(py["data"]["correct"])
            sh = service.sandbox_verify_tool(data, "shell", command="cat a.txt",
                                             fixture_files={"a.txt": "ok\n"}, expected_stdout="ok")
            self.assertTrue(sh["data"]["correct"])


class MCPStdioTests(unittest.TestCase):
    def test_real_stdio_jsonrpc_zero_context_handoff(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            home.mkdir()
            root, data = make_repo(d)
            before_chunks = service.briefing(data, "german")["data"]["chunks_due"]
            before_attempts = len(read_jsonl(root / "ledger" / "attempts.jsonl"))
            c = MCPClient(root, home)
            try:
                init = c.send("initialize", {"protocolVersion": "2025-06-18",
                                             "clientInfo": {"name": "test", "version": "1"},
                                             "capabilities": {}})
                self.assertEqual(init["result"]["serverInfo"]["name"], "learnforge")
                self.assertEqual(init["result"]["serverInfo"]["version"], "2.0.1")

                tl = c.send("tools/list")
                tools = tl["result"]["tools"]
                self.assertEqual(len(tools), len(service.TOOLS))
                for t in tools:
                    self.assertIsInstance(t["inputSchema"], dict)
                    self.assertEqual(t["inputSchema"]["type"], "object")
                names = {t["name"] for t in tools}
                self.assertIn("lf_briefing", names)
                self.assertIn("lf_log_session", names)

                unk = c.call("does_not_exist", {})
                self.assertEqual(unk["error"]["code"], -32601)
                missing = c.call("lf_log_session", {})
                self.assertEqual(missing["error"]["code"], -32602)
                bad = c.call("lf_chunk_grade", {"pack": "german"})
                self.assertEqual(bad["error"]["code"], -32602)

                brief = c.call("lf_briefing", {"pack": "german"})
                self.assertIn("content", brief["result"])
                self.assertIn("structuredContent", brief["result"])
                self.assertLessEqual(len(brief["result"]["content"][0]["text"]), 300)

                session = {"answers": [{"q": "german-seed-0001", "given": {"blank": "den"}}],
                           "idempotency_key": "handoff-key"}
                r1 = c.call("lf_log_session", session)
                r2 = c.call("lf_log_session", session)
                self.assertFalse(r1["result"].get("isError"))
                self.assertEqual(r1["result"]["structuredContent"]["session_id"],
                                 r2["result"]["structuredContent"]["session_id"])
                self.assertTrue(r2["result"]["structuredContent"]["idempotent"])
                self.assertEqual(len(read_jsonl(root / "ledger" / "attempts.jsonl")),
                                 before_attempts + 1)

                add = c.call("lf_chunk_add", {"pack": "german", "card": {
                    "id": "de-mcp-0001", "sentence": "Das Buch liegt hier.", "chunk": "Das Buch",
                    "lang": "de", "article": "das", "plural": "die Bücher",
                    "concepts": ["german.article"]}})
                self.assertFalse(add["result"].get("isError"))
                brief2 = c.call("lf_briefing", {"pack": "german"})
                self.assertEqual(brief2["result"]["structuredContent"]["chunks_due"],
                                 before_chunks + 1)
            finally:
                code, err = c.close()
            self.assertEqual(code, 0)
            self.assertEqual(err.strip(), "")
            self.assertFalse((home / ".config" / "learnforge" / "mcp.log").exists())
            self.assertFalse((home / ".config" / "learnforge" / "config.yaml").exists())


class CLIConsistencyTests(unittest.TestCase):
    def test_all_v2_cli_commands_json(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            home.mkdir()
            root, data = make_repo(d)

            p = run_cli(root, home, ["briefing", "--pack", "german", "--max-chars", "120", "--json"])
            self.assertEqual(p.returncode, 0, p.stderr)
            b = json.loads(p.stdout)
            self.assertIn("text", b)
            self.assertLessEqual(len(b["text"]), 120)
            self.assertNotIn(SECRET, p.stdout)

            sess = Path(d) / "session.json"
            sess.write_text(json.dumps({"answers": [
                {"q": "german-seed-0001", "given": {"blank": "den"}}],
                "idempotency_key": "cli-key"}), encoding="utf-8")
            p1 = run_cli(root, home, ["log-session", "--file", str(sess), "--json"])
            self.assertEqual(p1.returncode, 0, p1.stderr)
            out1 = json.loads(p1.stdout)
            p2 = run_cli(root, home, ["log-session", "--file", str(sess), "--json"])
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertTrue(json.loads(p2.stdout)["data"]["idempotent"])
            self.assertEqual(out1["data"]["session_id"], json.loads(p2.stdout)["data"]["session_id"])

            card = {"id": "de-cli-0001", "sentence": "Die Katze schläft.", "chunk": "Die Katze",
                    "lang": "de", "article": "die", "plural": "die Katzen",
                    "concepts": ["german.article"]}
            card_file = Path(d) / "card.json"
            card_file.write_text(json.dumps(card), encoding="utf-8")
            for args in (["chunk", "add", "german", "--file", str(card_file), "--json"],
                         ["chunk", "list", "german", "--json"],
                         ["chunk", "review", "german", "--count", "3", "--json"],
                         ["chunk", "grade", "german", "de-cli-0001", "--rating", "4", "--json"],
                         ["diag", "german", "--json"],
                         ["audit-sources", "german", "--json"],
                         ["skill", "ab", "german", "--json"]):
                p = run_cli(root, home, args)
                self.assertEqual(p.returncode, 0, f"{args}: {p.stderr}")
                obj = json.loads(p.stdout)
                self.assertIn("text", obj, args)
                self.assertIn("data", obj, args)

            payload = Path(d) / "sbx.json"
            payload.write_text(json.dumps({"code": "def f(x):\n    return x*2\n",
                                           "test_cases": [{"fn": "f", "args": [3], "expected": 6}]}),
                               encoding="utf-8")
            p = run_cli(root, home, ["sandbox", "python", "--file", str(payload), "--json"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(json.loads(p.stdout)["data"]["correct"])

            p = run_cli(root, home, ["migrate", "--dry-run", "--json"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(json.loads(p.stdout)["dry_run"])

            broken = root / "ledger" / "broken.jsonl"
            broken.write_bytes(b'{"ok":1}\n\x00bad\n')
            p = run_cli(root, home, ["repair-jsonl", "ledger/broken.jsonl", "--json"])
            self.assertEqual(p.returncode, 0, p.stderr)
            rep = json.loads(p.stdout)
            self.assertTrue(rep["dry_run"])
            self.assertEqual(rep["valid_lines"], 1)
            p = run_cli(root, home, ["repair-jsonl", "ledger/broken.jsonl", "--write", "--json"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(json.loads(p.stdout)["written"])

    def test_cli_error_exit_and_no_plaintext_key_paths(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            home.mkdir()
            root, _ = make_repo(d, attempts=False)
            bad = Path(d) / "bad.json"
            bad.write_text(json.dumps({"answers": [{"q": "german-seed-0001",
                                                    "given": {"blank": "den"},
                                                    "cause": "made-up"}]}), encoding="utf-8")
            p = run_cli(root, home, ["log-session", "--file", str(bad), "--json"])
            self.assertEqual(p.returncode, 2)
            self.assertIn("error", json.loads(p.stdout))


if __name__ == "__main__":
    unittest.main()