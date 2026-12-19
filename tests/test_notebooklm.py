"""Google NotebookLM 可插拔离线适配层测试：导出、零盲测审计、密钥脱敏、回流导入与状态回退。"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, human_skill as H, notebooklm as N  # noqa: E402
from learnforge.store import Data, LFError  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def _make_repo(tmp):
    root = Path(tmp)
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
    cli.install_packs(root, ["os", "db"])
    return root, Data(root)


class NotebookLMTests(unittest.TestCase):
    def test_export_bundle_zero_holdout_and_secret_redaction(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = _make_repo(d)
            # 放入高/低证据经验、技能卡、教学笔记（故意夹带敏感词）与盲测文件
            H.add_experience(data, "os", {
                "kind": "method", "title": "先画甘特图", "summary": "按到达时间排序画图，避免 sk-1234567890abcdef 泄露",
                "source": "经典教材", "evidence_level": "high", "applicability": "调度计算", "concepts": ["os.sched.algos"],
            })
            H.add_experience(data, "os", {
                "kind": "tip", "title": "道听途说", "summary": "低证据条目不应进精选包",
                "source": "传闻", "evidence_level": "anecdotal", "applicability": "泛化", "concepts": [],
            })
            H.compile_skill(data, "os", {"id": "sk-sched", "name": "调度三步法", "steps": ["排到达", "画甘特图", "求均值"]})
            notes = root / "learner" / "teaching-notes.md"
            notes.parent.mkdir(parents=True, exist_ok=True)
            notes.write_text("api_key=super_secret_token_99999\n记住时钟置换访问位先清 0。\n", encoding="utf-8")

            hd = root / "holdout"
            hd.mkdir()
            secret_marker = "HOLDOUT_SECRET_MARKER_XYZ987"
            (hd / "os-final.jsonl").write_text(json.dumps({"id": "os-h-1", "stem": secret_marker}) + "\n", encoding="utf-8")

            # 在独立子进程里挂 sys.addaudithook 验证导出绝不打开 holdout 原文
            out_dir = Path(d) / "nb_export"
            probe = f"""
import sys, json
sys.path.insert(0, {str(REPO / 'src')!r})
reads = []
def hook(ev, args):
    if ev == "open" and args and "holdout" in str(args[0]) and str(args[0]).endswith(".jsonl"):
        reads.append(str(args[0]))
sys.addaudithook(hook)
from pathlib import Path
from learnforge.store import Data
from learnforge import notebooklm as N
r = N.export_notebook_bundle(Data(Path({str(root)!r})), "os", Path({str(out_dir)!r}))
print(json.dumps({{"reads": reads, "res": r}}, ensure_ascii=False))
"""
            proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["reads"], [])
            res = payload["res"]
            self.assertTrue(res["holdout_excluded"])
            self.assertEqual(res["counts"]["experiences_exported"], 1)
            self.assertEqual(res["counts"]["experiences_filtered_low"], 1)
            self.assertEqual(res["counts"]["skills_exported"], 1)
            self.assertTrue((out_dir / "manifest.json").exists())

            # 全目录内容零盲测泄露、零明文密钥
            all_text = "\n".join(f.read_text(encoding="utf-8") for f in out_dir.iterdir() if f.is_file())
            self.assertNotIn(secret_marker, all_text)
            self.assertNotIn("sk-1234567890abcdef", all_text)
            self.assertNotIn("super_secret_token_99999", all_text)
            self.assertIn("[REDACTED]", all_text)

    def test_import_insights_json_and_markdown_dry_run_and_dedup(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = _make_repo(d)
            md = Path(d) / "nb_study_guide.md"
            md.write_text(
                "# NotebookLM 学习指南\n\n"
                "## 页面置换 Belady 异常边界\n"
                "- kind: pitfall\n"
                "- evidence_level: high\n"
                "- source: NotebookLM 多源综合\n"
                "- applicability: 虚拟内存置换对比\n"
                "- concepts: os.vm.replace\n\n"
                "FIFO 不满足栈性质，增加物理块反而可能增加缺页率；LRU 与 OPT 无此异常。\n\n"
                "## 无效知识点测试\n"
                "- kind: tip\n"
                "- concepts: os.not_exists\n\n"
                "应被校验拒绝。\n",
                encoding="utf-8",
            )
            dry = N.import_notebook_insights(data, "os", md, dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(len(dry["accepted"]), 1)
            self.assertEqual(len(dry["rejected"]), 1)
            self.assertEqual(dry["saved_ids"], [])
            self.assertEqual(len(H.experiences(data, "os")), 0)

            saved = N.import_notebook_insights(data, "os", md, dry_run=False)
            self.assertEqual(len(saved["saved_ids"]), 1)
            self.assertEqual(len(H.experiences(data, "os")), 1)

            # 再次导入相同内容应判重复，不重复写入
            dup = N.import_notebook_insights(data, "os", md, dry_run=False)
            self.assertEqual(len(dup["duplicates"]), 1)
            self.assertEqual(dup["saved_ids"], [])
            self.assertEqual(len(H.experiences(data, "os")), 1)

            # JSON 格式导入
            js = Path(d) / "faq.json"
            js.write_text(json.dumps({
                "insights": [{
                    "kind": "method", "title": "时钟置换扫描法", "summary": "访问位为 1 清 0 后移，为 0 直接替换。",
                    "source": "NotebookLM FAQ", "evidence_level": "medium",
                    "applicability": "CLOCK 算法", "concepts": ["os.vm.replace"],
                }]
            }, ensure_ascii=False), encoding="utf-8")
            r_js = N.import_notebook_insights(data, "os", js, dry_run=False)
            self.assertTrue(r_js["ok"])
            self.assertEqual(len(r_js["saved_ids"]), 1)
            self.assertEqual(len(H.experiences(data, "os")), 2)

    def test_status_offline_and_cli_graceful_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = _make_repo(d)
            st_off = N.notebooklm_status(data, mode="offline")
            self.assertTrue(st_off["available"])
            self.assertFalse(st_off["cloud_synced"])

            # 即使没有 notebooklm CLI 也不崩溃，诚实返回回退建议
            old_path = os.environ.get("PATH", "")
            old_auth = os.environ.pop("NOTEBOOKLM_STORAGE_STATE", None)
            try:
                os.environ["PATH"] = ""
                st_cli = N.notebooklm_status(data, mode="cli")
                self.assertFalse(st_cli["available"])
                self.assertEqual(st_cli["fallback"], "offline")
                self.assertFalse(st_cli["cloud_synced"])
            finally:
                os.environ["PATH"] = old_path
                if old_auth is not None:
                    os.environ["NOTEBOOKLM_STORAGE_STATE"] = old_auth

            with self.assertRaises(LFError):
                N.notebooklm_status(data, mode="invalid")

    def test_cli_notebooklm_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            root, _ = _make_repo(d)
            out_dir = Path(d) / "cli_nb"
            env = {**os.environ, "LF_DATA": str(root), "HOME": d, "PYTHONPATH": str(REPO / "src")}
            p1 = subprocess.run([sys.executable, "-m", "learnforge.cli", "notebooklm", "status", "--json"],
                                env=env, capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(p1.stdout)["available"])

            p2 = subprocess.run([sys.executable, "-m", "learnforge.cli", "notebooklm", "export", "os", "--out", str(out_dir), "--json"],
                                env=env, capture_output=True, text=True, check=True)
            obj = json.loads(p2.stdout)
            self.assertTrue(obj["holdout_excluded"])
            self.assertTrue((out_dir / "manifest.json").exists())


if __name__ == "__main__":
    unittest.main()
