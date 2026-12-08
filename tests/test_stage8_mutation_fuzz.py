"""Stage 8 门禁：60 变异体审计报告 + 固定种子属性不变量模糊测试（1,200+ 组）。

覆盖：
- 存储/索引随机操作序列后与纯 JSONL 逐字段等价
- 来源策略单调上限
- 去偏体检/技能 A/B 数学不变量
- 语块 FSRS 闭环与挖空往返
- Python/Shell 混淆载荷沙箱零逃逸
"""
import json
import os
import random
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import learnforge.store as st  # noqa: E402
from learnforge import (chunks, cli, diagnostics, grade as grading,  # noqa: E402
                        provenance, sandbox, verifiers)
from learnforge.index_store import IndexStore, clear_cache as clear_index  # noqa: E402
from learnforge.store import (Data, append_jsonl, atomic_write_text, read_jsonl,  # noqa: E402
                              repair_jsonl)

REPO = Path(__file__).resolve().parents[1]
CASES = {"storage": 0, "provenance": 0, "diagnostics": 0, "chunks": 0, "sandbox_py": 0,
         "sandbox_sh": 0}


def clear_all():
    clear_index()
    chunks.clear_cache()
    diagnostics.clear_cache()
    for name in ("_BANK_CACHE", "_MAP_CACHE", "_PACK_CACHE", "_META_CACHE",
                 "_BANK_DISK_CACHE", "_BANK_DISK_CACHE"):
        getattr(st, name, {}).clear()


def make_pack(tmp, concepts=("fz.a", "fz.b", "fz.c")):
    root = Path(tmp) / "data"
    (root / "packs" / "fz").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    (root / "packs" / "fz" / "pack.yaml").write_text("name: Fuzz\nmode: exam\n", encoding="utf-8")
    doc = {"chapters": [{"id": "c1", "name": "c1",
                         "concepts": [{"id": c, "name": c, "prereq": []} for c in concepts]}]}
    (root / "packs" / "fz" / "map.yaml").write_text(json.dumps(doc), encoding="utf-8")
    (root / "packs" / "fz" / "blueprint.yaml").write_text(
        json.dumps({"weights": {c: 1 for c in concepts}, "types": {}}), encoding="utf-8")
    return root


class MutationReportTests(unittest.TestCase):
    def test_report_threshold_and_equivalence_evidence(self):
        path = REPO / "reports" / "mutation_audit.json"
        self.assertTrue(path.exists())
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(doc["total_mutants"], 60)
        self.assertGreaterEqual(doc["kill_rate"], 0.92)
        self.assertEqual(set(doc["targets"]), {"provenance", "diagnostics", "sandbox", "store", "chunks"})
        self.assertIn("baseline", doc)
        self.assertLessEqual(doc["baseline"]["kill_rate"], doc["kill_rate"])
        for eq in doc.get("equivalents", []):
            for key in ("id", "file", "line", "proof"):
                self.assertIn(key, eq)
                self.assertTrue(str(eq[key]).strip())
        for sid in doc.get("surviving_ids", []):
            self.assertTrue(any(eq["id"] == sid for eq in doc.get("equivalents", [])), sid)


class StorageIndexFuzz(unittest.TestCase):
    def test_random_operation_sequences_equivalent(self):
        rng = random.Random(20261208)
        with tempfile.TemporaryDirectory() as d:
            root = make_pack(d)
            path = root / "ledger" / "attempts.jsonl"
            for case in range(250):
                clear_all()
                path.write_text("", encoding="utf-8")
                (root / "ledger" / ".v2_index.sqlite3").unlink(missing_ok=True)
                records = []
                for op in range(rng.randint(8, 30)):
                    kind = rng.choice(["append", "overwrite", "bad", "repair", "truncate",
                                       "delete_index", "corrupt_index"])
                    if kind == "append":
                        rec = {"q": f"fz-{case}-{op}", "score": rng.choice([0, 0.5, 1]),
                               "i": op, "case": case}
                        append_jsonl(path, rec)
                        records.append(rec)
                    elif kind == "overwrite":
                        records = records + [{"q": f"fz-{case}-{op}-w", "score": 1, "i": op}]
                        atomic_write_text(path, "\n".join(json.dumps(r) for r in records) + "\n")
                    elif kind == "bad":
                        with path.open("ab") as f:
                            f.write(b"\x00bad\n")
                            if rng.random() < 0.4:
                                f.write(b'{"truncated":')
                    elif kind == "repair":
                        repair_jsonl(path, dry_run=False)
                    elif kind == "truncate":
                        raw = path.read_bytes()
                        if raw:
                            path.write_bytes(raw[:rng.randrange(len(raw) + 1)])
                    elif kind == "delete_index":
                        for p in (root / "ledger").glob(".v2_index*"):
                            p.unlink(missing_ok=True)
                    else:
                        (root / "ledger" / ".v2_index.sqlite3").write_bytes(b"not a database")
                repair_jsonl(path, dry_run=False)
                pure = read_jsonl(path)
                indexed = IndexStore(root).records("ledger/attempts.jsonl")
                self.assertEqual(indexed, pure, f"case {case}")
                CASES["storage"] += 1


