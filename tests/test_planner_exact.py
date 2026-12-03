"""精确规划器测试： brute-force 对拍、先修闭包可行性、环检测、anytime 上界有效性。"""
import itertools
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import planner_exact as PE  # noqa: E402


def brute(items, budget):
    by = {it["id"]: it for it in items}
    pre = {it["id"]: set(it.get("prereq", [])) for it in items}
    closure = {}
    for c in by:
        s = set(pre[c])
        changed = True
        while changed:
            changed = False
            for p in list(s):
                if not pre[p] <= s:
                    s |= pre[p]
                    changed = True
        closure[c] = s
    best = 0.0
    ids = list(by)
    for r in range(len(ids) + 1):
        for comb in itertools.combinations(ids, r):
            S = set(comb)
            if any(not closure[c] <= S for c in S):
                continue
            if sum(by[c]["cost"] for c in S) > budget + 1e-9:
                continue
            best = max(best, sum(by[c]["value"] for c in S))
    return best


class ExactPlanner(unittest.TestCase):
    def test_vs_brute_force(self):
        for t in range(150):
            n = random.Random(t).randint(1, 10)
            dens = [0.0, 0.15, 0.3, 0.5, 0.7][t % 5]
            items = PE.random_dag(n, dens, seed=t)
            total = sum(it["cost"] for it in items)
            budget = random.Random(t + 999).randint(1, max(1, total))
            ex = PE.exact_plan(items, budget)
            self.assertAlmostEqual(ex["value"], brute(items, budget), places=6, msg=f"seed {t}")
            self.assertTrue(ex["optimal"])
            self.assertAlmostEqual(ex["gap"], 0.0)

    def test_feasibility_closure(self):
        items = [{"id": "A", "value": 10, "cost": 5, "prereq": []},
                 {"id": "B", "value": 100, "cost": 5, "prereq": ["A"]},
                 {"id": "C", "value": 1, "cost": 1, "prereq": []}]
        r = PE.exact_plan(items, 10)
        self.assertIn("B", r["selected"])
        self.assertIn("A", r["selected"])  # 选 B 必选先修 A
        self.assertEqual(r["value"], 110)

    def test_budget_forces_choice(self):
        items = [{"id": "A", "value": 10, "cost": 5, "prereq": []},
                 {"id": "B", "value": 100, "cost": 5, "prereq": ["A"]},
                 {"id": "C", "value": 60, "cost": 6, "prereq": []}]
        r = PE.exact_plan(items, 6)  # 装不下 A+B(10)，选 C(60)
        self.assertEqual(r["selected"], ["C"])

    def test_empty_and_single(self):
        self.assertEqual(PE.exact_plan([], 10)["value"], 0)
        r = PE.exact_plan([{"id": "X", "value": 5, "cost": 3, "prereq": []}], 2)
        self.assertEqual(r["selected"], [])  # 预算不足
        r = PE.exact_plan([{"id": "X", "value": 5, "cost": 3, "prereq": []}], 3)
        self.assertEqual(r["value"], 5)

    def test_cycle_detected(self):
        with self.assertRaises(ValueError):
            PE.exact_plan([{"id": "A", "value": 1, "cost": 1, "prereq": ["B"]},
                           {"id": "B", "value": 1, "cost": 1, "prereq": ["A"]}], 10)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            PE.exact_plan([{"id": "A", "value": -1, "cost": 1, "prereq": []}], 10)
        with self.assertRaises(ValueError):
            PE.exact_plan([{"id": "A", "value": 1, "cost": 0, "prereq": []}], 10)
        with self.assertRaises(ValueError):
            PE.exact_plan([{"id": "A", "value": 1, "cost": 1, "prereq": ["Z"]}], 10)

    def test_greedy_lower_bound(self):
        for t in range(60):
            items = PE.random_dag(random.Random(t).randint(5, 12), 0.3, seed=2000 + t)
            budget = random.Random(t).randint(10, 150)
            self.assertLessEqual(PE.greedy_plan(items, budget)["value"],
                                 PE.exact_plan(items, budget)["value"] + 1e-6)

    def test_anytime_upper_bound_valid(self):
        items = PE.random_dag(40, 0.3, seed=7)
        budget = 120
        r = PE.exact_plan(items, budget, time_limit=0.05)
        self.assertGreaterEqual(r["upper_bound"] + 1e-6, r["value"])
        # 上界不小于真实最优（用小预算精确解参照不现实，这里验证 ub>=incumbent 且 gap 一致）
        self.assertGreaterEqual(r["gap"], 0.0)
        self.assertLessEqual(r["cost"], budget + 1e-6)


if __name__ == "__main__":
    unittest.main()