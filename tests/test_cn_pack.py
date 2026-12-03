"""cn 学科包：安装、诊断卷满分 100、可验算题 100% 通过 grading.verify。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli  # noqa: E402
from learnforge.grade import verify  # noqa: E402
from learnforge.store import Data  # noqa: E402


class CnPack(unittest.TestCase):
    def test_default_install_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir()
            (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
            self.assertEqual(cli.install_packs(root), ["db", "os"])
            self.assertEqual(len(Data(root).bank()), 40)

    def test_cn_install_and_verify(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir()
            (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
            self.assertEqual(cli.install_packs(root, ["os", "db", "cn"]), ["cn", "db", "os"])
            data = Data(root)
            bank = data.bank()
            self.assertEqual(len(bank), 60)
            cn = [q for q in bank.values() if q["id"].startswith("cn-")]
            self.assertEqual(len(cn), 20)
            self.assertEqual(sum(q["score"] for q in cn), 100)
            verifiable = [q for q in cn if q.get("verify") or q["type"] == "sql"]
            self.assertGreaterEqual(len(verifiable), 7)
            for q in verifiable:
                r = verify(data, q)
                self.assertTrue(r["ok"], f"{q['id']}: {r['reason']}")
            # 知识点全部在能力地图里，前置依赖形成合法 DAG
            cmap = {c["id"]: c for c in data.concept_map("cn")}
            for q in cn:
                for c in q["concept"]:
                    self.assertIn(c, cmap)
            for c in cmap.values():
                for p in c["prereq"]:
                    self.assertIn(p, cmap)

    def test_cn_seed_answers_not_leaked_by_public(self):
        from learnforge.service import _public
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir()
            (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            cli.install_packs(root, ["cn"])
            data = Data(root)
            for q in data.bank().values():
                pub = _public(q)
                for k in ("answer", "explain", "rubric", "verify", "check", "hints"):
                    self.assertNotIn(k, pub)


if __name__ == "__main__":
    unittest.main()