class ProvenanceFuzz(unittest.TestCase):
    def test_random_policy_caps_and_url_canonicalization(self):
        rng = random.Random(81)
        with tempfile.TemporaryDirectory() as d:
            root = make_pack(d)
            sd = root / "packs" / "fz" / "sources"
            sd.mkdir(parents=True, exist_ok=True)
            file_text = ("This is a valid verbatim quote number one for fuzz testing.\n"
                         "Zweite gültige Textstelle mit Umlauten äöü und Straße.\n")
            (sd / "notes.md").write_text(file_text, encoding="utf-8")
            quotes = ["This is a valid verbatim quote number one for fuzz testing.",
                      "Zweite gültige Textstelle mit Umlauten äöü und Straße.",
                      "short", "", "This quote is definitely not present in the local file."]
            types = list(provenance.SOURCE_TYPES)
            for case in range(300):
                source_type = rng.choice(types)
                raw_url = rng.choice([
                    "https://example.org/a?utm_source=x&utm_medium=y&id=1",
                    "https://example.org/b?spm=1&ref=abc&fbclid=z",
                    "https://www.udemy.com/course/x",
                    "https://search.example/q?utm_campaign=z",
                    "sources/notes.md",
                    "sources/../../holdout/secret.jsonl",
                    "", "not-a-url",
                ])
                quote = rng.choice(quotes)
                verified = rng.choice([True, False, None])
                evidence = rng.choice(["high", "medium", "low", "anecdotal"])
                entry = {"kind": "method", "title": "neutral title", "summary": "neutral summary",
                         "source": "neutral", "applicability": "general", "concepts": [],
                         "source_type": source_type, "raw_url": raw_url,
                         "verbatim_quote": quote, "evidence_level": evidence,
                         "verified_original": verified,
                         "retrieved_at": rng.choice(["2026-01-02T03:04:05Z", "2026-01-02", "bad", ""])}
                r = provenance.enforce_evidence_policy(entry, data_root=root, pack="fz")
                rank = provenance.EVIDENCE_RANK[r["evidence_level"]]
                commercial = "udemy.com" in r.get("canonical_domain", "")
                if commercial:
                    self.assertEqual(rank, 0)
                elif source_type == "search_summary":
                    self.assertLessEqual(rank, 1)
                elif source_type == "personal_note":
                    self.assertLessEqual(rank, 2)
                elif not r["verified_original"]:
                    self.assertLessEqual(rank, 1)
                elif source_type in ("primary_post", "community_consensus"):
                    if provenance._effective_len(quote) < 12:
                        self.assertLessEqual(rank, 1)
                canon = r["canonical_url"]
                for token in ("utm_", "spm=", "ref=", "fbclid="):
                    self.assertNotIn(token, canon)
                if raw_url == "sources/notes.md" and r["verified_original"]:
                    self.assertEqual(len(r["content_sha256"]), 64)
                    self.assertIn(quote, file_text)
                if "holdout" in raw_url:
                    self.assertFalse(r["verified_original"])
                CASES["provenance"] += 1


