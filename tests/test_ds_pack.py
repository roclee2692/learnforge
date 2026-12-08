"""ds 学科包 + pipeline 接入测试：安装/满分/验算、count=120 压力、图置换去重。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, pipeline as P  # noqa: E402
from learnforge.grade import verify  # noqa: E402
from learnforge.store import Data  # noqa: E402


def repo(tmp, packs=("ds",)):
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


class DsPack(unittest.TestCase):
    def test_install_and_seed(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            qs = [q for q in data.bank().values() if q["id"].startswith("ds-")]
            self.assertEqual(len(qs), 20)
            self.assertEqual(sum(q["score"] for q in qs), 100)
            ver = [q for q in qs if q.get("verify")]
            self.assertGreaterEqual(len(ver), 7)
            for q in ver:
                self.assertTrue(verify(data, q)["ok"], q["id"])

    def test_default_install_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir(); (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            self.assertEqual(cli.install_packs(root), ["db", "os"])


class DsPipeline(unittest.TestCase):
    def test_count_120_no_dup_all_verify(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            r = P.generate_questions(data, "ds", count=120, seed=42)
            self.assertEqual(len(r["generated"]) + r["skipped"], 120)
            self.assertGreaterEqual(len(r["generated"]), 110)
            params = [q["fingerprint"]["param_hash"] for q in r["generated"]]
            self.assertEqual(len(params), len(set(params)))
            for q in r["generated"]:
                if q.get("verify"):
                    self.assertTrue(verify(data, q)["ok"], q["id"])
            fams = {sp["fn"] for q in r["generated"] for sp in [q.get("verify")] if sp}
            self.assertGreaterEqual(len(fams), 8)

    def test_reproducible(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            a = P.generate_questions(data, "ds", count=15, seed=7)
            b = P.generate_questions(data, "ds", count=15, seed=7)
            self.assertEqual([q["stem"] for q in a["generated"]], [q["stem"] for q in b["generated"]])

    def test_graph_permutation_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("ds", "cn"))
            q1 = {"pack": "ds", "type": "calc", "concept": ["ds.graph.mst"], "stem": "MST",
                  "answer": {"total": 3},
                  "verify": {"fn": "ds.mst_aoe", "args": {"nodes": ["a", "b", "c"],
                            "edges": [["a", "b", 1], ["b", "c", 2]], "algo": "prim"},
                            "pick": {"total": "total_weight"}}}
            q2 = {"pack": "ds", "type": "calc", "concept": ["ds.graph.mst"], "stem": "MST 置换",
                  "answer": {"total": 3},
                  "verify": {"fn": "ds.mst_aoe", "args": {"nodes": ["x", "y", "z"],
                            "edges": [["x", "y", 1], ["y", "z", 2]], "algo": "prim"},
                            "pick": {"total": "total_weight"}}}
            self.assertEqual(P.fingerprint_question(q1)["param_hash"],
                             P.fingerprint_question(q2)["param_hash"])
            # 边权实质不同 → 不碰撞
            q3 = dict(q2)
            q3["verify"] = {"fn": "ds.mst_aoe", "args": {"nodes": ["x", "y", "z"],
                           "edges": [["x", "y", 1], ["y", "z", 5]], "algo": "prim"},
                           "pick": {"total": "total_weight"}}
            self.assertNotEqual(P.fingerprint_question(q1)["param_hash"],
                                P.fingerprint_question(q3)["param_hash"])


if __name__ == "__main__":
    unittest.main()