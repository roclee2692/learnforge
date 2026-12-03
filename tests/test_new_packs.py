"""co / compiler 学科包：显式安装、诊断卷满分 100、可验算题 100% 通过、默认安装零回归。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli  # noqa: E402
from learnforge.grade import verify  # noqa: E402
from learnforge.store import Data  # noqa: E402


def fresh(tmp):
    root = Path(tmp)
    (root / "packs").mkdir()
    (root / "bank").mkdir()
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    return root


class NewPacks(unittest.TestCase):
    def test_default_install_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            root = fresh(d)
            self.assertEqual(cli.install_packs(root), ["db", "os"])
            self.assertEqual(len(Data(root).bank()), 40)

    def test_explicit_install_and_verify(self):
        with tempfile.TemporaryDirectory() as d:
            root = fresh(d)
            self.assertEqual(cli.install_packs(root, ["co", "compiler"]), ["co", "compiler"])
            data = Data(root)
            bank = data.bank()
            self.assertEqual(len(bank), 40)
            for pack in ("co", "compiler"):
                qs = [q for q in bank.values() if q["id"].startswith(pack + "-")]
                self.assertEqual(len(qs), 20)
                self.assertEqual(sum(q["score"] for q in qs), 100)
                ver = [q for q in qs if q.get("verify") or q["type"] == "sql"]
                self.assertGreaterEqual(len(ver), 7)
                for q in ver:
                    r = verify(data, q)
                    self.assertTrue(r["ok"], f"{q['id']}: {r['reason']}")
                cmap = {c["id"]: c for c in data.concept_map(pack)}
                for q in qs:
                    for c in q["concept"]:
                        self.assertIn(c, cmap)
                for c in cmap.values():
                    for p in c["prereq"]:
                        self.assertIn(p, cmap)

    def test_all_five_packs_together(self):
        with tempfile.TemporaryDirectory() as d:
            root = fresh(d)
            self.assertEqual(cli.install_packs(root, ["os", "db", "cn", "co", "compiler"]),
                             ["cn", "co", "compiler", "db", "os"])
            data = Data(root)
            self.assertEqual(len(data.bank()), 100)
            bad = [q["id"] for q in data.bank().values()
                   if (q.get("verify") or q["type"] == "sql") and verify(data, q)["ok"] is not True]
            self.assertEqual(bad, [])

    def test_public_no_leak(self):
        from learnforge.service import _public
        with tempfile.TemporaryDirectory() as d:
            root = fresh(d)
            cli.install_packs(root, ["co", "compiler"])
            for q in Data(root).bank().values():
                pub = _public(q)
                for k in ("answer", "explain", "rubric", "verify", "check", "hints"):
                    self.assertNotIn(k, pub)


if __name__ == "__main__":
    unittest.main()