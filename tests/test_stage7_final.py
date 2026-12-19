"""Stage 7 封板：v2 selftest 不变量、双 YAML 模式自检、运行依赖与卫生检查。"""
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, selftest  # noqa: E402
from learnforge.store import Data  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
PACKS = ["os", "db", "cn", "co", "compiler", "ds", "linux", "dip", "german"]


def make_repo(tmp):
    root = Path(tmp) / "data"
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, PACKS)
    return root


class FinalGateTests(unittest.TestCase):
    def test_selftest_v2_invariants_all_nine_packs(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            r = selftest.run_selftest(Data(root), seed=0)
            self.assertTrue(r["all_passed"])
            self.assertTrue(all(r["v2"].values()), r["v2"])
            self.assertEqual(set(r["packs"]), set(PACKS))
            for key in ("version_2", "provenance_commercial_cap", "provenance_valid_official",
                        "chunk_cloze_deterministic", "lang_umlaut", "sandbox_python",
                        "sandbox_python_block", "sandbox_shell", "sandbox_shell_block",
                        "etag_deterministic", "idempotent_append", "repair_dry_run",
                        "events_ring", "web_security_headers", "schema_version_2"):
                self.assertIn(key, r["v2"])
                self.assertTrue(r["v2"][key], key)

    def test_cli_selftest_json_both_yaml_modes(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            home = Path(d) / "home"
            home.mkdir()
            noyaml = Path(d) / "noyaml"
            noyaml.mkdir()
            (noyaml / "yaml.py").write_text(
                'raise ImportError("PyYAML disabled by final-gate test")\n', encoding="utf-8")
            for pp in (f"{SRC}", f"{noyaml}{os.pathsep}{SRC}"):
                env = {**os.environ, "PYTHONPATH": pp, "LF_DATA": str(root),
                       "HOME": str(home), "PYTHONHASHSEED": "0"}
                p = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli",
                                    "selftest", "--json"], capture_output=True,
                                   text=True, env=env, timeout=180)
                self.assertEqual(p.returncode, 0, p.stderr)
                doc = json.loads(p.stdout)
                self.assertTrue(doc["all_passed"], pp)
                self.assertTrue(all(doc["v2"].values()), pp)
                self.assertEqual(set(doc["packs"]), set(PACKS), pp)

    def test_runtime_dependencies_only_pyyaml(self):
        doc = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(doc["project"]["dependencies"], ["pyyaml>=6"])
        self.assertGreaterEqual(doc["project"]["requires-python"], "3.11")
        self.assertEqual(doc["project"]["version"], "2.0.1")
        self.assertEqual(doc["project"]["scripts"]["lf"], "learnforge.cli:main")

    def test_no_host_absolute_paths_or_real_secrets(self):
        needles = tuple(os.sep.join(parts) for parts in (
            ("", "mnt", "tos", "workspace"), ("", "root", ".claude"), ("", "home", "runner", "work")))
        roots = [SRC / "learnforge", REPO / "docs", REPO / "reports", REPO / "README.md",
                 REPO / "pyproject.toml"]
        for base in roots:
            files = [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file()]
            for f in files:
                if f.suffix in (".pyc",) or "__pycache__" in f.parts:
                    continue
                text = f.read_text(encoding="utf-8", errors="ignore")
                for n in needles:
                    self.assertNotIn(n, text, f"{f} contains host path {n}")
        # 仓库源码/文档/报告不得出现真实私钥块
        for base in (SRC / "learnforge", REPO / "docs", REPO / "reports"):
            for f in base.rglob("*"):
                if f.is_file() and f.suffix in (".py", ".md", ".json"):
                    text = f.read_text(encoding="utf-8", errors="ignore")
                    self.assertNotIn("-----BEGIN PRIVATE KEY-----", text, f)


if __name__ == "__main__":
    unittest.main()