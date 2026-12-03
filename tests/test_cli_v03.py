"""v0.3 CLI 测试：全部新命令 --json、隔离 HOME/LF_DATA、重启持久化、作答前不泄答案。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))


class CliBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.home = base / "home"
        self.home.mkdir()
        self.root = base / "data"
        self.env = dict(os.environ, HOME=str(self.home), LF_DATA=str(self.root),
                        PYTHONPATH=str(REPO / "src"), PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("LF_NOW", None)

    def lf(self, *args, stdin=None, ok=True):
        p = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", *args],
                           input=stdin, capture_output=True, text=True, env=self.env, cwd=REPO, timeout=120)
        if ok:
            self.assertEqual(p.returncode, 0, f"lf {' '.join(args)} 失败：{p.stderr}\n{p.stdout}")
        return p

    def lfj(self, *args, stdin=None, ok=True):
        p = self.lf(*args, "--json", stdin=stdin, ok=ok)
        return json.loads(p.stdout), p

    def init_data(self, packs="os,db,cn"):
        self.lfj("init-data", str(self.root), "--packs", packs)


class InitAndGen(CliBase):
    def test_init_data_and_verify(self):
        out, _ = self.lfj("init-data", str(self.root), "--packs", "os,db,cn")
        self.assertEqual(out["packs_installed"], ["cn", "db", "os"])
        rows, p = self.lfj("verify")
        self.assertEqual(p.returncode, 0)
        self.assertFalse([r for r in rows if r["ok"] is False])
        self.assertEqual(len(rows), 28)  # 21 既有 + 7 cn

    def test_init_domain(self):
        self.init_data("os")
        out, _ = self.lfj("init", "python", "--name", "Python 工程", "--domain", "growth")
        self.assertEqual(out["domain"], "growth")
        text = (self.root / "packs" / "python" / "pack.yaml").read_text(encoding="utf-8")
        self.assertIn("mode: growth", text)
        self.assertIn("Python 工程", text)

    def test_gen_hides_answers_by_default(self):
        self.init_data()
        out, _ = self.lfj("gen", "cn", "--count", "6", "--seed", "3")
        self.assertEqual(len(out["generated"]), 6)
        for q in out["generated"]:
            for k in ("answer", "explain", "rubric", "verify", "check", "hints"):
                self.assertNotIn(k, q)
            if q["type"] == "calc":
                self.assertIn("answer_keys", q)
        out2, _ = self.lfj("gen", "cn", "--count", "6", "--seed", "3", "--with-answers")
        self.assertTrue(all("answer" in q for q in out2["generated"]))
        self.assertEqual([q["stem"] for q in out["generated"]], [q["stem"] for q in out2["generated"]])

    def test_gen_seed_reproducible_across_processes(self):
        self.init_data()
        a, _ = self.lfj("gen", "os", "--count", "8", "--seed", "11")
        b, _ = self.lfj("gen", "os", "--count", "8", "--seed", "11")
        self.assertEqual(a["generated"], b["generated"])

    def test_gen_save_and_restart_persistence(self):
        self.init_data()
        out, _ = self.lfj("gen", "db", "--count", "5", "--seed", "2", "--save", "--paper", "drill")
        self.assertEqual(len(out["saved_ids"]), 5)
        rows, _ = self.lfj("q", "list", "--pack", "db", "--paper", "drill")  # 新进程 = 重启
        self.assertEqual({r["id"] for r in rows}, set(out["saved_ids"]))
        for r in rows:
            self.assertNotIn("answer", r)

    def test_gen_human_output_no_answers(self):
        self.init_data()
        p = self.lf("gen", "cn", "--count", "4", "--seed", "5")
        self.assertNotIn("答案：", p.stdout)
        self.assertIn("参数化出题", p.stdout)


class BlueprintDedupIngest(CliBase):
    def test_blueprint_write(self):
        self.init_data()
        out, _ = self.lfj("blueprint", "cn", "--include-seed", "--write")
        self.assertTrue(out["written"])
        self.assertEqual(out["sample_size"], 20)
        from learnforge import yamlcompat as yaml
        saved = yaml.safe_load((self.root / "packs" / "cn" / "blueprint.yaml").read_text(encoding="utf-8"))
        self.assertIn("count_weights", saved)

    def test_dedup_by_id_and_stdin(self):
        self.init_data()
        out, _ = self.lfj("gen", "cn", "--count", "3", "--seed", "4", "--save", "--with-answers")
        qid = out["saved_ids"][0]
        d, _ = self.lfj("dedup", "--id", qid)
        self.assertTrue(d["duplicate"])
        bank = {}
        for f in (self.root / "bank").glob("cn.gen.jsonl"):
            for line in f.read_text(encoding="utf-8").splitlines():
                rec = json.loads(line)
                bank[rec["id"]] = rec
        q = dict(bank[qid])
        q.pop("id")
        d2, _ = self.lfj("dedup", stdin=json.dumps(q, ensure_ascii=False))
        self.assertTrue(d2["duplicate"])
        self.assertIn(qid, d2["matched_ids"])

    def test_ingest_dry_run_default_and_save(self):
        self.init_data()
        rec = {"pack": "cn", "type": "judge", "concept": ["cn.tp.udp"],
               "stem": "判断：UDP 首部固定 8 字节。", "answer": True, "score": 2}
        out, _ = self.lfj("ingest", stdin=json.dumps(rec, ensure_ascii=False))
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["saved_ids"], [])
        out2, _ = self.lfj("ingest", "--save", stdin=json.dumps(rec, ensure_ascii=False))
        self.assertFalse(out2["dry_run"])
        self.assertEqual(len(out2["saved_ids"]), 1)
        rows, _ = self.lfj("q", "list", "--pack", "cn")
        self.assertIn(out2["saved_ids"][0], {r["id"] for r in rows})

    def test_ingest_bad_verify_atomic(self):
        self.init_data()
        good = {"pack": "cn", "type": "judge", "concept": ["cn.tp.udp"],
                "stem": "判断：TCP 面向字节流。", "answer": True, "score": 2}
        bad = {"pack": "cn", "type": "calc", "concept": ["cn.net.subnet"], "stem": "坏题",
               "answer": {"network_1": "10.0.0.0"},
               "verify": {"fn": "cn.subnet", "args": {"cidr": "192.168.1.0/24", "subnets": 2},
                          "pick": {"network_1": "subnets.0.network"}}}
        raw = "\n".join(json.dumps(x, ensure_ascii=False) for x in (good, bad))
        out, p = self.lfj("ingest", "--save", stdin=raw, ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(out["saved_ids"], [])
        self.assertFalse((self.root / "bank" / "cn.real.jsonl").exists())

    def test_q_add_bad_verify_rejected(self):
        self.init_data()
        bad = {"pack": "os", "source": "real", "type": "calc", "concept": ["os.vm.replace"],
               "stem": "FIFO 缺页", "answer": {"faults": 999},
               "verify": {"fn": "os.page_replace",
                          "args": {"frames": 3, "refs": [1, 2, 3, 1], "algo": "FIFO"},
                          "pick": {"faults": "faults"}}}
        p = self.lf("q", "add", "--json", stdin=json.dumps(bad, ensure_ascii=False), ok=False)
        self.assertEqual(p.returncode, 2)
        self.assertFalse((self.root / "bank" / "os.real.jsonl").exists())


class HoldoutCli(CliBase):
    def _holdout_file(self):
        q = {"id": "cn-h-1", "pack": "cn", "type": "choice", "concept": ["cn.tp.udp"],
             "stem": "盲测：UDP 的首部长度是（ ）。", "options": {"A": "4 字节", "B": "8 字节",
             "C": "16 字节", "D": "20 字节"}, "answer": "B", "explain": "UDP 首部固定 8 字节，这是解析秘密。",
             "score": 2}
        f = Path(self.tmp.name) / "final.jsonl"
        f.write_text(json.dumps(q, ensure_ascii=False) + "\n", encoding="utf-8")
        return f, q

    def test_holdout_add_reindex_count(self):
        self.init_data()
        f, _ = self._holdout_file()
        out, _ = self.lfj("holdout", "add", "cn", str(f))
        self.assertEqual(out["questions"], 1)
        self.assertEqual(out["index"]["status"], "fresh")
        idx = json.loads((self.root / "holdout_index" / "cn.json").read_text(encoding="utf-8"))
        self.assertNotIn("盲测", json.dumps(idx, ensure_ascii=False))
        cnt, _ = self.lfj("holdout", "count", "cn")
        self.assertEqual(cnt["questions"], 1)
        re_, _ = self.lfj("holdout", "reindex", "cn")
        self.assertEqual(re_["cn"]["status"], "fresh")
        re_all, _ = self.lfj("holdout", "reindex")
        self.assertIn("cn", re_all)

    def test_fail_closed_then_reindex(self):
        self.init_data()
        f, _ = self._holdout_file()
        # 模拟旧库：直接放盲测文件，不建索引
        hd = self.root / "holdout"
        hd.mkdir(exist_ok=True)
        (hd / "cn-old.jsonl").write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        rec = {"pack": "cn", "type": "judge", "concept": ["cn.tp.udp"],
               "stem": "判断：UDP 无连接。", "answer": True, "score": 2}
        out, p = self.lfj("ingest", "--save", stdin=json.dumps(rec, ensure_ascii=False), ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(out["holdout_index_status"], "missing")
        self.assertIn("reindex", json.dumps(out["rejected"], ensure_ascii=False))
        g, _ = self.lfj("gen", "cn", "--count", "3", "--seed", "1", "--save")
        self.assertEqual(g["saved_ids"], [])
        self.assertIn("reindex", g["warning"])
        self.lfj("holdout", "reindex", "cn")
        out2, _ = self.lfj("ingest", "--save", stdin=json.dumps(rec, ensure_ascii=False))
        self.assertEqual(len(out2["saved_ids"]), 1)

    def test_holdout_run_no_leak_and_calc_keys(self):
        self.init_data()
        f, q = self._holdout_file()
        self.lfj("holdout", "add", "cn", str(f))
        p = self.lf("holdout", "run", "cn", stdin="A\n")
        self.assertNotIn("正确答案", p.stdout)
        self.assertNotIn("解析秘密", p.stdout)
        self.assertNotIn("答案：", p.stdout)
        self.assertIn("盲测：1 题", p.stdout)
        # calc 题显示键名
        qc = {"id": "cn-h-2", "pack": "cn", "type": "calc", "concept": ["cn.net.subnet"],
              "stem": "盲测计算：10.0.0.0/24 分 2 个子网，第 1 个网络地址？",
              "answer": {"network_1": "10.0.0.0"},
              "verify": {"fn": "cn.subnet", "args": {"cidr": "10.0.0.0/24", "subnets": 2},
                         "pick": {"network_1": "subnets.0.network"}}, "score": 4}
        f2 = Path(self.tmp.name) / "calc.jsonl"
        f2.write_text(json.dumps(qc, ensure_ascii=False) + "\n", encoding="utf-8")
        self.lfj("holdout", "add", "cn", str(f2))
        p2 = self.lf("holdout", "run", "cn", stdin="A\n10.0.0.0\n")
        self.assertIn("network_1", p2.stdout)
        self.assertNotIn("答案：", p2.stdout)


class SkillCli(CliBase):
    def test_skill_full_cycle(self):
        self.init_data("os")
        e = {"kind": "method", "evidence_level": "high", "title": "调度三步法",
             "summary": "甘特图→列表→均值", "source": "学长", "applicability": "调度题",
             "concepts": ["os.sched.algos"]}
        out, _ = self.lfj("skill", "add-exp", "os", stdin=json.dumps(e, ensure_ascii=False))
        self.assertEqual(out["id"], "exp-0001")
        sk = {"id": "sched", "title": "调度三步法", "steps": ["画甘特图"], "experience_ids": ["exp-0001"]}
        c, _ = self.lfj("skill", "compile", "os", stdin=json.dumps(sk, ensure_ascii=False))
        self.assertEqual(c["version"], 1)
        o = {"accuracy": 0.9, "duration_min": 20, "retention_days": 14, "transfer_ok": True}
        fb, _ = self.lfj("skill", "feedback", "os", "sched", stdin=json.dumps(o))
        self.assertEqual(fb["status"], "active")
        sk2 = dict(sk, title="调度三步法 v2", steps=["新步骤"])
        self.lfj("skill", "compile", "os", stdin=json.dumps(sk2, ensure_ascii=False))
        rb, _ = self.lfj("skill", "rollback", "os", "sched", "--version", "1")
        self.assertEqual(rb["rolled_back_from"], 1)
        self.assertEqual(rb["version"], 3)
        plan, _ = self.lfj("skill", "plan", "os", "--minutes", "45")  # 新进程重启后仍在
        self.assertEqual(plan["pack"], "os")
        self.assertEqual(plan["recommended_skills"][0]["skill_id"], "sched")
        self.assertEqual(plan["prior_experiences"][0]["id"], "exp-0001")
        card = json.loads((self.root / "packs" / "os" / "skills" / "sched.json").read_text(encoding="utf-8"))
        self.assertEqual(len(card["versions"]), 3)

    def test_skill_plan_human(self):
        self.init_data("os")
        p = self.lf("skill", "plan", "os", "--minutes", "30")
        self.assertIn("分钟规划", p.stdout)


if __name__ == "__main__":
    unittest.main()