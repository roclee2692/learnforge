"""LearnForge v1.1 通用全学科能力测试：三档价值分层、多模态漏斗压缩、大纲导入、声明式出题与跨学科验算器。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, funnel, grade as grading, human_skill as H, model, pipeline as P, service, verifiers  # noqa: E402
from learnforge.store import Data  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def _make_repo(tmp, packs=("linux", "dip", "german")):
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


class V11UniversalTests(unittest.TestCase):
    def test_new_cross_domain_verifiers(self):
        # 1. 语言挖空核对（支持德语变音 ASCII 容错）
        cloze = verifiers.get("lang.check_cloze")
        self.assertTrue(cloze("fährt", ["fährt"])["correct"])
        self.assertTrue(cloze("faehrt", ["fährt"])["correct"])
        self.assertTrue(cloze("strasse", ["Straße"])["correct"])
        self.assertFalse(cloze("fahren", ["fährt"])["correct"])

        # 2. Linux 命令与管道结构校验（允许选项顺序不同、短选项合并）
        lcmd = verifiers.get("linux.check_command")
        self.assertTrue(lcmd("grep -i error app.log | wc -l", ["grep", "rg"], ["-i"], ["error", "app.log"], pipe_stages=[["wc"]])["correct"])
        self.assertTrue(lcmd("grep -ni app.log -e error | wc -l", ["grep"], ["-i"], ["error", "app.log"], pipe_stages=[["wc"]])["correct"])
        self.assertFalse(lcmd("cat app.log", ["grep"], ["-i"])["correct"])

        # 3. DIP 2D 相关/卷积与直方图均衡
        conv = verifiers.get("dip.conv2d_point")
        img = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
        sharpen = [[0, -1, 0], [-1, 5, -1], [0, -1, 0]]
        self.assertEqual(conv(img, sharpen, 1, 1)["value"], 5)
        # 非对称核在 correlation 与 convolution 下结果不同
        asym = [[1, 0, -1], [0, 0, 0], [0, 0, 0]]
        self.assertNotEqual(conv(img, asym, 1, 1, mode="correlation")["value"],
                            conv(img, asym, 1, 1, mode="convolution")["value"])
        heq = verifiers.get("dip.hist_equalize")([0, 0, 0, 1, 2, 2, 3, 7], levels=8)
        self.assertEqual(heq["mapping"]["0"], 3)
        self.assertEqual(heq["mapping"]["2"], 5)

    def test_starter_packs_verify_and_declarative_generate(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = _make_repo(d, ("linux", "dip", "german"))
            # 默认 install_packs 仍保持向后兼容只装 db, os
            with tempfile.TemporaryDirectory() as d0:
                r0 = Path(d0)
                (r0 / "packs").mkdir(); (r0 / "bank").mkdir()
                self.assertEqual(cli.install_packs(r0), ["db", "os"])

            # 全部可验算种子题 100% 通过 grading.verify
            bank = data.bank()
            for q in bank.values():
                if q.get("verify") or q.get("type") == "sql":
                    v = grading.verify(data, q)
                    self.assertTrue(v["ok"], f"{q['id']} verify failed: {v}")

            # 三个新学科包都能通过声明式 templates.yaml 确定性出题，且 lookup 层默认不出题
            for pk in ("linux", "dip", "german"):
                g1 = P.generate_questions(data, pk, count=4, seed=42)
                g2 = P.generate_questions(data, pk, count=4, seed=42)
                self.assertGreaterEqual(len(g1["generated"]), 3)
                self.assertEqual([q["stem"] for q in g1["generated"]], [q["stem"] for q in g2["generated"]])
                # 验证所有生成题均非 lookup 层
                cmap = {c["id"]: c for c in data.concept_map(pk)}
                for q in g1["generated"]:
                    for cid in q["concept"]:
                        self.assertNotEqual(cmap[cid]["tier"], "lookup")

    def test_value_tiers_filter_lookup_from_study_plan_and_today(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = _make_repo(d, ("linux",))
            t = model.today(data, minutes=60, pack="linux")
            plan_ids = {it["concept"] for it in t["plan"]}
            lookup_ids = {it["concept"] for it in t["lookup_cards"]}
            self.assertIn("linux.awk_sed", lookup_ids)
            self.assertNotIn("linux.awk_sed", plan_ids)

            sp = H.build_study_plan(data, "linux", minutes=60)
            self.assertTrue(sp["lookup_cards"])
            self.assertNotIn("linux.awk_sed", {x["concept"] for x in sp["review_tasks"]})

            # 动态改分层
            res = H.set_concept_tier(data, "linux", "linux.env", "lookup", lookup_note="用时查 SSH 模板")
            self.assertEqual(res["tier"], "lookup")
            sp2 = H.build_study_plan(data, "linux", minutes=60)
            self.assertIn("linux.env", {x["concept"] for x in sp2["lookup_cards"]})

    def test_multimodal_gather_and_distill_funnel(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = _make_repo(d, ("german",))
            # 宽收集一条新播客 + 一条重复 URI（应自动去重）
            g1 = funnel.gather_resource(data, "german", {
                "kind": "resource", "media_type": "podcast", "evidence_level": "high",
                "title": "Slow German 慢速新闻", "uri": "https://slowgerman.com/",
                "summary": "适合 A2 过渡到 B1 的慢速真实语料。", "concepts": ["german.shadowing"],
            })
            self.assertFalse(g1["duplicate"])
            g_dup = funnel.gather_resource(data, "german", {
                "kind": "resource", "media_type": "podcast", "evidence_level": "medium",
                "title": "重复链接测试", "uri": "https://slowgerman.com/",
                "summary": "相同链接不应重复写入。",
            })
            self.assertTrue(g_dup["duplicate"])

            # 漏斗压缩筛选：剔除 anecdotal 噪音，分离避坑教训与多模态播放列表，并晋升为 distilled
            dis = funnel.distill_funnel(data, "german", min_evidence="medium", promote=True)
            self.assertEqual(dis["total_collected"], 6)
            self.assertEqual(dis["dropped_count"], 1)  # 睡眠学德语广告噪音被剔除
            self.assertGreaterEqual(len(dis["multimodal_playlist"]), 4)
            self.assertEqual(len(dis["pitfalls"]), 1)
            self.assertGreater(dis["compression_ratio"], 0.1)
            self.assertTrue(dis["promoted_ids"])
            # 验证已持久化 stage="distilled"
            exps = H.experiences(data, "german")
            self.assertTrue(any(e["id"] == g1["entry"]["id"] and e["stage"] == "distilled" for e in exps))

    def test_import_syllabus_one_click_and_service_tools(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = _make_repo(d, ("os",))
            outline = """
