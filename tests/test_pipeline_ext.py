"""co / compiler 接入 pipeline：同构指纹重命名不变、变参可分、蓝图槽位、多 seed、count=100 压力。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, pipeline as P  # noqa: E402
from learnforge.grade import verify  # noqa: E402
from learnforge.store import Data  # noqa: E402


def make_repo(tmp):
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, ["os", "db", "cn", "co", "compiler"])
    return root, Data(root)


class FingerprintExt(unittest.TestCase):
    def test_pipeline_register_rename(self):
        i1 = [{"dst": "R1", "src": ["R2", "R3"], "op": "add"}, {"dst": "R4", "src": ["R1", "R5"], "op": "add"}]
        i2 = [{"dst": "X", "src": ["Y", "Z"], "op": "add"}, {"dst": "W", "src": ["X", "V"], "op": "add"}]
        q1 = {"type": "calc", "stem": "流水线", "answer": {"total_cycles": 6},
              "verify": {"fn": "co.pipeline", "args": {"instructions": i1, "forwarding": True}}}
        q2 = {"type": "calc", "stem": "流水线", "answer": {"total_cycles": 6},
              "verify": {"fn": "co.pipeline", "args": {"instructions": i2, "forwarding": True}}}
        self.assertEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q2)["param_hash"])
        i3 = [{"dst": "R1", "src": ["R2", "R3"], "op": "load"}, {"dst": "R4", "src": ["R1", "R5"], "op": "add"}]
        q3 = {"type": "calc", "stem": "流水线", "answer": {"total_cycles": 7},
              "verify": {"fn": "co.pipeline", "args": {"instructions": i3, "forwarding": True}}}
        self.assertNotEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q3)["param_hash"])

    def test_regex_alphabet_rename(self):
        q1 = {"type": "calc", "stem": "DFA", "answer": {"min_dfa_states": 4},
              "verify": {"fn": "compiler.regex_dfa", "args": {"regex": "(a|b)*abb", "input": "aabb"}}}
        q2 = {"type": "calc", "stem": "DFA", "answer": {"min_dfa_states": 4},
              "verify": {"fn": "compiler.regex_dfa", "args": {"regex": "(x|y)*xyy", "input": "xxyy"}}}
        self.assertEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q2)["param_hash"])

    def test_grammar_rename(self):
        g1 = {"S": ["A B"], "A": ["a A", "ε"], "B": ["b", "ε"]}
        g2 = {"X": ["Y Z"], "Y": ["p Y", "ε"], "Z": ["q", "ε"]}
        q1 = {"type": "calc", "stem": "FIRST", "answer": {"FIRST_S": ["a", "ε"]},
              "verify": {"fn": "compiler.first_follow", "args": {"grammar": g1, "start": "S"}}}
        q2 = {"type": "calc", "stem": "FIRST", "answer": {"FIRST_S": ["p", "ε"]},
              "verify": {"fn": "compiler.first_follow", "args": {"grammar": g2, "start": "X"}}}
        self.assertEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q2)["param_hash"])
        g3 = {"S": ["A B"], "A": ["a A", "ε"], "B": ["b", "c", "ε"]}  # 结构变化
        q3 = {"type": "calc", "stem": "FIRST", "answer": {"FIRST_S": ["a", "ε"]},
              "verify": {"fn": "compiler.first_follow", "args": {"grammar": g3, "start": "S"}}}
        self.assertNotEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q3)["param_hash"])

    def test_tac_rename(self):
        q1 = {"type": "calc", "stem": "DAG", "answer": {"eliminated": 1},
              "verify": {"fn": "compiler.dataflow_dag", "args": {"tac": ["t1 = a + b", "t2 = a + b"]}}}
        q2 = {"type": "calc", "stem": "DAG", "answer": {"eliminated": 1},
              "verify": {"fn": "compiler.dataflow_dag", "args": {"tac": ["u1 = x + y", "u2 = x + y"]}}}
        self.assertEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q2)["param_hash"])


class GenerateExt(unittest.TestCase):
    def test_stress_100_both(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            for pack, min_fams in (("co", 6), ("compiler", 5)):
                r = P.generate_questions(data, pack, count=100, seed=42)
                self.assertEqual(len(r["generated"]) + r["skipped"], 100)
                self.assertGreaterEqual(len(r["generated"]), 90)
                fams = {sp["fn"] for q in r["generated"] for sp in
                        (q.get("verify") if isinstance(q.get("verify"), list) else [q.get("verify")]) if sp}
                self.assertGreaterEqual(len(fams), min_fams, f"{pack}: {fams}")
                params = [q["fingerprint"]["param_hash"] for q in r["generated"]]
                self.assertEqual(len(params), len(set(params)))  # 不重
                for q in r["generated"]:
                    if q.get("verify") or q["type"] == "sql":
                        self.assertTrue(verify(data, q)["ok"], q["id"])
                st = r["stats"]
                self.assertEqual(sum(st["target_slots"].values()), 100)
                for key in ("target_distribution", "target_slots", "actual_distribution",
                            "allocation_deviation", "shortfall_reasons"):
                    self.assertIn(key, st)

    def test_reproducible_and_seed_sensitive(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            for pack in ("co", "compiler"):
                a = P.generate_questions(data, pack, count=15, seed=7)
                b = P.generate_questions(data, pack, count=15, seed=7)
                c = P.generate_questions(data, pack, count=15, seed=8)
                self.assertEqual([q["stem"] for q in a["generated"]], [q["stem"] for q in b["generated"]])
                self.assertNotEqual([q["stem"] for q in a["generated"]], [q["stem"] for q in c["generated"]])

    def test_save_and_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.generate_questions(data, "co", count=8, seed=3, save=True, paper="drill")
            self.assertEqual(len(r["saved_ids"]), 8)
            bank = data.bank()
            for qid in r["saved_ids"]:
                self.assertEqual(bank[qid]["source"], "gen")
                self.assertIn("fingerprint", bank[qid])
            r2 = P.generate_questions(data, "co", count=8, seed=3)
            old = {q["fingerprint"]["param_hash"] for q in r["generated"]}
            new = {q["fingerprint"]["param_hash"] for q in r2["generated"]}
            self.assertFalse(old & new)

    def test_concepts_filter(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.generate_questions(data, "compiler", count=6, seed=2, concepts=["compiler.lex.dfa"])
            self.assertTrue(all(q["concept"] == ["compiler.lex.dfa"] for q in r["generated"]))

    def test_blueprint_from_generated_real(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            # 仅 seed 样本（include_seed）
            bp = P.build_blueprint(data, "co", include_seed=True)
            self.assertEqual(bp["sample_size"], 20)
            self.assertAlmostEqual(sum(bp["weights"].values()), 1.0, places=4)
            self.assertAlmostEqual(sum(bp["count_weights"].values()), 1.0, places=4)


if __name__ == "__main__":
    unittest.main()