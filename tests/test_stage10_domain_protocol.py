"""Stage 10 门禁：跨学科实操内容闭环、lf doctor 三端、MCP 畸形边界与 NotebookLM 篡改拒信。"""
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import (chunks, cli, doctor, grade as grading, human_skill,  # noqa: E402
                        migrate, notebooklm, provenance, service, web)
from learnforge.store import Data, LFError, read_jsonl  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
PACKS = ["os", "db", "cn", "co", "compiler", "ds", "linux", "dip", "german"]


def make_repo(tmp):
    root = Path(tmp) / "data"
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "holdout").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, PACKS)
    migrate.migrate(root, dry_run=False)
    (root / "holdout" / "secret.jsonl").write_text(
        json.dumps({"id": "secret-1", "stem": "BLIND-STEM"}) + "\n", encoding="utf-8")
    return root, Data(root)


class DomainContentTests(unittest.TestCase):
    def test_linux_five_sandbox_pipelines(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            qs = [q for q in data.bank().values() if q["id"].startswith("linux-lab-")]
            self.assertEqual(len(qs), 5)
            all_cmd = " ".join(q["verify"][0]["args"]["command"] for q in qs)
            for token in ("grep -i", "grep -E", "sort -t,", "-k2", "-rn",
                          "cut -d,", "-f2", "uniq -c", "tr -s"):
                self.assertIn(token, all_cmd)
            for q in qs:
                self.assertEqual(q["type"], "sandbox")
                self.assertEqual(q["sandbox"]["kind"], "shell")
                self.assertTrue(grading.verify(data, q)["ok"], q["id"])
                ref = q["verify"][0]["args"]["command"]
                self.assertTrue(grading.grade(data, q, ref)["correct"], q["id"])
                wrong = grading.grade(data, q, "wc -l app.log")
                self.assertFalse(wrong["correct"], q["id"])
                blocked = grading.grade(data, q, "cat /etc/passwd")
                self.assertFalse(blocked["correct"])
                self.assertTrue(blocked["sandbox"]["blocked_reason"])

    def test_dip_five_sandbox_python_programs(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            qs = [q for q in data.bank().values() if q["id"].startswith("dip-lab-")]
            self.assertEqual(len(qs), 5)
            self.assertTrue(any(c.get("atol") or c.get("rtol")
                                for q in qs for c in q["sandbox"]["test_cases"]))
            self.assertTrue(any("expr" in c for q in qs for c in q["sandbox"]["test_cases"]))
            self.assertTrue(any("fn" in c for q in qs for c in q["sandbox"]["test_cases"]))
            for q in qs:
                self.assertEqual(q["sandbox"]["kind"], "python")
                self.assertTrue(grading.verify(data, q)["ok"], q["id"])
                ref = q["verify"][0]["args"]["code"]
                self.assertTrue(grading.grade(data, q, ref)["correct"], q["id"])
                wrong = grading.grade(data, q, "def wrong():\n    return 0\n")
                self.assertFalse(wrong["correct"], q["id"])
                blocked = grading.grade(data, q, "import os\n")
                self.assertFalse(blocked["correct"])
                self.assertTrue(blocked["sandbox"]["blocked_reason"])

    def test_german_eight_chunks_and_local_source_sha(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            cards = chunks.list_chunks(data, "german")
            self.assertGreaterEqual(len(cards), 8)
            ids = {c["id"] for c in cards}
            for cid in ("de-chunk-0006", "de-chunk-0007", "de-chunk-0008"):
                self.assertIn(cid, ids)
            for c in cards:
                q = chunks.chunk_to_cloze_question(c)
                self.assertTrue(grading.verify(data, q)["ok"], c["id"])
                self.assertTrue(grading.grade(data, q, q["answer"])["correct"], c["id"])
            src = root / "packs" / "german" / "sources" / "chunks.md"
            self.assertTrue(src.is_file())
            audit = provenance.audit_pack_provenance(data, "german")
            row = next(r for r in audit["audit_rows"] if r["id"] == "exp-0004")
            self.assertTrue(row["verified_original"])
            self.assertEqual(row["content_sha256"], hashlib.sha256(src.read_bytes()).hexdigest())
            self.assertTrue(any(g["conflict"] for g in audit["conflict_groups"]))


class DoctorTests(unittest.TestCase):
    def test_doctor_all_nine_packs(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = doctor.doctor(data)
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["schema_version"], 2)
            self.assertEqual(len(r["packs"]), 9)
            for p in r["packs"]:
                self.assertTrue(p["ok"], p)
                self.assertTrue(p["checks"]["index_consistency"]["ok"], p["pack"])
            g = next(p for p in r["packs"] if p["pack"] == "german")
            self.assertEqual(g["checks"]["local_sources"]["checked"], 1)
            self.assertTrue(g["checks"]["local_sources"]["ok"])
            self.assertGreaterEqual(g["counts"]["chunks"], 8)
            self.assertTrue(r["global"]["sandbox"]["ok"])
            self.assertTrue(r["global"]["holdout_guard"]["ok"])

            env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root),
                   "HOME": str(Path(d) / "home")}
            Path(env["HOME"]).mkdir(exist_ok=True)
            p = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", "doctor", "german", "--json"],
                               capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            out = json.loads(p.stdout)
            self.assertTrue(out["data"]["ok"], out)
            cli_all = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", "doctor", "--json"],
                                     capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(cli_all.returncode, 0, cli_all.stderr)
            self.assertTrue(json.loads(cli_all.stdout)["data"]["ok"])

            self.assertEqual([t["name"] for t in service.TOOLS if t["name"] == "lf_doctor"], ["lf_doctor"])
            old_lf, old_home = os.environ.get("LF_DATA"), os.environ.get("HOME")
            os.environ["LF_DATA"], os.environ["HOME"] = str(root), env["HOME"]
            srv = web.make_server(0)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/doctor?pack=german",
                                            timeout=30) as resp:
                    self.assertEqual(resp.status, 200)
                    doc = json.loads(resp.read())
                    self.assertTrue(doc["data"]["ok"])
            finally:
                srv.shutdown(); srv.server_close()
                if old_lf is None:
                    os.environ.pop("LF_DATA", None)
                else:
                    os.environ["LF_DATA"] = old_lf
                if old_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old_home


