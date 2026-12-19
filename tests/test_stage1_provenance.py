"""Stage 1 门禁：来源硬审计、离线原文核验、反证冲突图谱与全链路集成。"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import cli, funnel, human_skill, notebooklm, provenance, service  # noqa: E402
from learnforge.store import Data, LFError, read_jsonl  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"


def make_repo(tmp, packs=("german", "dip")):
    root = Path(tmp) / "data"
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, list(packs))
    return root, Data(root)


def entry(**kw):
    base = {
        "kind": "method", "title": "示例方法", "summary": "示例摘要内容",
        "source": "示例来源", "evidence_level": "high", "applicability": "A1",
        "concepts": [], "source_type": "personal_note",
    }
    base.update(kw)
    return base


class CanonicalUrlTests(unittest.TestCase):
    def test_strip_tracking_and_domain(self):
        raw = "https://www.Example.org/a/b?utm_source=x&utm_medium=y&spm=1&ref=abc&fbclid=z&id=7#frag"
        canon, domain = provenance.canonicalize_url(raw)
        self.assertEqual(canon, "https://example.org/a/b?id=7")
        self.assertEqual(domain, "example.org")

    def test_same_page_different_utm_counts_once(self):
        a = provenance.canonicalize_url("https://example.org/p?utm_source=a")[0]
        b = provenance.canonicalize_url("https://example.org/p?utm_source=b&spm=9")[0]
        self.assertEqual(a, b)


class EnforcePolicyTests(unittest.TestCase):
    def test_pseudo_official_commercial_domain_forced_to_anecdotal(self):
        e = entry(source_type="official", raw_url="https://www.udemy.com/course/x?utm_source=ad",
                  verbatim_quote="这是一段超过十二个有效字符的原文摘录", retrieved_at="2026-01-02T03:04:05Z",
                  verified_original=True)
        r = provenance.enforce_evidence_policy(e)
        self.assertEqual(r["source_type"], "commercial")
        self.assertEqual(r["evidence_level"], "anecdotal")
        self.assertTrue(r["downgraded"])
        self.assertEqual(r["original_evidence_level"], "high")
        self.assertIn("commercial_domain", r["downgrade_reason"])
        self.assertEqual(r["canonical_url"], "https://udemy.com/course/x")

    def test_soft_ad_pattern_downgrades_even_if_official(self):
        e = entry(source_type="official", title="考研神器限时优惠",
                  summary="扫码加微信领取资料包", evidence_level="high")
        r = provenance.enforce_evidence_policy(e)
        self.assertEqual(r["evidence_level"], "anecdotal")
        self.assertTrue(r["downgraded"])
        self.assertIn("commercial_pattern", r["downgrade_reason"])

    def test_boolean_forgery_verified_true_rejected(self):
        e = entry(source_type="official", raw_url="not-a-url", verbatim_quote="short",
                  retrieved_at="yesterday", verified_original=True)
        r = provenance.enforce_evidence_policy(e)
        self.assertFalse(r["verified_original"])
        self.assertEqual(r["evidence_level"], "low")
        for reason in ("invalid_raw_url", "quote_too_short", "invalid_retrieved_at"):
            self.assertIn(reason, r["downgrade_reason"])

    def test_valid_official_keeps_high(self):
        e = entry(source_type="official", raw_url="https://example.org/doc",
                  verbatim_quote="This quote has more than twelve characters.",
                  retrieved_at="2026-01-02T03:04:05Z", verified_original=True,
                  evidence_level="high")
        r = provenance.enforce_evidence_policy(e)
        self.assertTrue(r["verified_original"])
        self.assertEqual(r["evidence_level"], "high")
        self.assertFalse(r.get("downgraded", False))
        self.assertEqual(len(r["content_sha256"]), 64)

    def test_search_summary_and_personal_note_caps(self):
        r1 = provenance.enforce_evidence_policy(entry(source_type="search_summary", evidence_level="high"))
        self.assertEqual(r1["evidence_level"], "low")
        self.assertIn("search_summary_cap", r1["downgrade_reason"])
        r2 = provenance.enforce_evidence_policy(entry(source_type="personal_note", evidence_level="high"))
        self.assertEqual(r2["evidence_level"], "medium")

    def test_invalid_source_type_rejected(self):
        with self.assertRaises(LFError):
            provenance.enforce_evidence_policy(entry(source_type="official-ish"))

    def test_local_source_quote_verification_and_sha(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d, ("german",))
            sd = root / "packs" / "german" / "sources"
            sd.mkdir(parents=True, exist_ok=True)
            text = "冠词的格变化需要结合语境反复操练。\n这里还有第二段内容。\n"
            (sd / "notes.md").write_text(text, encoding="utf-8")
            e = entry(source_type="official", raw_url="sources/notes.md",
                      verbatim_quote="冠词的格变化需要结合语境反复操练。",
                      retrieved_at="2026-01-02T03:04:05Z", verified_original=True)
            r = provenance.enforce_evidence_policy(e, data_root=root, pack="german")
            self.assertTrue(r["verified_original"])
            self.assertEqual(r["evidence_level"], "high")
            self.assertEqual(r["content_sha256"], hashlib.sha256(text.encode()).hexdigest())

    def test_local_source_mismatch_and_missing(self):
        with tempfile.TemporaryDirectory() as d:
            root, _ = make_repo(d, ("german",))
            sd = root / "packs" / "german" / "sources"
            sd.mkdir(parents=True, exist_ok=True)
            (sd / "notes.md").write_text("完全不同的正文内容，没有任何摘录。", encoding="utf-8")
            e = entry(source_type="paper", raw_url="packs/german/sources/notes.md",
                      verbatim_quote="这段话并不在源文件里出现。",
                      retrieved_at="2026-01-02", verified_original=True)
            r = provenance.enforce_evidence_policy(e, data_root=root, pack="german")
            self.assertFalse(r["verified_original"])
            self.assertIn("quote_mismatch", r["downgrade_reason"])
            self.assertEqual(r["evidence_level"], "low")

            e2 = entry(source_type="paper", raw_url="sources/nope.md",
                       verbatim_quote="这段摘录长度超过十二个字符。",
                       retrieved_at="2026-01-02", verified_original=True)
            r2 = provenance.enforce_evidence_policy(e2, data_root=root, pack="german")
            self.assertFalse(r2["verified_original"])
            self.assertIn("local_source_missing", r2["downgrade_reason"])

    def test_local_path_traversal_and_holdout_never_read(self):
        with tempfile.TemporaryDirectory() as d:
            root, _ = make_repo(d, ("german",))
            (root / "holdout").mkdir(exist_ok=True)
            (root / "holdout" / "secret.jsonl").write_text('{"stem":"秘密"}', encoding="utf-8")
            for raw in ("sources/../../holdout/secret.jsonl", "packs/german/sources/../../../holdout/secret.jsonl"):
                e = entry(source_type="official", raw_url=raw,
                          verbatim_quote="这是一段超过十二个有效字符的摘录",
                          retrieved_at="2026-01-02T00:00:00", verified_original=True)
                r = provenance.enforce_evidence_policy(e, data_root=root, pack="german")
                self.assertFalse(r["verified_original"])
                self.assertIn("path_traversal", r["downgrade_reason"])

    def test_repository_level_policy_extension(self):
        with tempfile.TemporaryDirectory() as d:
            root, _ = make_repo(d, ("german",))
            (root / "provenance_policy.yaml").write_text(
                "commercial_domains: [example.net]\ncommercial_patterns: [内部优惠]\n", encoding="utf-8")
            e = entry(source_type="official", raw_url="https://example.net/x", evidence_level="high")
            r = provenance.enforce_evidence_policy(e, data_root=root, pack="german")
            self.assertEqual(r["source_type"], "commercial")
            self.assertEqual(r["evidence_level"], "anecdotal")


class AuditTests(unittest.TestCase):
    def test_audit_dedup_conflicts_and_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d, ("german",))
            common = dict(concepts=["german.case"], source_type="official",
                          retrieved_at="2026-01-02T00:00:00", verified_original=True,
                          verbatim_quote="这是一段足够长的官方原文摘录内容。")
            human_skill.add_experience(data, "german", entry(
                title="官方说法甲", summary="支持观点甲", raw_url="https://example.org/a?utm_source=1", **common))
            human_skill.add_experience(data, "german", entry(
                title="官方说法乙", summary="支持观点乙", raw_url="https://example.org/a?utm_source=2",
                evidence_level="medium", counter_evidence=["在 B1 以上语境需要调整语序。"], **common))
            human_skill.add_experience(data, "german", entry(
                title="软文课程", summary="扫码加微信领资料", source_type="official",
                evidence_level="high", concepts=["german.case"], raw_url="https://udemy.com/course/x"))
            human_skill.add_experience(data, "german", entry(
                title="未核验帖子", summary="没有原文", source_type="primary_post",
                evidence_level="high", concepts=["german.verb"], raw_url="https://forum.example/x"))

            audit = provenance.audit_pack_provenance(data, "german")
            self.assertGreaterEqual(audit["total"], 4)
            self.assertEqual(audit["by_source_type"].get("commercial", 0), 1)
            self.assertGreaterEqual(audit["commercial_count"], 1)
            self.assertGreaterEqual(audit["unverified_count"], 1)
            self.assertGreaterEqual(audit["downgraded_count"], 2)
            self.assertGreaterEqual(audit["with_counter_evidence"], 1)
            self.assertTrue(0 <= audit["integrity_score"] <= 1)
            group = next(g for g in audit["conflict_groups"] if g["concept"] == "german.case")
            # 同页不同 utm 只计 1 票
            urls = [s["canonical_url"] for s in group["supports"] if s["canonical_url"]]
            self.assertEqual(len(urls), len(set(urls)))
            self.assertTrue(group["conflict"])
            self.assertTrue(any(c["counter_evidence"] for c in group["counters"]))
            titles = {s["title"] for s in group["supports"]}
            self.assertIn("官方说法甲", titles)
            self.assertIn("软文课程", titles)

    def test_legacy_entry_without_provenance_fields(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d, ("german",))
            path = root / "packs" / "german" / "experiences.jsonl"
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"id": "exp-9999", "kind": "tip", "title": "旧条目", "summary": "旧摘要",
                                    "source": "旧来源", "evidence_level": "high", "applicability": "通用",
                                    "concepts": []}, ensure_ascii=False) + "\n")
            audit = provenance.audit_pack_provenance(data, "german")
            self.assertGreaterEqual(audit["total"], 1)
            self.assertTrue(0 <= audit["integrity_score"] <= 1)

    def test_audit_never_reads_holdout(self):
        with tempfile.TemporaryDirectory() as d:
            root, _ = make_repo(d, ("german",))
            (root / "holdout").mkdir(exist_ok=True)
            (root / "holdout" / "secret.jsonl").write_text('{"stem":"盲测"}', encoding="utf-8")
            script = r'''
import sys, json
sys.path.insert(0, sys.argv[1])
viol = []
def hook(event, args):
    if event == "open":
        p = args[0] if args else ""
        if isinstance(p, str) and "holdout" in p.replace("\\", "/").split("/"):
            viol.append(p)
sys.addaudithook(hook)
from learnforge.store import Data
from learnforge import provenance
from pathlib import Path
a = provenance.audit_pack_provenance(Data(Path(sys.argv[2])), "german")
print(json.dumps({"violations": viol, "total": a["total"]}))
'''
            env = {**os.environ, "PYTHONPATH": str(SRC)}
            p = subprocess.run([sys.executable, "-B", "-c", script, str(SRC), str(root)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)
            doc = json.loads(p.stdout.strip())
            self.assertEqual(doc["violations"], [])


class IntegrationTests(unittest.TestCase):
    def test_add_experience_persists_enforced_fields(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d, ("german",))
            r = human_skill.add_experience(data, "german", entry(
                title="课程软文", summary="限时优惠，扫码加微信", source_type="official",
                evidence_level="high", raw_url="https://www.udemy.com/course/y?utm_source=z"))
            self.assertEqual(r["source_type"], "commercial")
            self.assertEqual(r["evidence_level"], "anecdotal")
            self.assertTrue(r["downgraded"])
            self.assertEqual(r["canonical_url"], "https://udemy.com/course/y")
            stored = read_jsonl(root / "packs" / "german" / "experiences.jsonl")[-1]
            self.assertEqual(stored["downgrade_reason"], r["downgrade_reason"])

    def test_gather_and_distill_expose_audit_and_conflicts(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d, ("german",))
            g = funnel.gather_resource(data, "german", {
                "kind": "resource", "title": "商业课程", "summary": "购买链接与优惠券",
                "source_type": "official", "raw_url": "https://taobao.com/item/1",
                "evidence_level": "high", "media_type": "video", "uri": "https://taobao.com/item/1",
                "concepts": ["german.case"],
            })
            self.assertFalse(g["duplicate"])
            self.assertEqual(g["entry"]["evidence_level"], "anecdotal")
            dis = funnel.distill_funnel(data, "german", min_evidence="low")
            self.assertIn("conflicts", dis)
            self.assertIn("audit_summary", dis)
            self.assertIn("integrity_score", dis["audit_summary"])

    def test_notebooklm_import_dry_run_and_write_enforce(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d, ("german",))
            bundle = Path(d) / "insights.json"
            bundle.write_text(json.dumps([
                {"kind": "insight", "title": "商业伪官方", "summary": "限时优惠课程",
                 "source": "某课程", "evidence_level": "high", "applicability": "A1",
                 "source_type": "official", "raw_url": "https://jd.com/item/2",
                 "concepts": []},
                {"kind": "tip", "title": "个人笔记", "summary": "每天十五分钟跟读",
                 "source": "本人", "evidence_level": "medium", "applicability": "A1",
                 "source_type": "personal_note", "concepts": []},
            ], ensure_ascii=False), encoding="utf-8")
            before = (root / "packs" / "german" / "experiences.jsonl").read_bytes()
            dry = notebooklm.import_notebook_insights(data, "german", bundle, dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual((root / "packs" / "german" / "experiences.jsonl").read_bytes(), before)
            self.assertEqual(len(dry["accepted"]), 2)
            self.assertEqual(len(dry["policy_downgrades"]), 1)
            self.assertEqual(dry["policy_downgrades"][0]["evidence_level"], "anecdotal")

            wet = notebooklm.import_notebook_insights(data, "german", bundle, dry_run=False)
            self.assertEqual(len(wet["saved_ids"]), 2)
            recs = [r for r in read_jsonl(root / "packs" / "german" / "experiences.jsonl")
                    if r["id"] in wet["saved_ids"]]
            commercial = next(r for r in recs if r["title"] == "商业伪官方")
            self.assertEqual(commercial["evidence_level"], "anecdotal")
            self.assertTrue(commercial["downgraded"])

    def test_notebooklm_export_lists_audit_and_manifest_sha(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d, ("german",))
            human_skill.add_experience(data, "german", entry(
                title="有反证的官方条目", summary="官方支持观点", source_type="official",
                evidence_level="high", raw_url="https://example.org/p?utm_source=x",
                verbatim_quote="这是一段足够长的官方原文摘录内容。",
                retrieved_at="2026-01-02T00:00:00", verified_original=True,
                applicability_conditions=["仅适用于书面语"], counter_evidence=["口语中常用另一种语序"],
                concepts=["german.case"]))
            human_skill.add_experience(data, "german", entry(
                title="降级软文", summary="扫码领优惠券", source_type="official",
                evidence_level="high", raw_url="https://udemy.com/course/q", concepts=["german.case"]))
            out = Path(d) / "bundle"
            r = notebooklm.export_notebook_bundle(data, "german", out)
            names = {f["file"] for f in r["files"]}
            self.assertIn("06-provenance-audit.md", names)
            doc = (out / "06-provenance-audit.md").read_text(encoding="utf-8")
            self.assertIn("降级原因", doc)
            self.assertIn("反例边界", doc)
            self.assertIn("适用前提", doc)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["schema_version"], "2.0")
            self.assertEqual(len(manifest["file_list_sha256"]), 64)
            self.assertGreaterEqual(len(manifest["provenance"]["downgraded_entries"]), 1)
            self.assertTrue(any(g["counters"] for g in manifest["provenance"]["conflict_groups"]))
            recomputed = hashlib.sha256(json.dumps(manifest["files"], ensure_ascii=False,
                                                   sort_keys=True).encode()).hexdigest()
            self.assertEqual(recomputed, manifest["file_list_sha256"])


if __name__ == "__main__":
    unittest.main()