# 计算机视觉基础
- 相机成像与针孔模型 [core]
- 对极几何与单应矩阵 [core] (prereq: 相机成像与针孔模型)
# 应试推导
- 传统光流手算题 [exam_only]
# 工程现查索引
- OpenCV 相机标定函数签名 [lookup] :: 用时直接查 cv2.calibrateCamera 文档
"""
            dry = funnel.import_syllabus(data, "cv", outline, name="计算机视觉", domain="general", dry_run=True)
            self.assertNotIn("cv", data.packs())
            self.assertEqual(dry["tier_counts"], {"core": 2, "exam_only": 1, "lookup": 1})

            r = service.call("lf_import_syllabus", {
                "pack": "cv", "name": "计算机视觉", "domain": "general",
                "syllabus_text": outline, "dry_run": False,
            }, data)["data"]
            self.assertIn("cv", data.packs())
            cmap = {c["id"]: c for c in data.concept_map("cv")}
            self.assertEqual(len(cmap), 4)
            # 验证前置依赖自动从中文名解析成 ID
            epi = next(c for c in cmap.values() if "单应" in c["name"])
            self.assertEqual(len(epi["prereq"]), 1)
            self.assertIn(epi["prereq"][0], cmap)

    def test_cli_v11_commands_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            root, _ = _make_repo(d, ("german",))
            env = {**os.environ, "LF_DATA": str(root), "HOME": d, "PYTHONPATH": str(REPO / "src")}
            p = subprocess.run([sys.executable, "-m", "learnforge.cli", "distill", "german", "--promote", "--json"],
                               env=env, capture_output=True, text=True, check=True)
            obj = json.loads(p.stdout)
            self.assertEqual(obj["dropped_count"], 1)
            self.assertGreaterEqual(len(obj["multimodal_playlist"]), 3)


if __name__ == "__main__":
    unittest.main()
