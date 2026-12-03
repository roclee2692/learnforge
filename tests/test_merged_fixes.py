"""合并择优修复与扩展算子回归测试（VER-02、VER-09、Human Skill 兼容、额外算子与提示）。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, grade as grading, human_skill as H, pipeline as P, verifiers  # noqa: E402
from learnforge.store import Data  # noqa: E402


def _make_repo(tmp, packs=("os", "db", "cn", "co", "ds")):
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


class MergedBugFixes(unittest.TestCase):
    def test_ver02_banker_rejects_request_exceeding_need_or_available(self):
        fn = verifiers.get("os.check_banker_sequence")
        # Request=[3,0] 超过 P0 的 Need=[2,2] 且超过 Available=[2,2]，绝不可判为安全序列
        r1 = fn(
            ["P0", "P1"],
            available=[2, 2],
            max=[[3, 2], [2, 2]],
            allocation=[[1, 0], [0, 0]],
            request={"proc": 0, "vec": [3, 0]},
        )
        self.assertFalse(r1["correct"])
        self.assertIn("Need", r1["reason"])

        # Request <= Need 但超过 Available，也必须拒绝
        r2 = fn(
            ["P0", "P1"],
            available=[1, 1],
            max=[[3, 2], [2, 2]],
            allocation=[[1, 0], [0, 0]],
            request={"proc": 0, "vec": [2, 0]},
        )
        self.assertFalse(r2["correct"])
        self.assertIn("Available", r2["reason"])

        # 合法且安全的请求应正常通过
        r3 = fn(
            ["P0", "P1"],
            available=[2, 2],
            max=[[3, 2], [2, 2]],
            allocation=[[1, 0], [0, 0]],
            request={"proc": 0, "vec": [1, 0]},
        )
        self.assertTrue(r3["correct"])

    def test_ver09_grade_isolates_bool_from_numeric(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = _make_repo(d, ("os",))
            q_num = {"id": "t-1", "type": "calc", "answer": 1}
            self.assertFalse(grading.grade(data, q_num, True)["correct"])
            self.assertFalse(grading.grade(data, q_num, False)["correct"])
            self.assertTrue(grading.grade(data, q_num, 1)["correct"])

            q_zero = {"id": "t-2", "type": "calc", "answer": 0}
            self.assertFalse(grading.grade(data, q_zero, False)["correct"])
            self.assertTrue(grading.grade(data, q_zero, 0)["correct"])

            q_dict = {"id": "t-3", "type": "calc", "answer": {"count": 1, "safe": True}}
            self.assertFalse(grading.grade(data, q_dict, {"count": True, "safe": True})["correct"])
            self.assertTrue(grading.grade(data, q_dict, {"count": 1, "safe": True})["correct"])

    def test_human_skill_name_and_dag_review_tasks(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packs").mkdir()
            (root / "bank").mkdir()
            (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
            pk = root / "packs" / "graph_opt"
            pk.mkdir()
            (pk / "pack.yaml").write_text("name: 图论优化\ndomain: general\n", encoding="utf-8")
            (pk / "map.yaml").write_text(
                "chapters:\n  - id: g.base\n    name: 基础\n    concepts:\n"
                "      - {id: graph_opt.bfs, name: BFS}\n"
                "      - {id: graph_opt.maxflow, name: 最大流, prereq: [graph_opt.bfs]}\n",
                encoding="utf-8",
            )
            (pk / "blueprint.yaml").write_text(
                "weights: {graph_opt.bfs: 1, graph_opt.maxflow: 3}\n", encoding="utf-8"
            )
            data = Data(root)
            exp = H.add_experience(data, "graph_opt", {
                "kind": "pitfall", "title": "反向边容量初始化", "summary": "建图同时建反向边容量 0",
                "source": "实测总结", "evidence_level": "high", "applicability": "Dinic",
                "concepts": ["graph_opt.maxflow"],
            })
            sk1 = H.compile_skill(data, "graph_opt", {
                "id": "sk-dinic", "name": "Dinic 核对法", "concepts": ["graph_opt.maxflow"],
                "steps": ["检查分层 BFS", "检查反向边"], "evidence_refs": [exp["id"]], "limits": "非负容量",
            })
            self.assertEqual(sk1["version"], 1)
            self.assertEqual(sk1["name"], "Dinic 核对法")
            sk2 = H.compile_skill(data, "graph_opt", {
                "id": "sk-dinic", "name": "Dinic v2", "steps": ["s1", "s2"], "evidence_refs": [exp["id"]]
            })
            self.assertEqual(sk2["version"], 2)
            rb = H.rollback_skill(data, "graph_opt", "sk-dinic", 1)
            self.assertEqual(rb["restored_version"], 1)
            self.assertEqual(rb["version"], 3)

            plan = H.build_study_plan(data, "graph_opt", minutes=45)
            self.assertTrue(plan["review_tasks"])
            self.assertEqual(plan["review_tasks"][0]["concept"], "graph_opt.bfs")
            self.assertEqual(plan["next_actions"][0]["concept"], "graph_opt.bfs")

    def test_extra_verifier_aliases_and_ieee754_overflow(self):
        # IEEE 754 单精度上溢返回 +Inf，不抛 OverflowError
        r_inf = verifiers.get("co.ieee754")(1e39, precision="single")
        self.assertEqual(r_inf["class"], "inf")
        self.assertEqual(r_inf["hex"], "0x7F800000")

        # CN 新增 RFC 6298 RTT 估计与 VLSM 别名
        rtt = verifiers.get("cn.tcp_rtt_estimate")([0.1, 0.2, 0.15])
        self.assertGreater(rtt["rto"], 0)
        self.assertEqual(len(rtt["trace"]), 3)
        vlsm = verifiers.get("cn.vlsm_optimal")("192.168.1.0/24", [50, 20])
        self.assertEqual(len(vlsm["subnets"]), 2)

        # DS 直接别名
        bf = verifiers.get("ds.bellman_ford")(["A", "B", "C"], [["A", "B", 2], ["B", "C", 3], ["A", "C", 10]], "A")
        self.assertEqual(bf["dist"]["C"], 5)
        fw = verifiers.get("ds.floyd_warshall")(["A", "B", "C"], [["A", "B", 2], ["B", "C", 3]])
        self.assertEqual(fw["dist"]["A"]["C"], 5)
        dn = verifiers.get("ds.dinic")(["S", "A", "T"], [["S", "A", 4], ["A", "T", 3]], "S", "T")
        self.assertEqual(dn["max_flow"], 3)

        # DB 别名
        self.assertEqual(verifiers.get("db.normalize_3nf"), verifiers.get("db.decompose_3nf"))
        self.assertEqual(verifiers.get("db.normalize_bcnf"), verifiers.get("db.decompose_bcnf"))
        self.assertEqual(verifiers.get("db.chase_lossless"), verifiers.get("db.chase_proof"))

    def test_generated_questions_have_parameter_aware_hints(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = _make_repo(d, ("os", "db", "cn"))
            for pack in ("os", "db", "cn"):
                res = P.generate_questions(data, pack, count=12, seed=7)
                self.assertTrue(res["generated"])
                for q in res["generated"]:
                    self.assertIsInstance(q.get("hints"), list)
                    self.assertGreaterEqual(len(q["hints"]), 2)
                    if q["type"] == "choice":
                        self.assertNotIn("按定义逐步计算", "".join(q["hints"]))


if __name__ == "__main__":
    unittest.main()
