"""Stage 3 门禁：语块卡 CRUD、FSRS 排期与幂等评分、语境挖空判分、多维 Rubric、德语包回归。"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import chunks, cli, grade as grading, selftest  # noqa: E402
from learnforge import diagnostics  # noqa: E402
from learnforge.store import Data, LFError, read_jsonl  # noqa: E402


def make_repo(tmp):
    root = Path(tmp) / "data"
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, ["german"])
    return root, Data(root)


def card(**kw):
    base = {"id": "de-x-0001", "sentence": "Er fährt mit dem Fahrrad.", "chunk": "fährt",
            "lang": "de", "concepts": ["german.verb"], "context_note": "V2 变位"}
    base.update(kw)
    return base


class ChunkCrudTests(unittest.TestCase):
    def test_add_list_and_validation(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = make_repo(d)
            before = len(chunks.list_chunks(data, "german"))
            r = chunks.add_chunk(data, "german", card())
            self.assertEqual(r["id"], "de-x-0001")
            self.assertEqual(len(chunks.list_chunks(data, "german")), before + 1)
            with self.assertRaises(LFError):
                chunks.add_chunk(data, "german", card())
            for bad in (
                card(id="de-x-0002", sentence="完全不含目标词。"),
                card(id="de-x-0003", audio_ref={"uri": "a.mp3", "start_s": 2, "end_s": 1}),
                card(id="de-x-0004", audio_ref={"uri": "a.mp3", "start_s": -1, "end_s": 1}),
                card(id="de-x-0005", article="the"),
                card(id="de-x-0006", concepts=["german.nope"]),
                card(id="bad id!"),
                card(id="de-x-0007", lang=""),
            ):
                with self.assertRaises(LFError):
                    chunks.add_chunk(data, "german", bad)

    def test_english_fields_and_audio(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = make_repo(d)
            r = chunks.add_chunk(data, "german", {
                "id": "en-x-0001", "sentence": "We need to take into account the costs.",
                "chunk": "take into account", "lang": "en",
                "paraphrases": ["consider", "factor in"], "register": "academic",
                "collocations": ["fully take into account"],
                "audio_ref": {"uri": "packs/german/sources/audio/a.mp3", "start_s": 0, "end_s": 1.5},
                "concepts": [],
            })
            self.assertEqual(r["paraphrases"], ["consider", "factor in"])
            self.assertEqual(r["audio_ref"]["end_s"], 1.5)


class ChunkFSRSTests(unittest.TestCase):
    def test_fsrs_schedule_and_idempotent_grading(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"LF_NOW": "2026-12-08T09:00:00"}):
                root, data = make_repo(d)
                chunks.add_chunk(data, "german", card())
                due = chunks.review_chunks(data, "german", count=50, now="2026-12-08T10:00:00")
                self.assertIn("de-x-0001", {c["id"] for c in due["chunks"]})
                r1 = chunks.grade_chunk_review(data, "german", "de-x-0001", 4,
                                               idempotency_key="k1",
                                               now="2026-12-08T10:00:00")
                self.assertEqual(r1["reviews"], 1)
                self.assertGreater(r1["stability"], 1)
                self.assertGreaterEqual(r1["interval_days"], 1)
                r2 = chunks.grade_chunk_review(data, "german", "de-x-0001", 4,
                                               idempotency_key="k1",
                                               now="2026-12-08T10:01:00")
                self.assertEqual(r2["stability"], r1["stability"])
                self.assertEqual(r2["due"], r1["due"])
                evs = [e for e in read_jsonl(root / "ledger" / "chunk_reviews.jsonl")
                       if e.get("chunk_id") == "de-x-0001"]
                self.assertEqual(len(evs), 1)

                soon = chunks.review_chunks(data, "german", count=50, now="2026-12-09T10:00:00")
                self.assertNotIn("de-x-0001", {c["id"] for c in soon["chunks"]})
                later = chunks.review_chunks(data, "german", count=50, now="2027-01-05T10:00:00")
                self.assertIn("de-x-0001", {c["id"] for c in later["chunks"]})

    def test_rating_validation(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = make_repo(d)
            for bad in (0, 5, True, "4"):
                with self.assertRaises(LFError):
                    chunks.grade_chunk_review(data, "german", "de-chunk-0001", bad)


class ClozeTests(unittest.TestCase):
    def test_german_umlaut_and_article_plural(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = make_repo(d)
            cards = {c["id"]: c for c in chunks.list_chunks(data, "german")}
            q = chunks.chunk_to_cloze_question(cards["de-chunk-0003"])  # fährt
            self.assertEqual(q["type"], "calc")
            self.assertIn("____", q["stem"])
            self.assertTrue(grading.grade(data, q, "faehrt")["correct"])
            self.assertFalse(grading.grade(data, q, "fahren")["correct"])
            self.assertTrue(grading.verify(data, q)["ok"])

            q1 = chunks.chunk_to_cloze_question(cards["de-chunk-0001"])
            ok = grading.grade(data, q1, {"blank": "einen Kaffee", "article": "der",
                                          "plural": "die Kaffees"})
            self.assertTrue(ok["correct"])
            partial = grading.grade(data, q1, {"blank": "einen Kaffee", "article": "die",
                                               "plural": "die Kaffees"})
            self.assertFalse(partial["correct"])
            self.assertAlmostEqual(partial["score"], 2 / 3, places=3)

    def test_english_paraphrase_matching(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = make_repo(d)
            en_card = {
                "id": "en-chunk-0001",
                "sentence": "We need to take into account the hidden costs.",
                "chunk": "take into account",
                "lang": "en",
                "paraphrases": ["consider", "factor in"],
                "register": "neutral / academic",
                "collocations": ["take ... into account", "fully take into account"],
                "context_note": "英文写作高频动词短语，后接名词或动名词。",
            }
            q = chunks.chunk_to_cloze_question(en_card)
            self.assertTrue(grading.grade(data, q, "consider")["correct"])
            self.assertTrue(grading.grade(data, q, "factor in")["correct"])
            self.assertTrue(grading.grade(data, q, "take into account")["correct"])
            self.assertFalse(grading.grade(data, q, "ignore")["correct"])

    def test_german_bundled_chunks_all_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            _, data = make_repo(d)
            cards = chunks.list_chunks(data, "german")
            self.assertGreaterEqual(len(cards), 4)
            for c in cards:
                q = chunks.chunk_to_cloze_question(c)
                self.assertTrue(grading.verify(data, q)["ok"], c["id"])
                self.assertTrue(grading.grade(data, q, q["answer"])["correct"], c["id"])
            report = selftest.run_selftest(data, "german")
            self.assertTrue(report["all_passed"], report)


class RubricProfileTests(unittest.TestCase):
    def _repo(self, d):
        root = Path(d) / "data"
        (root / "packs" / "test").mkdir(parents=True)
        (root / "bank").mkdir()
        (root / "ledger").mkdir()
        (root / "learnforge.yaml").write_text("x: 1\n", encoding="utf-8")
        (root / "packs" / "test" / "pack.yaml").write_text("name: T\n", encoding="utf-8")
        (root / "packs" / "test" / "map.yaml").write_text(
            json.dumps({"chapters": [{"id": "c", "name": "c",
                                      "concepts": [{"id": "test.a", "name": "a"}]}]}), encoding="utf-8")
        q = {"id": "test-gen-0001", "pack": "test", "concept": ["test.a"], "type": "short",
             "score": 5, "stem": "x"}
        (root / "bank" / "test.gen.jsonl").write_text(json.dumps(q) + "\n", encoding="utf-8")
        return root, Data(root)

    def test_weakest_dimension_ielts_scale(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._repo(d)
            rows = [
                {"t": "2026-01-01T09:00", "q": "test-gen-0001", "score": 0.7,
                 "rubric_scores": {"FC": 6, "LR": 2, "GRA": 7, "P": 5}},
                {"t": "2026-01-02T09:00", "q": "test-gen-0001", "score": 0.7,
                 "rubric_scores": {"FC": 6, "LR": 3, "GRA": 7, "P": 5}},
                {"t": "2026-01-03T09:00", "q": "test-gen-0001", "score": 0.7,
                 "rubric_scores": {"FC": 6, "LR": 4, "GRA": 7, "P": 5}},
            ]
            (root / "ledger" / "attempts.jsonl").write_text(
                "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            r = diagnostics.rubric_profile(data, "test", window=3)
            self.assertEqual(r["attempts_with_rubric"], 3)
            self.assertEqual(r["weakest_dimension"], "LR")
            self.assertEqual(r["scale"]["max"], 9.0)
            self.assertEqual(r["dimensions"]["LR"]["mean"], 3.0)
            self.assertEqual(r["dimensions"]["LR"]["floor"], 2.0)
            self.assertGreater(r["dimensions"]["LR"]["slope"], 0)
            self.assertIn("LR", r["recommendation"])
            self.assertIn("回升", r["recommendation"])

    def test_custom_unit_scale(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._repo(d)
            rows = [{"t": "2026-01-01T09:00", "q": "test-gen-0001", "score": 0.8,
                     "rubric_scores": {"fluency": 0.9, "accuracy": 0.4}}]
            (root / "ledger" / "attempts.jsonl").write_text(json.dumps(rows[0]) + "\n", encoding="utf-8")
            r = diagnostics.rubric_profile(data, "test", window=5)
            self.assertEqual(r["weakest_dimension"], "accuracy")
            self.assertEqual(r["scale"]["max"], 1.0)

    def test_empty_rubric(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = self._repo(d)
            r = diagnostics.rubric_profile(data, "test")
            self.assertEqual(r["attempts_with_rubric"], 0)
            self.assertIsNone(r["weakest_dimension"])


if __name__ == "__main__":
    unittest.main()