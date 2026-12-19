"""Regression tests for v2.0 merged cross-platform, provenance, diagnostics, and UX fixes."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import chunks, cli, provenance, sandbox, web  # noqa: E402
from learnforge.store import Data  # noqa: E402


class MergedV2FixesTests(unittest.TestCase):
    def test_sandbox_cross_platform_python_and_shell_and_escape_blocks(self):
        py_ok = sandbox.run_python_check(
            "def add(a, b):\n    return a + b\n",
            [{"fn": "add", "args": [2, 3], "expected": 5}],
        )
        self.assertTrue(py_ok["correct"], py_ok)
        self.assertIsNone(py_ok["blocked_reason"])

        sh_ok = sandbox.run_shell_check(
            "grep -i error app.log | wc -l",
            {"app.log": "Error 1\nok\nerror 2\n"},
            "2",
        )
        self.assertTrue(sh_ok["correct"], sh_ok)
        self.assertIsNone(sh_ok["blocked_reason"])

        # Whitelisted module attribute-chain escape must stay blocked
        esc1 = sandbox.run_python_check(
            "import fractions\ndef f():\n    return fractions.sys.modules['os'].name\n",
            [{"fn": "f", "args": [], "expected": "posix"}],
        )
        self.assertFalse(esc1["correct"])

        esc2 = sandbox.run_python_check(
            "import json\ndef f():\n    return json.codecs.open('/etc/hosts').read()\n",
            [{"fn": "f", "args": [], "expected": ""}],
        )
        self.assertFalse(esc2["correct"])

    def test_provenance_sources_path_without_pack_argument(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "data"
            cli.install_packs(root, ["german"])
            src_file = root / "packs" / "german" / "sources" / "sample_note.md"
            src_file.parent.mkdir(parents=True, exist_ok=True)
            quote = "Akkusativ changes masculine der into den in German sentences."
            src_file.write_text(quote + "\n", encoding="utf-8")
            entry = {
                "id": "exp-local-1",
                "title": "Local German Note",
                "summary": "Masculine Akkusativ rule.",
                "source_type": "official",
                "evidence_level": "high",
                "raw_url": "sources/sample_note.md",
                "verbatim_quote": quote,
                "retrieved_at": "2026-12-08T00:00:00Z",
                "verified_original": True,
                "retrieved_via": "local_file",
            }
            out = provenance.enforce_evidence_policy(entry, data_root=root)
            self.assertEqual(out["evidence_level"], "high", out)
            self.assertTrue(out.get("verified_original"), out)

    def test_german_bundled_chunks_contain_only_german_cards(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "data"
            cli.install_packs(root, ["german"])
            data = Data(root)
            cards = chunks.list_chunks(data, "german")
            self.assertGreaterEqual(len(cards), 5)
            for c in cards:
                self.assertTrue(str(c.get("lang", "")).startswith("de"), c)

    def test_web_question_search_matches_type_and_concept_and_overview_reports_llm(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "data"
            (root / "packs").mkdir(parents=True)
            (root / "bank").mkdir()
            (root / "ledger").mkdir()
            (root / "holdout").mkdir()
            (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
            cli.install_packs(root, ["db"])
            old = {k: os.environ.get(k) for k in ("LF_DATA", "HOME")}
            os.environ["LF_DATA"] = str(root)
            os.environ["HOME"] = str(Path(d) / "home")
            Path(os.environ["HOME"]).mkdir(exist_ok=True)
            srv = web.make_server(0)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/packs/db/questions?q=sql", timeout=10) as r:
                    doc = json.loads(r.read().decode("utf-8"))
                self.assertGreaterEqual(doc["total"], 1)
                self.assertTrue(any(q["type"] == "sql" for q in doc["questions"]))

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview", timeout=10) as r:
                    ov = json.loads(r.read().decode("utf-8"))
                self.assertIn("llm", ov)
                self.assertIn("configured", ov["llm"])
                self.assertIn("env", ov["llm"])

                with urllib.request.urlopen(f"http://127.0.0.1:{port}/workbench", timeout=10) as r:
                    html = r.read().decode("utf-8")
                self.assertIn('id="symbol-bar"', html)
                self.assertIn('id="ai-badge"', html)
                self.assertIn("sandbox-guide", html)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=5)
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
