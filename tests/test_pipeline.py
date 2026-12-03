"""pipeline 测试：同构指纹、实质变参边界、蓝图加权与最大余数、多 seed/100 题压力、
盲测零读取/索引五态/符号链接对抗、入库原子性。全部离线。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, pipeline as P  # noqa: E402
from learnforge.grade import verify  # noqa: E402
from learnforge.store import Data, LFError  # noqa: E402

# ---- 零读取审计：记录测试期间所有 open 事件，断言没有任何 holdout/ 原文被打开 ----
_OPENED: list = []
_HOOK_ON = [False]


def _audit(event, args):
    if _HOOK_ON[0] and event == "open":
        _OPENED.append(str(args[0]))


sys.addaudithook(_audit)


def assert_no_holdout_read(test):
    bad = [p for p in _OPENED if "holdout" in Path(p).parts]
    test.assertEqual(bad, [], f"读取了盲测原文：{bad}")


def make_repo(tmp, packs=("os", "db", "cn")):
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


def holdout_q():
    return {"id": "cn-h-1", "pack": "cn", "type": "calc", "concept": ["cn.net.subnet"],
            "stem": "把 192.168.99.0/24 等长划分为 4 个子网，给出第 1 个子网的网络地址。",
            "answer": {"network_1": "192.168.99.0"},
            "verify": {"fn": "cn.subnet", "args": {"cidr": "192.168.99.0/24", "subnets": 4},
                       "pick": {"network_1": "subnets.0.network"}}, "score": 8}


class Fingerprint(unittest.TestCase):
    def test_surface_normalization_exact(self):
        a = {"type": "choice", "stem": "下列正确的是（ ）。", "options": {"A": "甲", "B": "乙"}}
        b = {"type": "choice", "stem": "下列正确的是( ).", "options": {"A": "甲", "B": "乙"}}
        c = {"type": "choice", "stem": "下列 正确 的是（）。", "options": {"A": "甲", "B": "乙"}}
        fa, fb, fc = (P.fingerprint_question(x)["exact_hash"] for x in (a, b, c))
        self.assertEqual(fa, fb)
        self.assertEqual(fa, fc)

    def test_process_rename_isomorphic(self):
        args1 = {"procs": [{"name": "A", "arrive": 0, "burst": 4}, {"name": "B", "arrive": 1, "burst": 3}],
                 "algo": "FCFS"}
        args2 = {"procs": [{"name": "P1", "arrive": 0, "burst": 4}, {"name": "P2", "arrive": 1, "burst": 3}],
                 "algo": "FCFS"}
        q1 = {"type": "calc", "stem": "进程 A、B 调度", "verify": {"fn": "os.cpu_sched", "args": args1},
              "answer": {"avg_turnaround": 5}}
        q2 = {"type": "calc", "stem": "进程 P1、P2 调度", "verify": {"fn": "os.cpu_sched", "args": args2},
              "answer": {"avg_turnaround": 5}}
        self.assertNotEqual(P.fingerprint_question(q1)["exact_hash"], P.fingerprint_question(q2)["exact_hash"])
        self.assertEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q2)["param_hash"])

    def test_param_change_not_isomorphic(self):
        base = {"type": "calc", "stem": "FIFO 缺页", "answer": {"faults": 3},
                "verify": {"fn": "os.page_replace", "args": {"frames": 3, "refs": [1, 2, 3], "algo": "FIFO"}}}
        changed = json.loads(json.dumps(base))
        changed["verify"]["args"]["refs"] = [1, 2, 3, 4]
        self.assertNotEqual(P.fingerprint_question(base)["param_hash"],
                            P.fingerprint_question(changed)["param_hash"])

    def test_fd_attribute_bijection(self):
        q1 = {"type": "calc", "stem": "求闭包", "answer": {"closure": "ABC"},
              "verify": {"fn": "db.closure", "args": {"attrs": "A", "fds": "A->B; B->C"}}}
        q2 = {"type": "calc", "stem": "求闭包", "answer": {"closure": "XYZ"},
              "verify": {"fn": "db.closure", "args": {"attrs": "X", "fds": "X->Y; Y->Z"}}}
        self.assertEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q2)["param_hash"])
        q3 = json.loads(json.dumps(q1))
        q3["verify"]["args"]["fds"] = "A->B; A->C"  # 结构变化（两条都从 A 出发），不是重命名
        self.assertNotEqual(P.fingerprint_question(q1)["param_hash"], P.fingerprint_question(q3)["param_hash"])

    def test_network_node_rename(self):
        e1 = [["A", "B", 2], ["B", "C", 3]]
        e2 = [["R1", "R2", 2], ["R2", "R3", 3]]
        q1 = {"type": "calc", "stem": "最短路", "answer": {"dist_C": 5},
              "verify": {"fn": "cn.routing", "args": {"nodes": ["A", "B", "C"], "edges": e1, "source": "A"}}}
        q2 = {"type": "calc", "stem": "最短路", "answer": {"dist_R3": 5},
              "verify": {"fn": "cn.routing", "args": {"nodes": ["R1", "R2", "R3"], "edges": e2, "source": "R1"}}}
        # 答案键名不同 → 推理目标不同，但结构参数同构体现在 args 规范化上
        c1 = P._canon_args("cn.routing", q1["verify"]["args"])
        c2 = P._canon_args("cn.routing", q2["verify"]["args"])
        self.assertEqual(c1, c2)

    def test_skeleton_same_but_not_duplicate(self):
        q1 = {"pack": "os", "type": "calc", "concept": ["os.vm.replace"], "stem": "FIFO",
              "answer": {"faults": 3},
              "verify": {"fn": "os.page_replace", "args": {"frames": 3, "refs": [1, 2, 3], "algo": "FIFO"}}}
        q2 = json.loads(json.dumps(q1))
        q2["verify"]["args"]["refs"] = [7, 0, 1, 2, 0, 3]
        q2["stem"] = "FIFO 置换"
        self.assertEqual(P.fingerprint_question(q1)["skeleton_hash"], P.fingerprint_question(q2)["skeleton_hash"])
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            data.add_question(dict(q1, source="real", id="os-real-9001"))
            r = P.check_duplicate(data, q2)
            self.assertFalse(r["duplicate"])  # 骨架相同不单独判重


class Dedup(unittest.TestCase):
    def test_exact_and_rename_duplicate(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            q = {"pack": "os", "source": "real", "type": "calc", "concept": ["os.sched.algos"],
                 "stem": "进程 A、B 的 FCFS 平均周转时间",
                 "answer": {"avg_turnaround": 5},
                 "verify": {"fn": "os.cpu_sched",
                            "args": {"procs": [{"name": "A", "arrive": 0, "burst": 4},
                                               {"name": "B", "arrive": 1, "burst": 3}], "algo": "FCFS"},
                            "pick": {"avg_turnaround": "avg_turnaround"}}}
            data.add_question(dict(q))
            renamed = json.loads(json.dumps(q))
            renamed.pop("id", None)
            renamed["stem"] = "进程 P1、P2 的 FCFS 平均周转时间"
            renamed["verify"]["args"]["procs"][0]["name"] = "P1"
            renamed["verify"]["args"]["procs"][1]["name"] = "P2"
            r = P.check_duplicate(data, renamed)
            self.assertTrue(r["duplicate"])
            self.assertFalse(r["exact"])
            self.assertTrue(r["matched_ids"])

    def test_non_calc_token_similarity(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            q = {"pack": "os", "source": "real", "type": "short", "concept": ["os.sync.classic"],
                 "stem": "请用信号量与 PV 操作写出生产者消费者问题的同步算法，并说明互斥信号量与资源信号量的初值。",
                 "answer": "略"}
            data.add_question(dict(q))
            near = dict(q, stem="请用信号量和 PV 操作写出生产者消费者问题的同步算法，并说明互斥信号量与资源信号量的初值。")
            near.pop("id", None)
            r = P.check_duplicate(data, near)
            self.assertTrue(r["duplicate"])
            self.assertGreaterEqual(r["similarity"], 0.82)
            far = dict(q, stem="简述死锁的四个必要条件以及银行家算法如何避免死锁。")
            far.pop("id", None)
            self.assertFalse(P.check_duplicate(data, far)["duplicate"])


class HoldoutIndex(unittest.TestCase):
    def _with_holdout(self, d):
        root, data = make_repo(d)
        hd = root / "holdout"
        hd.mkdir(exist_ok=True)
        (hd / "cn-final.jsonl").write_text(json.dumps(holdout_q(), ensure_ascii=False) + "\n", encoding="utf-8")
        return root, data

    def test_status_none(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.check_duplicate(data, holdout_q())
            self.assertEqual(r["holdout_index_status"], "none")
            self.assertTrue(r["holdout_verified"])

    def test_status_missing_corrupt_stale_fresh(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._with_holdout(d)
            self.assertEqual(P.holdout_status(data, "cn")[0], "missing")
            P.reindex_holdout(data, "cn")
            self.assertEqual(P.holdout_status(data, "cn")[0], "fresh")
            idx_path = root / "holdout_index" / "cn.json"
            good = idx_path.read_text(encoding="utf-8")
            idx_path.write_text("{bad json", encoding="utf-8")
            self.assertEqual(P.holdout_status(data, "cn")[0], "corrupt")
            idx_path.write_text(good, encoding="utf-8")
            st = os.stat(root / "holdout" / "cn-final.jsonl")
            os.utime(root / "holdout" / "cn-final.jsonl", ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))
            self.assertEqual(P.holdout_status(data, "cn")[0], "stale")
            P.reindex_holdout(data, "cn")
            self.assertEqual(P.holdout_status(data, "cn")[0], "fresh")

    def test_index_stores_only_hashes(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._with_holdout(d)
            P.reindex_holdout(data, "cn")
            text = (root / "holdout_index" / "cn.json").read_text(encoding="utf-8")
            idx = json.loads(text)
            self.assertEqual(set(idx), {"version", "pack", "files", "exact", "param"})
            self.assertNotIn("cn-h-1", text)
            self.assertNotIn("192.168.99", text)
            self.assertNotIn("network_1", text)
            for h in idx["exact"] + idx["param"]:
                self.assertRegex(h, r"^[0-9a-f]{64}$")

    def test_zero_read_across_pipeline(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._with_holdout(d)
            P.reindex_holdout(data, "cn")
            _OPENED.clear()
            _HOOK_ON[0] = True
            try:
                P.check_duplicate(data, holdout_q())
                P.build_blueprint(data, "cn", include_seed=True)
                P.generate_questions(data, "cn", count=10, seed=3)
                P.ingest_questions(data, [holdout_q()], dry_run=True)
                data.bank()
            finally:
                _HOOK_ON[0] = False
            assert_no_holdout_read(self)

    def test_collision_zero_leak(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._with_holdout(d)
            P.reindex_holdout(data, "cn")
            q = holdout_q()
            q.pop("id")
            r = P.check_duplicate(data, q)
            self.assertTrue(r["duplicate"])
            self.assertTrue(r["holdout_collision"])
            self.assertEqual(r["matched_ids"], [])
            self.assertNotIn("192.168.99", r["reason"])
            self.assertNotIn("cn-h-1", json.dumps(r, ensure_ascii=False))

    def test_fail_closed_writes(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._with_holdout(d)  # missing 索引
            good = {"pack": "cn", "type": "judge", "concept": ["cn.tp.udp"],
                    "stem": "判断：UDP 提供面向连接的服务。", "answer": False, "score": 2}
            r = P.ingest_questions(data, [good], dry_run=False)
            self.assertFalse(r["ok"])
            self.assertFalse(r["holdout_verified"])
            self.assertEqual(r["saved_ids"], [])
            self.assertIn("reindex", json.dumps(r["rejected"], ensure_ascii=False))
            self.assertEqual([q for q in data.bank() if q.startswith("cn-real")], [])
            g = P.generate_questions(data, "cn", count=5, seed=1, save=True)
            self.assertEqual(g["saved_ids"], [])
            self.assertIn("reindex", g["warning"])
            self.assertEqual(len(g["generated"]), 5)  # 只拒绝落盘，不影响计算
            # dry_run 不受 fail-closed 阻塞
            self.assertTrue(P.ingest_questions(data, [good], dry_run=True)["ok"])
            # reindex 后写盘恢复
            P.reindex_holdout(data, "cn")
            r2 = P.ingest_questions(data, [good], dry_run=False)
            self.assertTrue(r2["ok"])
            self.assertEqual(len(r2["saved_ids"]), 1)

    def test_symlink_holdout_not_read_via_bank(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._with_holdout(d)
            os.symlink(root / "holdout" / "cn-final.jsonl", root / "bank" / "sneaky.jsonl")
            with self.assertRaises(LFError):
                data.bank()


class Blueprint(unittest.TestCase):
    def test_score_vs_count_weights(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            data.add_question({"pack": "cn", "source": "real", "type": "calc", "score": 10,
                               "concept": ["cn.net.subnet", "cn.net.ip"], "stem": "综合子网题", "answer": {"x": 1}})
            data.add_question({"pack": "cn", "source": "real", "type": "choice", "score": 2,
                               "concept": ["cn.net.ip"], "stem": "IP 概念题", "answer": "A"})
            data.add_question({"pack": "cn", "source": "gen", "type": "calc", "score": 100,
                               "concept": ["cn.dl.crc"], "stem": "生成题不计入", "answer": {"x": 1}})
            bp = P.build_blueprint(data, "cn")
            self.assertEqual(bp["sample_size"], 2)
            self.assertAlmostEqual(sum(bp["weights"].values()), 1.0, places=5)
            self.assertAlmostEqual(sum(bp["count_weights"].values()), 1.0, places=5)
            # subnet: 分值 5/12，题量 0.5/2；ip: 分值 7/12，题量 1.5/2
            self.assertAlmostEqual(bp["weights"]["cn.net.subnet"], 5 / 12, places=5)
            self.assertAlmostEqual(bp["count_weights"]["cn.net.subnet"], 0.25, places=5)
            self.assertAlmostEqual(bp["count_weights"]["cn.net.ip"], 0.75, places=5)
            self.assertAlmostEqual(bp["weights"]["cn.net.ip"], 7 / 12, places=5)
            self.assertEqual(bp["weights"]["cn.dl.crc"], 0.0)
            self.assertIn("cn.dl.crc", bp["coverage_gaps"])
            self.assertAlmostEqual(bp["types"]["calc"], 10 / 12, places=5)
            self.assertFalse(bp["written"])

    def test_insufficient_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            before = (root / "packs" / "cn" / "blueprint.yaml").read_text(encoding="utf-8")
            bp = P.build_blueprint(data, "cn", write=True)
            self.assertEqual(bp["source"], "insufficient")
            self.assertFalse(bp["written"])
            self.assertEqual((root / "packs" / "cn" / "blueprint.yaml").read_text(encoding="utf-8"), before)

    def test_write_and_include_seed(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            bp = P.build_blueprint(data, "cn", include_seed=True, write=True)
            self.assertTrue(bp["written"])
            self.assertEqual(bp["source"], "real+seed")
            self.assertEqual(bp["sample_size"], 20)
            from learnforge import yamlcompat as yaml
            saved = yaml.safe_load((root / "packs" / "cn" / "blueprint.yaml").read_text(encoding="utf-8"))
            self.assertAlmostEqual(sum(saved["weights"].values()), 1.0, places=4)
            self.assertIn("count_weights", saved)

    def test_largest_remainder(self):
        w = {"b": 0.5, "a": 0.25, "c": 0.25}
        slots = P._largest_remainder(w, 10)
        self.assertEqual(sum(slots.values()), 10)
        self.assertEqual(slots, {"a": 3, "b": 5, "c": 2})  # 平局按 ID 字典序：a 先于 c
        self.assertEqual(sum(P._largest_remainder({"x": 1, "y": 1, "z": 1}, 7).values()), 7)


class Generate(unittest.TestCase):
    def test_reproducible_and_seed_sensitive(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            a = P.generate_questions(data, "os", count=15, seed=7)
            b = P.generate_questions(data, "os", count=15, seed=7)
            c = P.generate_questions(data, "os", count=15, seed=8)
            self.assertEqual([q["stem"] for q in a["generated"]], [q["stem"] for q in b["generated"]])
            self.assertEqual([q["answer"] for q in a["generated"]], [q["answer"] for q in b["generated"]])
            self.assertNotEqual([q["stem"] for q in a["generated"]], [q["stem"] for q in c["generated"]])

    def test_stress_100_all_packs_verified(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            for pack, min_families in (("os", 8), ("db", 7), ("cn", 5)):
                r = P.generate_questions(data, pack, count=100, seed=42)
                self.assertEqual(len(r["generated"]) + r["skipped"], 100)
                self.assertGreaterEqual(len(r["generated"]), 90)
                fams = {sp["fn"] for q in r["generated"] for sp in
                        (q.get("verify") if isinstance(q.get("verify"), list) else [q.get("verify")])
                        if sp}
                self.assertGreaterEqual(len(fams), min_families, f"{pack}: {fams}")
                for q in r["generated"]:
                    if q.get("verify") or q["type"] == "sql":
                        v = verify(data, q)
                        self.assertTrue(v["ok"], f"{q['id']}: {v['reason']}")
                st = r["stats"]
                for key in ("target_distribution", "target_slots", "actual_distribution",
                            "allocation_deviation", "shortfall_reasons"):
                    self.assertIn(key, st)
                self.assertEqual(sum(st["target_slots"].values()), 100)
                self.assertAlmostEqual(sum(st["actual_distribution"].values()), 1.0, places=4)
                self.assertIn("l1_distance", st["allocation_deviation"])
                self.assertIn("max_abs_deviation", st["allocation_deviation"])
                # 批内无重复指纹
                params = [q["fingerprint"]["param_hash"] for q in r["generated"]]
                self.assertEqual(len(params), len(set(params)))

    def test_db_sql_both_datasets(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.generate_questions(data, "db", count=60, seed=5, types=["sql"])
            self.assertTrue(r["generated"])
            for q in r["generated"]:
                self.assertEqual(len(q["datasets"]), 2)
                self.assertTrue(verify(data, q)["ok"])

    def test_concepts_filter_and_no_template(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.generate_questions(data, "os", count=6, seed=2,
                                     concepts=["os.vm.replace", "os.intro.features"])
            self.assertIn("os.intro.features", r["stats"]["shortfall_reasons"])
            self.assertEqual(r["stats"]["shortfall_reasons"]["os.intro.features"]["reason"], "no_template")
            self.assertTrue(all("os.intro.features" not in q["concept"] for q in r["generated"]))
            with self.assertRaises(LFError):
                P.generate_questions(data, "os", concepts=["os.nonexistent"])

    def test_save_persists_fingerprint_and_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.generate_questions(data, "cn", count=8, seed=9, save=True, paper="drill")
            self.assertEqual(len(r["saved_ids"]), 8)
            bank = data.bank()
            for qid in r["saved_ids"]:
                self.assertIn("fingerprint", bank[qid])
                self.assertEqual(bank[qid]["source"], "gen")
                self.assertIn("drill", bank[qid]["papers"])
            # 再生成同 seed：与库内撞重的候选被过滤，不会原样重出
            r2 = P.generate_questions(data, "cn", count=8, seed=9)
            old = {q["fingerprint"]["param_hash"] for q in r["generated"]}
            new = {q["fingerprint"]["param_hash"] for q in r2["generated"]}
            self.assertFalse(old & new)

    def test_types_filter_non_calc(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.generate_questions(data, "cn", count=10, seed=4, types=["fill", "judge", "choice"])
            self.assertTrue(r["generated"])
            self.assertTrue(all(q["type"] in ("fill", "judge", "choice") for q in r["generated"]))


class Ingest(unittest.TestCase):
    def _good(self):
        return {"pack": "cn", "type": "judge", "concept": ["cn.tp.udp"],
                "stem": "判断：UDP 是无连接的运输层协议。", "answer": True, "score": 2}

    def test_dry_run_readonly(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.ingest_questions(data, [self._good()], dry_run=True)
            self.assertTrue(r["ok"])
            self.assertEqual(r["saved_ids"], [])
            self.assertEqual(len(data.bank()), 60)

    def test_atomic_all_or_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            bad = {"pack": "cn", "type": "calc", "concept": ["cn.net.subnet"], "stem": "坏题",
                   "answer": {"network_1": "10.0.0.0"},
                   "verify": {"fn": "cn.subnet", "args": {"cidr": "192.168.1.0/24", "subnets": 2},
                              "pick": {"network_1": "subnets.0.network"}}}
            r = P.ingest_questions(data, [self._good(), bad], dry_run=False, atomic=True)
            self.assertFalse(r["ok"])
            self.assertEqual(r["saved_ids"], [])
            self.assertEqual(len(data.bank()), 60)
            r2 = P.ingest_questions(data, [self._good(), bad], dry_run=False, atomic=False)
            self.assertEqual(len(r2["saved_ids"]), 1)
            self.assertEqual(len(data.bank()), 61)
            self.assertIn("fingerprint", data.bank()[r2["saved_ids"][0]])

    def test_batch_internal_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            r = P.ingest_questions(data, [self._good(), self._good()], dry_run=True)
            self.assertEqual(len(r["accepted"]), 1)
            self.assertEqual(len(r["rejected"]), 1)

    def test_schema_rejections(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            recs = [{"pack": "cn", "type": "essay", "concept": ["cn.tp.udp"], "stem": "x", "answer": 1},
                    {"pack": "cn", "type": "judge", "concept": ["cn.nope"], "stem": "x", "answer": True},
                    {"pack": "cn", "type": "judge", "concept": ["cn.tp.udp"], "stem": "", "answer": True},
                    {"pack": "cn", "type": "calc", "concept": ["cn.net.subnet"], "stem": "缺答案"}]
            r = P.ingest_questions(data, recs, dry_run=True)
            self.assertEqual(len(r["rejected"]), 4)
            self.assertEqual(r["accepted"], [])


if __name__ == "__main__":
    unittest.main()