class NotebookLMTamperTests(unittest.TestCase):
    def test_export_manifest_tamper_and_import_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            human_skill.add_experience(data, "german", {
                "kind": "resource", "title": "商业软文", "summary": "限时优惠课程",
                "source": "课程广告", "evidence_level": "high", "applicability": "A1",
                "concepts": ["german.case"], "source_type": "official",
                "raw_url": "https://udemy.com/course/x"})
            human_skill.add_experience(data, "german", {
                "kind": "method", "title": "反证观点", "summary": "口语中更常用另一语序",
                "source": "本地语料", "evidence_level": "high", "applicability": "A1",
                "concepts": ["german.case"], "source_type": "official",
                "raw_url": "sources/chunks.md",
                "verbatim_quote": "名词必须连同冠词与复数一起记忆，并在真实句子中反复操练。",
                "retrieved_at": "2026-12-08T00:00:00", "verified_original": True,
                "counter_evidence": ["口语常用另一种语序"],
                "applicability_conditions": ["书面语"]})
            out = Path(d) / "bundle"
            r = notebooklm.export_notebook_bundle(data, "german", out)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(manifest["counts"]["chunks_exported"], 8)
            self.assertIn("07-chunks.md", {f["file"] for f in manifest["files"]})
            self.assertGreaterEqual(len(manifest["provenance"]["downgraded_entries"]), 1)
            self.assertTrue(manifest["provenance"]["conflict_groups"])
            self.assertIn("manifest_sha256", manifest)
            check = notebooklm.verify_bundle(out)
            self.assertTrue(check["ok"], check)
            self.assertEqual(check["checked"], len(manifest["files"]))

            target = out / "02-prior-experiences.md"
            raw = bytearray(target.read_bytes())
            raw[0] = (raw[0] + 1) % 256
            target.write_bytes(bytes(raw))
            tampered = notebooklm.verify_bundle(out)
            self.assertFalse(tampered["ok"])
            self.assertIn("02-prior-experiences.md", tampered["tampered"])
            before = len(read_jsonl(root / "packs" / "german" / "experiences.jsonl"))
            with self.assertRaises(LFError):
                notebooklm.import_notebook_insights(data, "german", out, dry_run=False)
            self.assertEqual(len(read_jsonl(root / "packs" / "german" / "experiences.jsonl")), before)


class MCPMalformedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root, self.data = make_repo(self._tmp.name)
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(self.root),
               "HOME": str(self.home), "LF_MCP_NO_WEB": "1", "LF_MCP_NO_LOG": "1"}
        self.p = subprocess.Popen([sys.executable, "-B", "-m", "learnforge.cli", "mcp"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=env)
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=self._pump, daemon=True)
        self.reader.start()
        self.next_id = 1

    def _pump(self):
        for line in self.p.stdout:
            self.lines.put(line)

    def tearDown(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        self.p.wait(timeout=15)
        self.p.stdout.close(); self.p.stderr.close()
        self._tmp.cleanup()

    def send_raw(self, text):
        self.p.stdin.write(text + "\n")
        self.p.stdin.flush()

    def read(self):
        try:
            line = self.lines.get(timeout=20)
        except queue.Empty:
            self.p.kill()
            raise AssertionError(f"MCP 无响应；stderr={self.p.stderr.read()}")
        return json.loads(line)

    def call(self, method, params=None, rid=None):
        rid = rid if rid is not None else self.next_id
        self.next_id = max(self.next_id, rid) + 1
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw(json.dumps(msg, ensure_ascii=False))
        return self.read()

    def test_malformed_and_interleaved(self):
        hold = self.root / "holdout" / "secret.jsonl"
        before = hold.read_bytes()
        self.send_raw("{bad json")
        self.assertEqual(self.read()["error"]["code"], -32700)
        self.send_raw("")
        r = self.call("ping", rid=100)
        self.assertEqual(r["id"], 100)
        self.send_raw('{"jsonrpc":"1.0","id":101,"method":"ping"}')
        self.assertEqual(self.read()["error"]["code"], -32600)
        self.send_raw('{"jsonrpc":"2.0","id":102}')
        self.assertEqual(self.read()["error"]["code"], -32600)
        self.send_raw('{"jsonrpc":"2.0","id":103,"method":"ping","params":[]}')
        self.assertEqual(self.read()["error"]["code"], -32602)
        r = self.call("no/such.method", rid=104)
        self.assertEqual(r["error"]["code"], -32601)
        self.send_raw("{" + "x" * 1_100_000 + "}")
        self.assertEqual(self.read()["error"]["code"], -32600)
        r = self.call("ping", {"text": "😀 עברית 中文"}, rid=105)
        self.assertEqual(r["id"], 105)

        # 交错请求：三行连续写入，按 id 顺序回复
        ids = [106, 107, 108]
        for rid in ids:
            self.send_raw(json.dumps({"jsonrpc": "2.0", "id": rid, "method": "ping"}))
        self.assertEqual([self.read()["id"] for _ in ids], ids)

        r = self.call("tools/call", {"name": "nope", "arguments": {}}, rid=109)
        self.assertEqual(r["error"]["code"], -32601)
        r = self.call("tools/call", {"name": "lf_log_session",
                                     "arguments": {"answers": [
                                         {"q": "german-seed-0001", "given": {"blank": "den"},
                                          "cause": "made-up"}]}}, rid=110)
        self.assertTrue(r["result"].get("isError"))
        r = self.call("tools/call", {"name": "lf_diagnostics",
                                     "arguments": {"pack": "../../holdout"}}, rid=111)
        self.assertTrue(r["result"].get("isError"))
        r = self.call("tools/call", {"name": "lf_doctor",
                                     "arguments": {"pack": "german"}}, rid=112)
        self.assertFalse(r["result"].get("isError"))
        self.assertTrue(r["result"]["structuredContent"]["ok"])
        self.assertEqual(hold.read_bytes(), before)
        self.assertFalse((self.home / ".config" / "learnforge" / "config.yaml").exists())
        self.assertFalse((self.home / ".config" / "learnforge" / "mcp.log").exists())


if __name__ == "__main__":
    unittest.main()
