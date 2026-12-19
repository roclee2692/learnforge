"""变异杀伤精确探针 V：os/book/planner_exact/human_skill 残余缺口 decisive 断言。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import book as B, planner_exact as PE, human_skill as H  # noqa: E402
from learnforge.verifiers import os_algos as OS  # noqa: E402
from learnforge.store import Data  # noqa: E402


def repo(tmp, packs=("os",)):
    from learnforge import cli
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


class OsGap(unittest.TestCase):
    def test_banker_after_request_need_exact(self):
        r = OS.banker([3, 3, 2], [[7, 5, 3], [3, 2, 2], [9, 0, 2], [2, 2, 2], [4, 3, 3]],
                      [[0, 1, 0], [2, 0, 0], [3, 0, 2], [2, 1, 1], [0, 0, 2]],
                      request={"proc": 1, "vec": [1, 0, 2]})
        self.assertEqual(r["after_request"]["need"][1], [0, 2, 0])
        self.assertEqual(r["after_request"]["available"], [2, 3, 0])

    def test_addr_frame_exact(self):
        r = OS.addr_translate(1024, {"0": 2, "1": 3, "2": 1, "3": 6}, 2500)
        self.assertEqual(r["frame"], 1)
        self.assertEqual(r["physical"], 1476)

    def test_clock_faults_exact(self):
        refs = [7, 0, 1, 2, 0, 3, 0, 4, 2, 3, 0, 3, 2]
        self.assertEqual(OS.page_replace(3, refs, "CLOCK")["faults"], 9)


class BookGap3(unittest.TestCase):
    def test_add_default_offset(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            md = Path(d) / "b.md"
            md.write_text("# 第一章\n\n银行家算法内容足够长。\n", encoding="utf-8")
            B.add(data, "os", str(md))  # 不传 offset，用默认 0
            self.assertEqual(B.toc(data, "os")[0]["page"], 1)

    def test_add_heading_page_count(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            md = Path(d) / "b.md"
            md.write_text("# 甲\n\n内容甲足够长。\n\n# 乙\n\n内容乙足够长。\n", encoding="utf-8")
            r = B.add(data, "os", str(md))
            self.assertEqual(r["pages"], 2)  # 标题切分得 2 页（段落切分会得 4 页）

    def test_find_score_exact(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            bd = root / "packs" / "os" / "book"; bd.mkdir(parents=True)
            import json
            (bd / "b.pages.jsonl").write_text(
                json.dumps({"pdf_page": 1, "page": 1, "text": "银行家算法用于避免死锁。"}) + "\n", encoding="utf-8")
            s1 = B.find(data, "os", "银行家")[0]["score"]
            # 改变语料长度会改变 BM25 分数（avg 参与计算）
            (bd / "b.pages.jsonl").write_text(
                json.dumps({"pdf_page": 1, "page": 1, "text": "银行家算法用于避免死锁。"}) + "\n" +
                json.dumps({"pdf_page": 2, "page": 2, "text": "额外页面增加很多词元内容。"}) + "\n", encoding="utf-8")
            s2 = B.find(data, "os", "银行家")[0]["score"]
            self.assertNotEqual(s1, s2)


class PlannerGap3(unittest.TestCase):
    def test_nodes_exact_single(self):
        r = PE.exact_plan([{"id": "A", "value": 5, "cost": 3, "prereq": []}], 10)
        self.assertEqual(r["nodes_explored"], 3)

    def test_time_sane(self):
        r = PE.exact_plan([{"id": "A", "value": 5, "cost": 3, "prereq": []}], 10)
        self.assertLess(r["time_s"], 5.0)

    def test_anytime_optimal_with_generous_limit(self):
        items = PE.random_dag(8, 0.2, seed=3)
        r = PE.exact_plan(items, 50, time_limit=10.0)
        self.assertTrue(r["optimal"])

    def test_frac_bound_zero(self):
        self.assertEqual(PE._frac_bound([(5, 3), (2, 1)], 0), 0.0)


class HumanSkillGap3(unittest.TestCase):
    def test_topo_order_full(self):
        cmap = [{"id": "a", "prereq": []}, {"id": "b", "prereq": ["a"]}, {"id": "c", "prereq": ["b"]}]
        self.assertEqual(H._topo_order(cmap), ["a", "b", "c"])

    def test_plan_tiny_budget_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            r = H.build_study_plan(data, "os", minutes=1)
            self.assertTrue(r["review_tasks"] or r["next_actions"])

    def test_compile_no_experiences_raises(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = repo(d)
            with self.assertRaises(Exception):
                H.compile_skill(data, "os", {"id": "x", "title": "t"})


if __name__ == "__main__":
    unittest.main()