"""Stage 7 门禁：万级冷热双路径压测。

离线构造 10,000 条多科作答、2,000 道题、500 张语块卡、300 条含冲突/降级来源记录，
测量五个热路径的 Warm / Cold / Cold+Delta P95：
- Warm: P95 < 50ms
- Cold/Cold+Delta: 清空全部内存缓存、基于磁盘增量索引，追加 100 条后首次查询 P95 < 100ms
零新增第三方依赖。
"""
import json
import math
import os
import random
import shutil
import statistics
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import learnforge.store as st  # noqa: E402
from learnforge import chunks, cli, diagnostics, web  # noqa: E402
from learnforge.index_store import IndexStore, clear_cache as clear_index_cache  # noqa: E402
from learnforge.store import Data  # noqa: E402

PACKS = ["os", "db", "cn", "co", "compiler", "ds", "linux", "dip", "german"]
N_ATTEMPTS = 10000
N_QUESTIONS = 2000
N_CHUNKS = 500
N_EXPERIENCES = 300


def _write_jsonl(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def build_fixture(root: Path) -> dict:
    (root / "packs").mkdir(parents=True, exist_ok=True)
    (root / "bank").mkdir(exist_ok=True)
    (root / "ledger").mkdir(exist_ok=True)
    (root / "holdout").mkdir(exist_ok=True)
    (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
    cli.install_packs(root, PACKS)
    data = Data(root)
    rng = random.Random(7)
    concepts = {p: [c["id"] for c in data.concept_map(p)][:5] for p in PACKS}

    qids = {p: [] for p in PACKS}
    qidx = 1
    per = N_QUESTIONS // len(PACKS)
    for pi, p in enumerate(PACKS):
        rows = []
        for i in range(per + (1 if pi < N_QUESTIONS - per * len(PACKS) else 0)):
            qid = f"{p}-perf-{qidx:05d}"
            qidx += 1
            rows.append({
                "id": qid, "pack": p, "concept": [concepts[p][i % len(concepts[p])]],
                "type": "choice", "score": 2, "stem": f"{p} 性能题 {i}: 请选择正确项。",
                "options": {"A": "甲", "B": "乙", "C": "丙"}, "answer": "A",
                "difficulty": {"est": rng.choice([0.2, 0.5, 0.8])}, "source": "gen"})
            qids[p].append(qid)
        _write_jsonl(root / "bank" / f"{p}.perf.jsonl", rows)
    assert qidx - 1 == N_QUESTIONS

    base = datetime(2026, 9, 1, 9, 0, 0)
    skills = [f"sk-{i}" for i in range(12)]
    attempts = []
    for i in range(N_ATTEMPTS):
        p = PACKS[i % len(PACKS)]
        attempts.append({
            "t": (base + timedelta(days=(i * 47) % 75, minutes=i % 600)).isoformat(),
            "q": qids[p][i % len(qids[p])], "score": rng.choice([0.0, 0.5, 1.0]),
            "seconds": rng.randint(8, 90), "hints_used": 0,
            "confidence": rng.choice([0.4, 0.7, 0.9]), "skill_id": skills[i % len(skills)]})
    _write_jsonl(root / "ledger" / "attempts.jsonl", attempts)

    errors = []
    for i in range(200):
        p = PACKS[i % len(PACKS)]
        errors.append({
            "t": (base + timedelta(days=i % 70)).isoformat(),
            "q": qids[p][i % len(qids[p])], "concept": [concepts[p][i % len(concepts[p])]],
            "cause": ["concept", "confusion", "procedure", "reading", "calc", "time", "format"][i % 7],
            "event": "open"})
    _write_jsonl(root / "ledger" / "errors.jsonl", errors)

    cards = []
    for i in range(N_CHUNKS):
        cards.append({"id": f"perf-chunk-{i:04d}", "sentence": f"Satz {i}: Der Hund läuft schnell.",
                      "chunk": "Der Hund", "lang": "de", "article": "der", "plural": "die Hunde",
                      "case_hint": "Nominativ", "concepts": ["german.article"]})
    _write_jsonl(root / "packs" / "german" / "chunks.jsonl", cards)

    exps = []
    for i in range(N_EXPERIENCES):
        c = ["german.case", "german.article", "german.verb"][i % 3]
        if i % 10 == 0:
            source_type, url = "official", f"https://udemy.com/course/p{i}"
        elif i % 7 == 0:
            source_type, url = "search_summary", f"https://search.example/q{i}"
        else:
            source_type, url = "official", f"https://example.org/page{i // 3}?utm_source=x{i % 3}"
        exps.append({"id": f"perf-exp-{i:04d}", "kind": "method", "title": f"性能经验 {i}",
                     "summary": f"知识点 {c} 的方法总结 {i}", "source": "perf",
                     "evidence_level": "high", "applicability": "通用", "concepts": [c],
                     "media_type": "text", "stage": "distilled", "source_type": source_type,
                     "raw_url": url, "verified_original": False, "verbatim_quote": "",
                     "retrieved_at": "",
                     "applicability_conditions": [f"前提 {i}"] if i % 2 else [],
                     "counter_evidence": [f"反例 {i}"] if i % 3 == 0 else []})
    _write_jsonl(root / "packs" / "german" / "experiences.jsonl", exps)

    holds = []
    for i in range(80):
        p = PACKS[i % len(PACKS)]
        holds.append({"t": (base + timedelta(days=i % 30)).isoformat(),
                      "q": qids[p][i % len(qids[p])],
                      "score": rng.choice([0.0, 0.5, 1.0]), "run": "perf"})
    _write_jsonl(root / "ledger" / "holdout.jsonl", holds)

    skdir = root / "packs" / "german" / "skills"
    skdir.mkdir(exist_ok=True)
    for i, sid in enumerate(skills):
        (skdir / f"{sid}.json").write_text(json.dumps({
            "id": sid, "title": f"技能 {i}", "status": "active", "current_version": 1,
            "versions": [{"version": 1, "title": f"技能 {i}", "steps": ["a"]}],
            "outcomes": []}, ensure_ascii=False), encoding="utf-8")

    IndexStore(root).sync()
    return {"root": root, "qids": qids, "skills": skills}


def clear_memory() -> None:
    clear_index_cache()
    chunks.clear_cache()
    diagnostics.clear_cache()
    web.clear_result_cache()
    st._BANK_CACHE.clear()
    st._MAP_CACHE.clear()
    st._PACK_CACHE.clear()
    st._META_CACHE.clear()
    st._BANK_DISK_CACHE.clear()


def p95(values: list[float]) -> float:
    s = sorted(values)
    idx = max(0, min(len(s) - 1, int(math.ceil(len(s) * 0.95)) - 1))
    return s[idx]


class PerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.fixture = build_fixture(Path(cls._tmp.name) / "data")
        cls.root = cls.fixture["root"]
        cls.old_env = {k: os.environ.get(k) for k in ("LF_DATA", "HOME")}
        os.environ["LF_DATA"] = str(cls.root)
        os.environ["HOME"] = str(Path(cls._tmp.name) / "home")
        Path(os.environ["HOME"]).mkdir(exist_ok=True)
        cls.data = Data(cls.root)
        cls.srv = web.make_server(0)
        cls.port = cls.srv.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        for k, v in cls.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls._tmp.cleanup()

    def _http(self, path):
        with urllib.request.urlopen(self.base + path, timeout=30) as r:
            r.read()

    def _ops(self):
        return {
            "api_overview": lambda: self._http("/api/overview"),
            "api_diagnostics": lambda: self._http("/api/packs/german/diagnostics"),
            "api_questions": lambda: self._http("/api/packs/german/questions?page=1&page_size=20"),
            "compute_trajectory": lambda: diagnostics.compute_trajectory(self.data, "german"),
            "evaluate_skills": lambda: diagnostics.evaluate_skills_from_ledger(self.data, "german"),
        }

    def _timed(self, fn) -> float:
        t = time.perf_counter()
        fn()
        return (time.perf_counter() - t) * 1000

    def test_00_fixture_scale(self):
        counts = IndexStore(self.root).line_counts()
        self.assertEqual(counts["ledger/attempts.jsonl"], N_ATTEMPTS)
        self.assertEqual(sum(v for k, v in counts.items()
                             if k.startswith("bank/") and ".perf." in k), N_QUESTIONS)
        self.assertEqual(counts["packs/german/chunks.jsonl"], N_CHUNKS)
        self.assertEqual(counts["packs/german/experiences.jsonl"], N_EXPERIENCES)
        self.assertEqual(len(self.data.packs()), 9)

    def test_01_warm_p95_under_50ms(self):
        for name, fn in self._ops().items():
            fn()
            vals = [self._timed(fn) for _ in range(30)]
            self.assertLess(p95(vals), 50.0, f"{name} warm P95={p95(vals):.1f}ms")

    def test_02_cold_p95_under_100ms(self):
        for name, fn in self._ops().items():
            vals = []
            for _ in range(15):
                clear_memory()
                vals.append(self._timed(fn))
            self.assertLess(p95(vals), 100.0, f"{name} cold P95={p95(vals):.1f}ms")

    def test_03_cold_delta_p95_under_100ms(self):
        attempt_path = self.root / "ledger" / "attempts.jsonl"
        qids = self.fixture["qids"]
        rng = random.Random(99)
        base = datetime(2026, 12, 1, 9, 0, 0)
        for name, fn in self._ops().items():
            vals = []
            for cycle in range(10):
                rows = []
                for j in range(100):
                    p = PACKS[j % len(PACKS)]
                    rows.append({"t": (base + timedelta(days=cycle, minutes=j)).isoformat(),
                                 "q": qids[p][j % len(qids[p])], "score": rng.choice([0, 0.5, 1]),
                                 "seconds": 20, "skill_id": "sk-0"})
                with attempt_path.open("a", encoding="utf-8") as f:
                    for r in rows:
                        f.write(json.dumps(r) + "\n")
                clear_memory()
                vals.append(self._timed(fn))
            self.assertLess(p95(vals), 100.0, f"{name} cold+delta P95={p95(vals):.1f}ms")


if __name__ == "__main__":
    unittest.main()