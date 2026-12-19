"""Human Skill 测试：经验校验、技能版本化/回滚、确定性效用公式、DAG 学习规划、红线不触碰。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, human_skill as H, model  # noqa: E402
from learnforge.store import Data, LFError  # noqa: E402


def make_repo(tmp, packs=("os",)):
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


def exp(**kw):
    base = {"kind": "method", "evidence_level": "high", "title": "先画甘特图再算周转",
            "summary": "调度题先画甘特图，逐段标时间，最后列表算周转/等待。",
            "source": "学长经验（多次实测）", "applicability": "OS 调度计算题",
            "concepts": ["os.sched.algos"]}
    base.update(kw)
    return base


class Experience(unittest.TestCase):
    def test_add_and_persist(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r1 = H.add_experience(data, "os", exp())
            r2 = H.add_experience(data, "os", exp(kind="pitfall", title="RR 新到进程排队口径"))
            self.assertEqual((r1["id"], r2["id"]), ("exp-0001", "exp-0002"))
            data2 = Data(root)  # 重启持久化
            self.assertEqual(len(H.experiences(data2, "os")), 2)

    def test_validation(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            for bad in (exp(kind="story"), exp(evidence_level="certain"), exp(title=""),
                        exp(summary=None), exp(source=""), exp(applicability=" "),
                        exp(concepts=["os.nope"]), exp(concepts="os.sched.algos")):
                with self.assertRaises(LFError):
                    H.add_experience(data, "os", bad)
            with self.assertRaises(LFError):
                H.add_experience(data, "nosuch", exp())


class SkillVersions(unittest.TestCase):
    def test_compile_filters_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            H.add_experience(data, "os", exp())                                   # high
            H.add_experience(data, "os", exp(evidence_level="anecdotal", title="道听途说"))
            H.add_experience(data, "os", exp(evidence_level="low", title="孤证"))
            r = H.compile_skill(data, "os", {"id": "sched-drill", "title": "调度三步法",
                                             "steps": ["画甘特图", "列表", "求均值"]})
            self.assertEqual(r["version"], 1)
            self.assertEqual(r["experience_ids"], ["exp-0001"])  # 默认 medium 以上

    def test_version_increment_and_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            H.add_experience(data, "os", exp())
            H.compile_skill(data, "os", {"id": "s1", "title": "v1", "steps": ["a"]})
            H.compile_skill(data, "os", {"id": "s1", "title": "v2", "steps": ["b"]})
            card = H._load_skill(data, "os", "s1")
            self.assertEqual(card["current_version"], 2)
            self.assertEqual(len(card["versions"]), 2)
            r = H.rollback_skill(data, "os", "s1", 1)
            self.assertEqual(r["rolled_back_from"], 1)
            self.assertEqual(r["version"], 3)
            card = H._load_skill(data, "os", "s1")
            self.assertEqual(len(card["versions"]), 3)          # 不删历史
            self.assertEqual(card["versions"][-1]["steps"], ["a"])
            self.assertEqual(card["title"], "v1")
            with self.assertRaises(LFError):
                H.rollback_skill(data, "os", "s1", 99)

    def test_explicit_ids_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            H.add_experience(data, "os", exp(evidence_level="low"))
            r = H.compile_skill(data, "os", {"id": "s2", "title": "低证据也要用",
                                             "experience_ids": ["exp-0001"]})
            self.assertEqual(r["experience_ids"], ["exp-0001"])
            with self.assertRaises(LFError):
                H.compile_skill(data, "os", {"id": "s3", "title": "x", "experience_ids": ["exp-9999"]})
            with self.assertRaises(LFError):
                H.compile_skill(data, "os", {"title": "没有可用经验"})


class Utility(unittest.TestCase):
    def test_deterministic_formula(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            H.add_experience(data, "os", exp())
            H.compile_skill(data, "os", {"id": "s1", "title": "t"})
            o = {"accuracy": 0.9, "duration_min": 20, "retention_days": 14, "transfer_ok": True,
                 "cost_note": "一次练习"}
            r = H.record_skill_outcome(data, "os", "s1", o)
            want = round(0.4 * 0.9 + 0.2 * (14 / 30) + 0.2 * 1 + 0.2 * 1, 4)
            self.assertEqual(r["outcome_utility"], want)
            self.assertEqual(r["status"], "active")
            r2 = H.record_skill_outcome(data, "os", "s1", o)
            self.assertEqual(r2["utility_score"], want)  # 均值稳定

    def test_status_evolution(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            H.add_experience(data, "os", exp())
            H.compile_skill(data, "os", {"id": "s1", "title": "t"})
            mid = {"accuracy": 0.6, "duration_min": 40, "retention_days": 5, "transfer_ok": False}
            r = H.record_skill_outcome(data, "os", "s1", mid)
            self.assertEqual(r["status"], "needs_revision")
            low = {"accuracy": 0.2, "duration_min": 90, "retention_days": 1, "transfer_ok": False}
            for _ in range(5):
                r = H.record_skill_outcome(data, "os", "s1", low)
            self.assertEqual(r["status"], "deprecated")
            notes = (root / "learner" / "teaching-notes.md").read_text(encoding="utf-8")
            self.assertIn("needs_revision", notes)
            self.assertIn("deprecated", notes)

    def test_outcome_validation(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            H.add_experience(data, "os", exp())
            H.compile_skill(data, "os", {"id": "s1", "title": "t"})
            base = {"accuracy": 0.8, "duration_min": 20, "retention_days": 7, "transfer_ok": True}
            for bad in (dict(base, accuracy=1.5), dict(base, duration_min=0),
                        dict(base, retention_days=-1), dict(base, transfer_ok="yes")):
                with self.assertRaises(LFError):
                    H.record_skill_outcome(data, "os", "s1", bad)
            with self.assertRaises(LFError):
                H.record_skill_outcome(data, "os", "nope", base)

    def test_redlines_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            hd = root / "holdout"
            hd.mkdir()
            (hd / "os-final.jsonl").write_text('{"id":"os-h-1","stem":"盲测原题"}\n', encoding="utf-8")
            before_holdout = (hd / "os-final.jsonl").read_bytes()
            before_causes = dict(model.CAUSES)
            H.add_experience(data, "os", exp())
            H.compile_skill(data, "os", {"id": "s1", "title": "t"})
            H.record_skill_outcome(data, "os", "s1",
                                   {"accuracy": 0.1, "duration_min": 90, "retention_days": 0,
                                    "transfer_ok": False})
            H.rollback_skill(data, "os", "s1", 1)
            H.build_study_plan(data, "os", minutes=30)
            self.assertEqual((hd / "os-final.jsonl").read_bytes(), before_holdout)
            self.assertEqual(model.CAUSES, before_causes)


class StudyPlan(unittest.TestCase):
    def setUp(self):
        self._old_now = os.environ.get("LF_NOW")

    def tearDown(self):
        if self._old_now is None:
            os.environ.pop("LF_NOW", None)
        else:
            os.environ["LF_NOW"] = self._old_now

    def test_arbitrary_domain_dag_order(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir()
            (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            pk = root / "packs" / "python"
            pk.mkdir()
            (pk / "pack.yaml").write_text("name: Python 工程\nmode: growth\n", encoding="utf-8")
            (pk / "map.yaml").write_text(
                "chapters:\n  - id: py.basics\n    name: 基础\n    concepts:\n"
                "      - {id: py.basic, name: 语法基础}\n"
                "      - {id: py.func, name: 函数, prereq: [py.basic]}\n"
                "      - {id: py.oop, name: 面向对象, prereq: [py.func]}\n", encoding="utf-8")
            (pk / "blueprint.yaml").write_text("weights: {py.basic: 1, py.func: 2, py.oop: 3}\n",
                                               encoding="utf-8")
            data = Data(root)
            plan = H.build_study_plan(data, "python", minutes=60)
            self.assertEqual(plan["pack"], "python")
            acts = plan["next_actions"]
            ids = [a["concept"] for a in acts]
            self.assertEqual(ids, ["py.basic", "py.func"])  # 预算 60 只够两个 25 分钟任务
            self.assertLess(ids.index("py.basic"), ids.index("py.func"))
            func = next(a for a in acts if a["concept"] == "py.func")
            self.assertEqual(func["prereq_first"], ["py.basic"])
            self.assertLessEqual(plan["planned_minutes"], 60)
            for key in ("prior_experiences", "bottlenecks", "recommended_skills", "review_tasks", "next_actions"):
                self.assertIn(key, plan)

    def test_review_from_real_attempts_and_fsrs(self):
        os.environ["LF_NOW"] = "2026-03-01T10:00"
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            (root / "ledger").mkdir(exist_ok=True)
            (root / "ledger" / "attempts.jsonl").write_text(
                json.dumps({"t": "2026-01-01T10:00", "q": "os-seed-0001", "mode": "quiz",
                            "correct": True, "score": 1.0, "hints_used": 0}) + "\n", encoding="utf-8")
            (root / "ledger" / "errors.jsonl").write_text("", encoding="utf-8")
            plan = H.build_study_plan(data, "os", minutes=45)
            self.assertTrue(plan["review_tasks"])
            top = plan["review_tasks"][0]
            self.assertEqual(top["concept"], "os.proc.state")
            self.assertLess(top["r_now"], 0.5)  # 两个月没复习，FSRS 保持率低
            self.assertLessEqual(plan["planned_minutes"], 45)

    def test_experiences_and_skills_in_plan(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            H.add_experience(data, "os", exp())
            H.add_experience(data, "os", exp(kind="pitfall", evidence_level="anecdotal", title="低证据"))
            H.compile_skill(data, "os", {"id": "s1", "title": "调度三步法", "concepts": ["os.sched.algos"]})
            H.record_skill_outcome(data, "os", "s1",
                                   {"accuracy": 0.95, "duration_min": 15, "retention_days": 20,
                                    "transfer_ok": True})
            plan = H.build_study_plan(data, "os", minutes=60)
            self.assertEqual([e["id"] for e in plan["prior_experiences"]], ["exp-0001"])
            self.assertEqual(plan["recommended_skills"][0]["skill_id"], "s1")
            self.assertGreater(plan["recommended_skills"][0]["utility_score"], 0.7)

    def test_bad_minutes(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            with self.assertRaises(LFError):
                H.build_study_plan(data, "os", minutes=0)


if __name__ == "__main__":
    unittest.main()