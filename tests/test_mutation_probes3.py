"""变异杀伤精确探针 III：针对存活变异体的测试_gap_补强（精确数值/分支/索引/返回值）。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import fsrs as F, model as M, pipeline as P, store as S, human_skill as H  # noqa: E402
from learnforge import planner_exact as PE, sql_rewrite as SR, book as B  # noqa: E402
from learnforge.verifiers import db_algos as DB, db_sql as SQL, cn_algos as CN, compiler_algos as CP  # noqa: E402
from learnforge.store import Data  # noqa: E402


def repo(tmp, packs=("os",)):
    from learnforge import cli
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\ndefault_minutes: 60\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


class FsrsGap(unittest.TestCase):
    def test_review_difficulty_nonzero_g(self):
        s, d = F.init(F.GOOD)
        # g=4 (EASY): d2 = d - W[6]*(4-3) = d - 0.8975，再均值回归
        _, d_easy = F.review(s, d, 0, F.EASY)
        raw = d - 0.8975 * 1
        expect = 0.031 * F._d0(3) + (1 - 0.031) * raw
        self.assertAlmostEqual(d_easy, min(max(expect, 1), 10), places=9)
        _, d_again = F.review(s, d, 0, F.AGAIN)
        raw2 = d - 0.8975 * (1 - 3)
        expect2 = 0.031 * F._d0(3) + (1 - 0.031) * raw2
        self.assertAlmostEqual(d_again, min(max(expect2, 1), 10), places=9)


class GradeGap(unittest.TestCase):
    def test_num_eq_boundary(self):
        from learnforge import grade as G
        self.assertTrue(G._num_eq(100.5, 100))    # 恰在容差边界 0.5%×100=0.5
        self.assertFalse(G._num_eq(100.5001, 100))
        self.assertTrue(G._num_eq(100.005, 100))

    def test_grade_calc_single_key(self):
        from learnforge import grade as G
        q = {"id": "x", "type": "calc", "answer": {"faults": 3},
             "verify": {"fn": "os.page_replace", "args": {"frames": 3, "refs": [1, 2, 3], "algo": "FIFO"}}}
        r = G.grade(None, q, 3)  # 单键可标量作答
        self.assertTrue(r["correct"])

    def test_grade_calc_check_fn(self):
        from learnforge import grade as G
        q = {"id": "x", "type": "calc", "answer": {"cover": ["A->B", "B->C"]},
             "check": {"cover": {"fn": "db.check_min_cover", "args": {"fds": "A->BC; B->C"}}}}
        self.assertTrue(G.grade(None, q, {"cover": ["A->B", "B->C"]})["correct"])
        self.assertFalse(G.grade(None, q, {"cover": ["A->C"]})["correct"])


class ModelGap(unittest.TestCase):
    def test_causes_severity(self):
        self.assertEqual(M.CAUSES["concept"], 1.0)
        self.assertEqual(M.CAUSES["confusion"], 0.9)
        self.assertEqual(M.CAUSES["time"], 0.3)

    def test_mastery_weak_status(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            (root / "ledger").mkdir(exist_ok=True)
            import json
            (root / "ledger" / "attempts.jsonl").write_text(
                json.dumps({"t": "2026-01-01T10:00", "q": "os-seed-0001", "mode": "quiz",
                            "correct": False, "score": 0.0, "hints_used": 0}) + "\n", encoding="utf-8")
            (root / "ledger" / "errors.jsonl").write_text("", encoding="utf-8")
            m = M.mastery(data)
            self.assertEqual(m["os.proc.state"]["status"], "weak")
            self.assertEqual(m["os.proc.state"]["acc"], 0.0)


class PipelineGap(unittest.TestCase):
    def test_attr_list_branches(self):
        self.assertEqual(P._attr_list("ABC"), ["A", "B", "C"])
        self.assertEqual(P._attr_list("Sno,Cno"), ["Sno", "Cno"])
        self.assertEqual(P._attr_list("Sno"), ["Sno"])
        self.assertEqual(P._attr_list(["A", "B"]), ["A", "B"])

    def test_generate_exact_stems(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("os", "db", "cn"))
            a = P.generate_questions(data, "cn", count=6, seed=11)
            b = P.generate_questions(data, "cn", count=6, seed=11)
            self.assertEqual([q["stem"] for q in a["generated"]], [q["stem"] for q in b["generated"]])
            self.assertEqual([q["answer"] for q in a["generated"]], [q["answer"] for q in b["generated"]])

    def test_index_version_symmetric(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d, ("os", "db", "cn"))
            hd = root / "holdout"; hd.mkdir()
            (hd / "cn-x.jsonl").write_text('{"id":"cn-h-1","type":"judge","concept":["cn.tp.udp"],"stem":"x","answer":true}\n', encoding="utf-8")
            P.reindex_holdout(data, "cn")
            self.assertEqual(P.holdout_status(data, "cn")[0], "fresh")


class PlannerGap(unittest.TestCase):
    def test_nodes_and_time_reported(self):
        items = [{"id": "A", "value": 5, "cost": 3, "prereq": []}]
        r = PE.exact_plan(items, 10)
        self.assertGreaterEqual(r["nodes_explored"], 1)
        self.assertGreaterEqual(r["time_s"], 0.0)

    def test_frac_bound_zero_budget(self):
        self.assertEqual(PE._frac_bound([(5, 3)], 0), 0.0)
        self.assertEqual(PE._frac_bound([(5, 3)], 3), 5)
        self.assertAlmostEqual(PE._frac_bound([(5, 3)], 1.5), 2.5)

    def test_validate_budget_negative(self):
        with self.assertRaises(ValueError):
            PE.exact_plan([{"id": "A", "value": 1, "cost": 1, "prereq": []}], -1)


class StoreGap(unittest.TestCase):
    def test_data_root_env(self):
        with tempfile.TemporaryDirectory() as d:
            os.environ["LF_DATA"] = d
            try:
                self.assertEqual(S.data_root(), Path(d).resolve())
            finally:
                os.environ.pop("LF_DATA", None)

    def test_pack_of_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            self.assertEqual(data.pack_of({"id": "os-real-0001"}), "os")
            self.assertEqual(data.pack_of({"pack": "db", "id": "x"}), "db")

    def test_set_yaml_key_flow_style(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.yaml"
            f.write_text("weights: {a: 1}\n", encoding="utf-8")
            S.set_yaml_key(f, "weights", {"a": 2, "b": 3})
            txt = f.read_text(encoding="utf-8")
            self.assertIn("a: 2", txt)


class CompilerGap(unittest.TestCase):
    def test_start_not_first(self):
        g = {"A": ["a"], "S": ["A"]}
        ff = CP.first_follow(g, "S")
        self.assertEqual(ff["start"], "S")
        self.assertIn("a", ff["first"]["S"])

    def test_left_factor_prefix(self):
        ff = CP.first_follow({"S": ["a b", "a c"]}, "S")
        self.assertTrue(any(t["step"] == "left_factor" for t in ff["trace"]))


class DbGap(unittest.TestCase):
    def test_min_cover_redundant_first(self):
        cc = DB.canonical_cover("A->B; B->C; A->C")
        self.assertEqual(cc["cover"], ["A->B", "B->C"])

    def test_check_decomposition_union(self):
        r = DB.check_decomposition("AB;AC", "ABC", "A->B; B->C")
        self.assertFalse(r["correct"])  # 并集 != R 或无损失败

    def test_run_sql_limit_default(self):
        with tempfile.TemporaryDirectory() as d:
            ds = Path(d) / "d.sql"
            ds.write_text("CREATE TABLE t(a INT); INSERT INTO t VALUES(1),(2),(3);", encoding="utf-8")
            r = SQL.run_sql("SELECT a FROM t", str(ds))
            self.assertEqual(len(r["rows"]), 3)
            r2 = SQL.run_sql("SELECT a FROM t", str(ds), limit=2)
            self.assertEqual(len(r2["rows"]), 2)


class BookGap(unittest.TestCase):
    def test_add_offset_and_name(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            md = Path(d) / "b.md"
            md.write_text("# 标题\n\n银行家算法避免死锁。\n", encoding="utf-8")
            r = B.add(data, "os", str(md), name="mybook", offset=0)
            self.assertEqual(r["book"], "mybook")
            hits = B.find(data, "os", "银行家", k=1)
            self.assertEqual(len(hits), 1)

    def test_find_k_default(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            bd = root / "packs" / "os" / "book"; bd.mkdir(parents=True)
            import json
            lines = [json.dumps({"pdf_page": i, "page": i, "text": f"银行家算法第{i}段内容足够长。"}) for i in range(1, 8)]
            (bd / "b.pages.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.assertEqual(len(B.find(data, "os", "银行家")), 5)  # 默认 k=5


class HumanSkillGap(unittest.TestCase):
    def test_evidence_rank_order(self):
        self.assertGreater(H.EVIDENCE_RANK["high"], H.EVIDENCE_RANK["medium"])
        self.assertGreater(H.EVIDENCE_RANK["medium"], H.EVIDENCE_RANK["low"])
        self.assertGreater(H.EVIDENCE_RANK["low"], H.EVIDENCE_RANK["anecdotal"])

    def test_recent_outcomes_window(self):
        self.assertEqual(H.RECENT_OUTCOMES, 5)

    def test_compile_requires_title(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            with self.assertRaises(S.LFError):
                H.compile_skill(data, "os", {"id": "x"})


if __name__ == "__main__":
    unittest.main()