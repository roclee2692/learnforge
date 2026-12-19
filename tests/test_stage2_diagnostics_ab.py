"""Stage 2 门禁：波动体检、双向辛普森悖论、错因收敛、盲测校准、分层显著性技能 A/B。"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import diagnostics  # noqa: E402
from learnforge.store import Data  # noqa: E402


def make_repo(tmp, weights=None, concepts=("test.a", "test.b")):
    root = Path(tmp) / "data"
    (root / "packs" / "test").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    weights = weights or {concepts[0]: 0.9, concepts[1]: 0.1}
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    (root / "packs" / "test" / "pack.yaml").write_text("name: Test Pack\nmode: exam\n", encoding="utf-8")
    ch = {"chapters": [{"id": "c1", "name": "第一章",
                        "concepts": [{"id": c, "name": c, "prereq": []} for c in concepts]}]}
    (root / "packs" / "test" / "map.yaml").write_text(json.dumps(ch, ensure_ascii=False), encoding="utf-8")
    (root / "packs" / "test" / "blueprint.yaml").write_text(
        json.dumps({"weights": weights, "types": {}}, ensure_ascii=False), encoding="utf-8")
    return root


def add_question(root, qid, concept, difficulty):
    q = {"id": qid, "pack": "test", "concept": [concept], "type": "choice",
         "score": 1, "stem": qid, "options": {"A": "x", "B": "y"}, "answer": "A",
         "difficulty": {"est": difficulty}, "source": "gen"}
    with (root / "bank" / "test.gen.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(q, ensure_ascii=False) + "\n")


def add_attempt(root, qid, day_offset, score=1.0, seconds=20, skill_id=None, base=(2026, 1, 1)):
    t = (datetime(*base) + timedelta(days=day_offset, hours=9)).isoformat()
    rec = {"t": t, "q": qid, "score": score, "seconds": seconds, "hints_used": 0}
    if skill_id:
        rec["skill_id"] = skill_id
    with (root / "ledger" / "attempts.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def add_error(root, qid, day_offset, cause, concept=None, base=(2026, 1, 1)):
    t = (datetime(*base) + timedelta(days=day_offset, hours=10)).isoformat()
    rec = {"t": t, "q": qid, "cause": cause, "event": "open"}
    if concept:
        rec["concept"] = [concept]
    with (root / "ledger" / "errors.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


class TrajectoryTests(unittest.TestCase):
    def test_fake_rise(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.8)
            add_question(root, "test-b-1", "test.b", 0.2)
            # 前半程：大量高权重难题低分 + 一个低权重题低分
            for i in range(50):
                add_attempt(root, "test-a-1", i % 5, 0.0)
            add_attempt(root, "test-b-1", 0, 0.0)
            # 后半程：只做一道高权重题 + 大量低权重简单熟题满分
            add_attempt(root, "test-a-1", 6, 0.5)
            for i in range(50):
                add_attempt(root, "test-b-1", 6 + i % 5, 1.0)
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test", verify_index=True)
            self.assertEqual(tr["topic_mix_bias"]["direction"], "fake_rise")
            self.assertGreater(tr["topic_mix_bias"]["observed_delta"], 0.05)
            self.assertLess(tr["topic_mix_bias"]["adjusted_delta"],
                            tr["topic_mix_bias"]["observed_delta"] - 0.05)
            self.assertIn("虚高", tr["topic_mix_bias"]["explanation"])
            self.assertEqual(tr["data_source"], "index")
            self.assertTrue(tr["index_equivalent"])

    def test_fake_drop(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.8)
            add_question(root, "test-b-1", "test.b", 0.2)
            # 前半程：一道高权重题 + 大量低权重简单题高分
            add_attempt(root, "test-a-1", 0, 0.0)
            for i in range(50):
                add_attempt(root, "test-b-1", i % 5, 0.9)
            # 后半程：大量高权重难题中等分 + 一道低权重题零分
            for i in range(50):
                add_attempt(root, "test-a-1", 6 + i % 5, 0.5)
            add_attempt(root, "test-b-1", 6, 0.0)
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test", verify_index=True)
            self.assertEqual(tr["topic_mix_bias"]["direction"], "fake_drop")
            self.assertLess(tr["topic_mix_bias"]["observed_delta"], -0.05)
            self.assertGreater(tr["topic_mix_bias"]["adjusted_delta"],
                               tr["topic_mix_bias"]["observed_delta"] + 0.05)
            self.assertIn("掩盖", tr["topic_mix_bias"]["explanation"])

    def test_rolling_floor_median_iqr_and_topic_floors(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            add_question(root, "test-b-1", "test.b", 0.5)
            seq = [(0, 1.0), (1, 0.0), (2, 0.5), (3, 1.0), (4, 0.25)]
            for day, score in seq:
                add_attempt(root, "test-a-1", day, score)
            add_attempt(root, "test-b-1", 4, 1.0)
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test", window=3)
            self.assertEqual(len(tr["days"]), 5)
            self.assertEqual(tr["rolling_floor"], min(x["accuracy"] for x in tr["days"][-3:]))
            self.assertGreaterEqual(tr["band_spread"], tr["rolling_floor"])
            self.assertEqual(tr["topic_floors"]["test.b"], 1.0)
            self.assertEqual(tr["topic_floors"]["test.a"], 0.0)

    def test_index_and_jsonl_numerically_identical(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.4)
            for i in range(20):
                add_attempt(root, "test-a-1", i % 6, 0.7 if i % 2 else 0.3)
            data = Data(root)
            a = diagnostics.compute_trajectory(data, "test")
            b = diagnostics.compute_trajectory(data, "test", verify_index=True)
            for key in ("observed_accuracy", "adjusted_accuracy", "rolling_floor",
                        "rolling_median", "band_spread", "topic_floors", "days"):
                self.assertEqual(a[key], b[key])

    def test_error_convergence_statuses(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            add_question(root, "test-b-1", "test.b", 0.5)
            # hidden_progress：硬缺口下降、执行失误上升
            for day in range(10):
                add_attempt(root, "test-a-1", day, 0.8)
                add_attempt(root, "test-b-1", day, 0.8)
                if day < 5:
                    add_error(root, "test-a-1", day, "concept")
                    add_error(root, "test-b-1", day, "confusion")
                else:
                    add_error(root, "test-a-1", day, "reading")
                    add_error(root, "test-b-1", day, "calc")
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test")
            self.assertEqual(tr["error_convergence"]["status"], "hidden_progress")
            self.assertLess(tr["error_convergence"]["hard_gap_slope"], 0)
            self.assertGreater(tr["error_convergence"]["execution_slope"], 0)

        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            for day in range(10):
                add_attempt(root, "test-a-1", day, 0.8)
                if day < 5:
                    add_error(root, "test-a-1", day, "concept")
                    add_error(root, "test-a-1", day, "reading")
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test")
            self.assertEqual(tr["error_convergence"]["status"], "improving")

        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            for day in range(10):
                add_attempt(root, "test-a-1", day, 0.8)
                add_error(root, "test-a-1", day, "concept")
                add_error(root, "test-a-1", day, "reading")
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test")
            self.assertEqual(tr["error_convergence"]["status"], "plateau")

        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            for day in range(10):
                add_attempt(root, "test-a-1", day, 0.8)
                if day >= 5:
                    add_error(root, "test-a-1", day, "concept")
                else:
                    add_error(root, "test-a-1", day, "reading")
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test")
            self.assertEqual(tr["error_convergence"]["status"], "volatile")

    def test_calibration_over_and_underconfident(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            add_question(root, "test-b-1", "test.b", 0.5)
            for i in range(8):
                add_attempt(root, "test-a-1", i, 1.0)
                add_attempt(root, "test-b-1", i, 1.0)
            (root / "ledger" / "holdout.jsonl").write_text(
                json.dumps({"q": "test-a-1", "score": 0.2}) + "\n", encoding="utf-8")
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test")
            self.assertEqual(tr["calibration_alert"]["status"], "overconfident")
            self.assertGreater(tr["calibration_alert"]["diff"], 15)

        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            add_question(root, "test-b-1", "test.b", 0.5)
            for i in range(8):
                add_attempt(root, "test-a-1", i, 0.0)
                add_attempt(root, "test-b-1", i, 0.0)
            (root / "ledger" / "holdout.jsonl").write_text(
                json.dumps({"q": "test-a-1", "score": 1.0}) + "\n", encoding="utf-8")
            data = Data(root)
            tr = diagnostics.compute_trajectory(data, "test")
            self.assertEqual(tr["calibration_alert"]["status"], "underconfident")
            self.assertLess(tr["calibration_alert"]["diff"], -15)

        # 预测分与盲测实得分接近 → ok（覆盖 ±15 死区）
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            add_question(root, "test-b-1", "test.b", 0.5)
            for i in range(8):
                add_attempt(root, "test-a-1", i, 1.0 if i % 2 else 0.5)
                add_attempt(root, "test-b-1", i, 1.0 if i % 2 else 0.5)
            data = Data(root)
            predicted = diagnostics.compute_trajectory(data, "test")["calibration_alert"]["predicted_score"]
            (root / "ledger" / "holdout.jsonl").write_text(
                json.dumps({"q": "test-a-1", "score": predicted / 100}) + "\n", encoding="utf-8")
            tr = diagnostics.compute_trajectory(Data(root), "test")
            self.assertEqual(tr["calibration_alert"]["status"], "ok")
            self.assertLessEqual(abs(tr["calibration_alert"]["diff"]), 1)


class SkillABTests(unittest.TestCase):
    def _ab_repo(self, d, skill_scores, base_scores, days=10):
        root = make_repo(d)
        add_question(root, "test-a-1", "test.a", 0.1)
        add_question(root, "test-b-1", "test.b", 0.9)
        for i, s in enumerate(skill_scores):
            add_attempt(root, "test-a-1" if i % 2 == 0 else "test-b-1", i % days, s,
                        skill_id="good")
        for i, s in enumerate(base_scores):
            add_attempt(root, "test-a-1" if i % 2 == 0 else "test-b-1", i % days, s,
                        skill_id="baseline")
        return root, Data(root)

    def test_retention_median_and_utility_formula(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            add_question(root, "test-b-1", "test.b", 0.5)
            for q in ("test-a-1", "test-b-1"):
                add_attempt(root, q, 0, 1.0, seconds=20, skill_id="s1")
                add_attempt(root, q, 7, 1.0, seconds=20, skill_id="s1")
                add_attempt(root, q, 14, 1.0, seconds=20, skill_id="s1")
            data = Data(root)
            r = diagnostics.evaluate_skills_from_ledger(data, "test", seed=42)
            s = r["skills"]["s1"]
            self.assertEqual(s["accuracy"], 1.0)
            self.assertEqual(s["retention_7d"], 1.0)
            self.assertEqual(s["retention_14d"], 1.0)
            self.assertEqual(s["retention_source"], "empirical")
            self.assertEqual(s["median_seconds"], 20.0)
            expected = 0.45 * 1.0 + 0.20 * 1.0 + 0.10 * 1.0 + 0.25 * 1.0
            self.assertAlmostEqual(s["utility"], expected, places=4)

    def test_large_sample_stratified_winner_deterministic(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._ab_repo(d, [1.0] * 24, [0.5] * 24)
            r1 = diagnostics.evaluate_skills_from_ledger(data, "test", seed=42)
            r2 = diagnostics.evaluate_skills_from_ledger(Data(root), "test", seed=42)
            self.assertEqual(json.dumps(r1, sort_keys=True, ensure_ascii=False),
                             json.dumps(r2, sort_keys=True, ensure_ascii=False))
            good = r1["skills"]["good"]
            self.assertEqual(good["ab"]["conclusion"], "winner")
            self.assertGreater(good["ab"]["ci95"][0], 0)
            self.assertLess(good["ab"]["p_adjusted"], 0.05)
            self.assertAlmostEqual(good["ab"]["effect"], 0.5, places=4)
            self.assertEqual(good["lifecycle"], "promote")

    def test_difficulty_confounding_removed_by_stratification(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.1)
            add_question(root, "test-b-1", "test.b", 0.9)
            # 技能只做简单题且 0.5；基线简单题 0.5、难题 0.0。
            # 朴素汇总差 = 0.5 - 0.25 = 0.25；按难度分层后同层差 = 0。
            for i in range(24):
                add_attempt(root, "test-a-1", i % 10, 0.5, skill_id="easy_only")
            for i in range(12):
                add_attempt(root, "test-a-1", i % 10, 0.5, skill_id="baseline")
                add_attempt(root, "test-b-1", i % 10, 0.0, skill_id="baseline")
            data = Data(root)
            r = diagnostics.evaluate_skills_from_ledger(data, "test", seed=7)
            s = r["skills"]["easy_only"]
            self.assertAlmostEqual(s["ab"]["effect"], 0.0, places=4)
            self.assertEqual(s["ab"]["conclusion"], "inconclusive")

    def test_small_sample_inconclusive(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            for i in range(5):
                add_attempt(root, "test-a-1", i, 1.0, skill_id="tiny")
            for i in range(24):
                add_attempt(root, "test-a-1", i % 10, 0.5, skill_id="baseline")
            data = Data(root)
            r = diagnostics.evaluate_skills_from_ledger(data, "test")
            tiny = r["skills"]["tiny"]
            self.assertEqual(tiny["ab"]["conclusion"], "inconclusive")
            self.assertEqual(tiny["lifecycle"], "inconclusive")
            self.assertIn("门禁", tiny["ab"]["reason"])

    def test_negative_effect_deprecated(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            add_question(root, "test-a-1", "test.a", 0.5)
            for i in range(24):
                add_attempt(root, "test-a-1", i % 10, 0.0, skill_id="bad")
                add_attempt(root, "test-a-1", i % 10, 1.0, skill_id="baseline")
            data = Data(root)
            r = diagnostics.evaluate_skills_from_ledger(data, "test", seed=3)
            bad = r["skills"]["bad"]
            self.assertLess(bad["ab"]["effect"], 0)
            self.assertEqual(bad["lifecycle"], "deprecated")


if __name__ == "__main__":
    unittest.main()