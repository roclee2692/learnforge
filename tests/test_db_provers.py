"""DB 机械证明器测试：canonical_cover/candidate_keys_proof/chase_proof 与既有算子对拍 + 轨迹断言。"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge.verifiers import db_algos as db  # noqa: E402
from learnforge import verifiers  # noqa: E402


def rand_fds(rng, n=5):
    attrs = [chr(ord("A") + i) for i in range(n)]
    fds = []
    for _ in range(rng.randint(3, 6)):
        l = "".join(sorted(rng.sample(attrs, rng.randint(1, 2))))
        r = "".join(sorted(rng.sample([a for a in attrs if a not in l], rng.randint(1, 2))))
        fds.append(f"{l}->{r}")
    return "".join(attrs), "; ".join(dict.fromkeys(fds))


class CanonicalCover(unittest.TestCase):
    def test_matches_min_cover(self):
        rng = random.Random(1)
        for _ in range(100):
            R, F = rand_fds(rng)
            cc = db.canonical_cover(F)
            mc = db.min_cover(F)
            self.assertTrue(db.equiv(cc["cover"], mc["cover"])["equivalent"])
            self.assertTrue(cc["trace"])

    def test_textbook(self):
        F = "A->BC; B->C; A->B; AB->C"
        cc = db.canonical_cover(F)
        self.assertEqual(cc["cover"], ["A->B", "B->C"])
        steps = {t["step"] for t in cc["trace"]}
        self.assertIn("split_rhs", steps)
        self.assertIn("remove_redundant_fd", steps)

    def test_extraneous_lhs_trace(self):
        cc = db.canonical_cover("AB->C; A->B")
        self.assertTrue(any(t["step"] == "remove_extraneous_lhs" for t in cc["trace"]))


class CandidateKeys(unittest.TestCase):
    def test_matches_keys(self):
        rng = random.Random(2)
        for _ in range(80):
            R, F = rand_fds(rng)
            proof = db.candidate_keys_proof(R, F)
            self.assertEqual(proof["keys"], db.keys(R, F)["keys"])
            self.assertTrue(proof["trace"])

    def test_textbook(self):
        p = db.candidate_keys_proof("ABCDE", "A->BC; CD->E; B->D; E->A")
        self.assertEqual(p["keys"], ["A", "BC", "CD", "E"])
        self.assertTrue(any(t["step"] == "must_have" for t in p["trace"]))


class ChaseProof(unittest.TestCase):
    def test_matches_lossless(self):
        rng = random.Random(3)
        for _ in range(80):
            R, F = rand_fds(rng, 4)
            cut = rng.randint(2, 3)
            schemas = [R[:cut] + R[-1], R[cut - 1:]]
            proof = db.chase_proof(R, F, schemas)
            self.assertEqual(proof["lossless"], db.lossless(R, F, schemas)["lossless"])
            self.assertTrue(proof["trace"])

    def test_lossless_decomp(self):
        p = db.chase_proof("ABC", "A->B", ["AB", "AC"])
        self.assertTrue(p["lossless"])
        self.assertEqual(p["trace"][0]["step"], "init")
        self.assertEqual(p["trace"][-1]["step"], "result")

    def test_lossy_decomp(self):
        p = db.chase_proof("ABC", "A->B", ["AB", "BC"])
        self.assertFalse(p["lossless"])

    def test_decompose_3nf_lossless(self):
        r = db.decompose_3nf("Sno,Sdept,Mname,Cno,Grade", "Sno->Sdept; Sdept->Mname; Sno,Cno->Grade")
        p = db.chase_proof("Sno,Sdept,Mname,Cno,Grade",
                           "Sno->Sdept; Sdept->Mname; Sno,Cno->Grade", r["schemas"])
        self.assertTrue(p["lossless"])


class Registry(unittest.TestCase):
    def test_registered(self):
        for n in ("db.canonical_cover", "db.candidate_keys_proof", "db.chase_proof"):
            self.assertIn(n, verifiers.REGISTRY)


if __name__ == "__main__":
    unittest.main()