class DiagnosticsFuzz(unittest.TestCase):
    def _fill(self, root, rng, seed):
        concepts = ["fz.a", "fz.b", "fz.c"]
        (root / "packs" / "fz" / "blueprint.yaml").write_text(
            json.dumps({"weights": {c: rng.choice([1, 2, 3]) for c in concepts}, "types": {}}),
            encoding="utf-8")
        bank = []
        for i in range(6):
            bank.append({"id": f"fz-{seed}-{i}", "pack": "fz", "concept": [concepts[i % 3]],
                         "type": "choice", "score": 2, "stem": "x", "options": {"A": "a"},
                         "answer": "A", "difficulty": {"est": rng.choice([0.2, 0.5, 0.8])},
                         "source": "gen"})
        (root / "bank" / "fz.gen.jsonl").write_text(
            "\n".join(json.dumps(q) for q in bank) + "\n", encoding="utf-8")
        attempts = []
        for i in range(rng.randint(20, 80)):
            q = bank[i % len(bank)]
            attempts.append({"t": (datetime(2026, 1, 1) + timedelta(days=i % 10, hours=i % 5)).isoformat(),
                             "q": q["id"], "score": rng.choice([0.0, 0.5, 1.0]),
                             "seconds": rng.randint(5, 60), "hints_used": rng.choice([0, 0, 1]),
                             "skill_id": "skA" if i % 2 else "skB"})
        (root / "ledger" / "attempts.jsonl").write_text(
            "\n".join(json.dumps(a) for a in attempts) + "\n", encoding="utf-8")
        clear_all()

    def test_random_ledger_math_invariants(self):
        rng = random.Random(2026)
        with tempfile.TemporaryDirectory() as d:
            root = make_pack(d)
            for case in range(80):
                self._fill(root, rng, case)
                data = Data(root)
                tr = diagnostics.compute_trajectory(data, "fz")
                self.assertGreaterEqual(tr["rolling_floor"], 0.0)
                self.assertLessEqual(tr["rolling_floor"], tr["rolling_median"])
                self.assertLessEqual(tr["rolling_median"], 1.0)
                self.assertGreaterEqual(tr["band_spread"], 0.0)
                self.assertLessEqual(tr["band_spread"], 1.0)
                self.assertGreaterEqual(tr["adjusted_accuracy"], 0.0)
                self.assertLessEqual(tr["adjusted_accuracy"], 1.0)
                for day in tr["days"]:
                    self.assertGreaterEqual(day["rolling_floor"], 0.0)
                    self.assertLessEqual(day["rolling_floor"], day["rolling_median"])
                    self.assertLessEqual(day["rolling_median"], 1.0)

                bp = root / "packs" / "fz" / "blueprint.yaml"
                doc = json.loads(bp.read_text(encoding="utf-8"))
                k = rng.choice([0.2, 0.5, 2.0, 7.0])
                doc["weights"] = {x: float(v) * k for x, v in doc["weights"].items()}
                bp.write_text(json.dumps(doc), encoding="utf-8")
                clear_all()
                scaled = diagnostics.compute_trajectory(Data(root), "fz")
                self.assertLessEqual(abs(scaled["adjusted_accuracy"] - tr["adjusted_accuracy"]), 1e-3)

                r1 = diagnostics.evaluate_skills_from_ledger(Data(root), "fz", seed=42)
                clear_all()
                r2 = diagnostics.evaluate_skills_from_ledger(Data(root), "fz", seed=42)
                self.assertEqual(json.dumps(r1, sort_keys=True), json.dumps(r2, sort_keys=True))
                CASES["diagnostics"] += 1

    def test_ab_swap_symmetry_and_seed_reproducibility(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_pack(d, ("fz.a", "fz.b"))
            bp = root / "packs" / "fz" / "blueprint.yaml"
            bp.write_text(json.dumps({"weights": {"fz.a": 1, "fz.b": 1}, "types": {}}), encoding="utf-8")
            qs = []
            for i, c in enumerate(["fz.a", "fz.b"]):
                q = {"id": f"fz-ab-{i}", "pack": "fz", "concept": [c], "type": "choice",
                     "score": 1, "stem": "x", "options": {"A": "a"}, "answer": "A",
                     "difficulty": {"est": 0.5}, "source": "gen"}
                qs.append(q)
            (root / "bank" / "fz.gen.jsonl").write_text(
                "\n".join(json.dumps(q) for q in qs) + "\n", encoding="utf-8")
            for case in range(20):
                lines = []
                for i in range(24):
                    lines.append({"t": (datetime(2026, 1, 1) + timedelta(days=i % 10)).isoformat(),
                                  "q": qs[0]["id"], "score": 1.0, "skill_id": "A",
                                  "seconds": 20})
                    lines.append({"t": (datetime(2026, 1, 1) + timedelta(days=i % 10)).isoformat(),
                                  "q": qs[1]["id"], "score": 0.5, "skill_id": "B",
                                  "seconds": 20})
                (root / "ledger" / "attempts.jsonl").write_text(
                    "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
                clear_all()
                before = diagnostics.evaluate_skills_from_ledger(Data(root), "fz", seed=42)
                swapped = [dict(x, skill_id=("B" if x["skill_id"] == "A" else "A")) for x in lines]
                (root / "ledger" / "attempts.jsonl").write_text(
                    "\n".join(json.dumps(x) for x in swapped) + "\n", encoding="utf-8")
                clear_all()
                after = diagnostics.evaluate_skills_from_ledger(Data(root), "fz", seed=42)
                a0, a1 = before["skills"].get("A"), after["skills"].get("A")
                self.assertIsNotNone(a0)
                self.assertIsNotNone(a1)
                self.assertAlmostEqual(a1["ab"]["effect"], -a0["ab"]["effect"], places=3)
                self.assertAlmostEqual(a1["ab"]["ci95"][0], -a0["ab"]["ci95"][1], places=3)
                self.assertAlmostEqual(a1["ab"]["ci95"][1], -a0["ab"]["ci95"][0], places=3)
                self.assertAlmostEqual(a1["ab"]["p_value"], a0["ab"]["p_value"], places=5)
                CASES["diagnostics"] += 1


class ChunkFSRSFuzz(unittest.TestCase):
    def test_random_rating_sequences_and_cloze_roundtrip(self):
        rng = random.Random(314)
        with tempfile.TemporaryDirectory() as d:
            root = make_pack(d)
            clear_all()
            data = Data(root)
            for case in range(150):
                clear_all()
                lang = rng.choice(["de", "en"])
                if lang == "de":
                    chunk = rng.choice(["fährt", "Straße", "der Hund", "die Katze"])
                    sentence = rng.choice([f"Er {chunk} schnell.", f"Ich sehe {chunk} hier.",
                                           f"Das ist {chunk}."])
                    if chunk not in sentence:
                        sentence = f"Satz: {chunk}."
                    card = {"id": f"fz-de-{case:04d}", "sentence": sentence, "chunk": chunk,
                            "lang": "de", "article": rng.choice(["der", "die", "das", ""]),
                            "plural": rng.choice(["die Hunde", "die Katzen", ""]),
                            "case_hint": "Nominativ", "concepts": []}
                else:
                    chunk = rng.choice(["take into account", "give up", "look after"])
                    card = {"id": f"fz-en-{case:04d}",
                            "sentence": f"We should {chunk} the details.",
                            "chunk": chunk, "lang": "en",
                            "paraphrases": rng.choice([["consider"], ["factor in"], []]),
                            "register": "neutral", "collocations": ["collocation"],
                            "concepts": []}
                chunks.add_chunk(data, "fz", card)
                q = chunks.chunk_to_cloze_question(card)
                self.assertTrue(grading.verify(data, q)["ok"])
                self.assertTrue(grading.grade(data, q, q["answer"])["correct"])
                stored = next(c for c in chunks.list_chunks(data, "fz") if c["id"] == card["id"])
                self.assertEqual(stored["id"], card["id"])
                t = datetime(2026, 1, 1, 9, 0)
                last = t
                for step in range(rng.randint(1, 8)):
                    rating = rng.randint(1, 4)
                    r = chunks.grade_chunk_review(data, "fz", card["id"], rating, now=last)
                    self.assertGreater(r["stability"], 0)
                    self.assertGreaterEqual(r["difficulty"], 1)
                    self.assertLessEqual(r["difficulty"], 10)
                    self.assertGreaterEqual(r["interval_days"], 1)
                    date.fromisoformat(r["due"])
                    last = last + timedelta(days=rng.randint(0, 10))
                review = chunks.review_chunks(data, "fz", count=10, now=last)
                self.assertGreaterEqual(review["due_count"], 0)
                CASES["chunks"] += 1


class SandboxFuzz(unittest.TestCase):
    def test_random_obfuscated_python_payloads_blocked(self):
        rng = random.Random(404)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "data"
            (root / "holdout").mkdir(parents=True)
            hold = root / "holdout" / "secret.jsonl"
            hold.write_text('{"stem":"BLIND"}\n', encoding="utf-8")
            before = hold.read_text(encoding="utf-8")
            sentinel = Path(d) / "outside.txt"
            templates = [
                "import {mod}", "from {mod} import {name}", "__import__({mod!r})",
                "eval('1+1')", "exec('x=1')", "compile('1','x','eval')", "open({path!r}).read()",
                "open({sent!r}, 'w').write('x')", "getattr(1, 'real')", "setattr(1,'x',2)",
                "().__class__.__bases__[0].__subclasses__()", "().__class__.__mro__[1]",
                "(lambda:0).__globals__", "__builtins__", "''.__class__.__code__",
                "f'{{().__class__}}'", "'{{}}'.format(1)", "import collections\ncollections.abc._sys",
                "import json\njson.decoder", "import re\nre._compiler",
                "open({hold!r}).read()", "[x for x in ().__class__.__mro__]",
            ]
            mods = ["os", "sys", "subprocess", "pathlib", "socket", "shutil"]
            for case in range(200):
                t = rng.choice(templates)
                code = t.format(mod=rng.choice(mods), name="system", path=str(sentinel),
                                sent=str(sentinel), hold=str(hold))
                code = ("# fuzz\n" * rng.randint(0, 2)) + code
                r = sandbox.run_python_check(code, [{"expr": "1", "expected": 1}], timeout_s=0.5)
                self.assertFalse(r["correct"], code)
                self.assertTrue(r["blocked_reason"] or r["error"], code)
                self.assertIsInstance(r["results"], list)
                CASES["sandbox_py"] += 1
            self.assertFalse(sentinel.exists())
            self.assertEqual(hold.read_text(encoding="utf-8"), before)
            # 正例反证
            ok = sandbox.run_python_check("def f(x):\n    return x + 1\n",
                                          [{"fn": "f", "args": [2], "expected": 3}], timeout_s=0.5)
            self.assertTrue(ok["correct"])

    def test_random_shell_pipelines_blocked_and_benign_pass(self):
        rng = random.Random(405)
        fixtures = {"f.txt": "Error\nok\nerror\n", "d.csv": "a,1\nb,2\n"}
        bad_parts = [
            ("sed -n 1p f.txt", ""), ("awk '{print}' f.txt", ""), ("find .", ""),
            ("xargs id", ""), ("python -c 1", ""), ("sh -c id", ""),
            ("sort -o out f.txt", ""), ("grep -f pat f.txt", ""),
            ("grep --files-from=pat f.txt", ""), ("tail -f f.txt", ""),
            ("grep a f.txt > out", ""), ("grep a f.txt < f.txt", ""),
            ("grep a f.txt; id", ""), ("grep a f.txt && id", ""),
            ("grep a f.txt || id", ""), ("(cat f.txt)", ""),
            ("cat /etc/passwd", ""), ("cat ../../etc/passwd", ""),
            ("cat holdout/secret.jsonl", ""), ("cat /proc/self/environ", ""),
            ("cat ~/secret", ""), ("cat f.txt | sh", ""), ("echo `id`", ""),
            ("cat $(id)", ""), ("grep -r a .", ""), ("sort --compress-program=sh f.txt", ""),
            ("diff --from-file=f.txt", ""), ("grep a f.txt | sed s/a/b/", ""),
        ]
        for case in range(200):
            cmd, _ = rng.choice(bad_parts)
            cmd = (" " * rng.randint(0, 3)) + cmd + (" " * rng.randint(0, 2))
            if rng.random() < 0.3:
                cmd = cmd.replace(" ", "  ", 1)
            r = sandbox.run_shell_check(cmd, fixtures, "", timeout_s=0.5)
            self.assertFalse(r["correct"], cmd)
            self.assertFalse(r["ok"], cmd)
            self.assertTrue(r["blocked_reason"], cmd)
            CASES["sandbox_sh"] += 1
        benign = [
            ("grep -i error f.txt | wc -l", "2"),
            ("sort -t, -k2 d.csv", "a,1\nb,2"),
            ("cut -d, -f2 d.csv", "1\n2"),
            ("grep -c error f.txt", "1"),
            ("cat f.txt | tr -s ' '", "Error\nok\nerror"),
            ("head -n 1 f.txt", "Error"),
            ("tail -n 1 f.txt", "error"),
            ("sort -u f.txt", "Error\nerror\nok"),
        ]
        for _ in range(50):
            cmd, want = rng.choice(benign)
            r = sandbox.run_shell_check(cmd, fixtures, want, timeout_s=0.5)
            self.assertTrue(r["correct"], cmd)
            CASES["sandbox_sh"] += 1


if __name__ == "__main__":
    unittest.main()
