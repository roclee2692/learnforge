"""Stage 0 门禁：事务存储、幂等落账、ETag、损坏修复、增量索引、无损迁移。

覆盖：6 子进程 + 16 线程并发写；跨进程同 Idempotency-Key 竞态；ETag 冲突；
BOM/NUL/截断 UTF-8/尾部半行/非法 JSON/非字典行修复与 dry-run 只读；
冷启动/追加/截断/重写/索引损坏与全量解析 100% 等价；lf migrate 幂等与零 holdout 读取审计。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from learnforge import migrate as migration  # noqa: E402
from learnforge.index_store import IndexStore  # noqa: E402
from learnforge.store import (  # noqa: E402
    Data, ETagConflict, LFError, append_jsonl, atomic_write_bytes, compute_etag,
    load_yaml, read_jsonl, repair_jsonl, write_with_etag,
)

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"


def make_repo(tmp, *, with_experiences=True, with_holdout=True):
    root = Path(tmp) / "data"
    for d in ("packs", "bank", "ledger", "ledger/quarantine", "holdout"):
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / "learnforge.yaml").write_text("# 测试仓库\nreview_every_days: 7\n", encoding="utf-8")
    if with_experiences:
        pd = root / "packs" / "german"
        pd.mkdir(parents=True)
        (pd / "pack.yaml").write_text("name: German\n", encoding="utf-8")
        old = {"id": "exp-0001", "title": "旧条目", "summary": "保留旧键", "source": "旧来源",
               "evidence_level": "medium", "applicability": "A1", "kind": "method",
               "media_type": "text", "stage": "raw", "concepts": [], "tags": ["legacy"],
               "custom_key": {"keep": True}}
        (pd / "experiences.jsonl").write_text(json.dumps(old, ensure_ascii=False) + "\n", encoding="utf-8")
    if with_holdout:
        (root / "holdout" / "german-secret.jsonl").write_text(
            json.dumps({"id": "secret-0001", "stem": "盲测题干不可见", "answer": "secret"}) + "\n",
            encoding="utf-8")
    return root


def run_py(code, args, *, env_extra=None, timeout=60):
    env = {**os.environ, "PYTHONPATH": str(SRC), "HOME": os.environ.get("HOME", "/tmp")}
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, "-B", "-c", code, *map(str, args)],
                          capture_output=True, text=True, timeout=timeout, env=env)


APPEND_WORKER = r'''
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from learnforge.store import append_jsonl
path, who, n = Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
for i in range(n):
    append_jsonl(path, {"who": who, "i": i})
'''

IDEM_WORKER = r'''
import sys, json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from learnforge.store import append_jsonl
rec = append_jsonl(Path(sys.argv[2]), {"kind": "attempt", "q": "os-seed-0001", "score": 1.0},
                   idempotency_key=sys.argv[3])
print(json.dumps(rec, ensure_ascii=False, sort_keys=True))
'''


class ConcurrentStorageTests(unittest.TestCase):
    def test_six_processes_plus_sixteen_threads_no_torn_lines(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=False)
            target = root / "ledger" / "attempts.jsonl"
            procs = [subprocess.Popen(
                [sys.executable, "-B", "-c", APPEND_WORKER, str(SRC), str(target), f"p{i}", "80"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env={**os.environ, "PYTHONPATH": str(SRC)})
                for i in range(6)]

            errors = []

            def worker(i):
                try:
                    for k in range(80):
                        append_jsonl(target, {"who": f"t{i}", "i": k})
                except Exception as e:  # pragma: no cover
                    errors.append(e)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            for p in procs:
                out, err = p.communicate(timeout=120)
                self.assertEqual(p.returncode, 0, err)
            self.assertEqual(errors, [])
            lines = target.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 6 * 80 + 16 * 80)
            recs = [json.loads(x) for x in lines]
            self.assertEqual(len(recs), len(lines))
            self.assertEqual(sum(1 for r in recs if str(r["who"]).startswith("p")), 480)
            self.assertEqual(sum(1 for r in recs if str(r["who"]).startswith("t")), 1280)

    def test_cross_process_idempotency_same_key_single_record(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=False)
            target = root / "ledger" / "attempts.jsonl"
            procs = [subprocess.Popen(
                [sys.executable, "-B", "-c", IDEM_WORKER, str(SRC), str(target), "one-key"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env={**os.environ, "PYTHONPATH": str(SRC)})
                for _ in range(6)]
            outputs = []
            for p in procs:
                out, err = p.communicate(timeout=60)
                self.assertEqual(p.returncode, 0, err)
                outputs.append(json.loads(out.strip()))
            recs = read_jsonl(target)
            self.assertEqual(len(recs), 1)
            self.assertEqual({o["_idempotency_key"] for o in outputs}, {"one-key"})
            self.assertEqual(len({json.dumps(o, sort_keys=True) for o in outputs}), 1)

    def test_thread_idempotency_race(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=False)
            target = root / "ledger" / "errors.jsonl"
            got, barrier = [], threading.Barrier(16)

            def worker():
                barrier.wait()
                got.append(append_jsonl(target, {"q": "os-seed-0001", "cause": "concept"},
                                        idempotency_key="thread-key"))

            ts = [threading.Thread(target=worker) for _ in range(16)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            self.assertEqual(len(read_jsonl(target)), 1)
            self.assertEqual(len({json.dumps(g, sort_keys=True) for g in got}), 1)


class StoreBoundaryTests(unittest.TestCase):
    def test_load_yaml_missing_default_and_missing_pack_raises(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=False)
            self.assertEqual(load_yaml(root / "packs" / "nope.yaml", default={"x": 1}), {"x": 1})
            with self.assertRaises(LFError):
                Data(root).pack("nope")


class ETagTests(unittest.TestCase):
    def test_write_with_etag_and_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "map.yaml"
            e1 = write_with_etag(p, "a: 1\n", None)
            self.assertEqual(e1, compute_etag(p))
            self.assertEqual(p.read_text(encoding="utf-8"), "a: 1\n")
            e2 = write_with_etag(p, "a: 2\n", e1)
            self.assertNotEqual(e1, e2)
            with self.assertRaises(ETagConflict) as cm:
                write_with_etag(p, "a: 3\n", e1)
            self.assertEqual(cm.exception.current, e2)
            self.assertEqual(p.read_text(encoding="utf-8"), "a: 2\n")

    def test_concurrent_writers_one_wins(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            base = write_with_etag(p, '{"n": 0}', None)
            results, barrier = [], threading.Barrier(12)

            def worker(i):
                barrier.wait()
                try:
                    et = write_with_etag(p, json.dumps({"n": i, "tag": "unique"}), base)
                    results.append(("ok", i, et))
                except ETagConflict as e:
                    results.append(("conflict", i, e.current))

            ts = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            self.assertEqual(sum(1 for r in results if r[0] == "ok"), 1)
            self.assertEqual(sum(1 for r in results if r[0] == "conflict"), 11)
            self.assertEqual(compute_etag(p), next(r[2] for r in results if r[0] == "ok"))


class RepairJsonlTests(unittest.TestCase):
    def _broken_file(self, root):
        p = root / "ledger" / "attempts.jsonl"
        good1 = b'{"id":"a","score":1}\n'
        good2 = b'{"id":"b","score":0.5}\n'
        good3 = b'{"id":"c"}\n'
        raw = (b"\xef\xbb\xbf" + good1 +
               b'{"id":"nul"}\x00\n' +
               b'{"id":"bad_utf8","x":"\xe4\xb8"}\n' +
               b'{"id":"bad_json",\n' +
               b'["not","dict"]\n' +
               good2 +
               good3 +
               b'{"id":"tail_half"')
        p.write_bytes(raw)
        return p

    def test_dry_run_is_strictly_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=True)
            p = self._broken_file(root)
            before = p.read_bytes()
            qdir = root / "ledger" / "quarantine"
            before_q = list(qdir.iterdir())
            r = repair_jsonl(p, dry_run=True)
            self.assertTrue(r["dry_run"])
            self.assertEqual(p.read_bytes(), before)
            self.assertEqual(list(qdir.iterdir()), before_q)
            self.assertFalse((root / "ledger" / ".attempts.jsonl.lock").exists())
            self.assertEqual(r["issues"]["bom"], 1)
            self.assertEqual(r["issues"]["nul_byte"], 1)
            self.assertGreaterEqual(r["issues"]["invalid_utf8"] + r["issues"]["tail_truncated"], 1)
            self.assertEqual(r["issues"]["non_dict"], 1)
            self.assertGreaterEqual(r["issues"]["invalid_json"] + r["issues"]["tail_truncated"], 1)

    def test_repair_keeps_all_valid_records_and_quarantines_bad(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=True)
            p = self._broken_file(root)
            r = repair_jsonl(p, dry_run=False)
            self.assertTrue(r["written"])
            recs = read_jsonl(p)
            self.assertEqual([x["id"] for x in recs], ["a", "b", "c"])
            self.assertEqual(r["valid_lines"], 3)
            self.assertEqual(r["quarantine_count"], 5)
            qp = Path(r["quarantine_path"])
            self.assertTrue(qp.exists())
            self.assertEqual(qp.parent.resolve(), (root / "ledger" / "quarantine").resolve())
            qrows = read_jsonl(qp)
            self.assertEqual(len(qrows), 5)
            self.assertTrue(all("reason" in x and "line" in x for x in qrows))

    def test_holdout_path_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=True)
            with self.assertRaises(LFError):
                repair_jsonl(root / "holdout" / "german-secret.jsonl", dry_run=True)
            with self.assertRaises(LFError):
                repair_jsonl(root / "packs" / ".." / "holdout" / "german-secret.jsonl", dry_run=True)


class IncrementalIndexTests(unittest.TestCase):
    def _seed(self, root):
        bank = root / "bank" / "os.gen.jsonl"
        att = root / "ledger" / "attempts.jsonl"
        bank.write_text("".join(json.dumps({"id": f"os-gen-{i:04d}", "n": i}) + "\n" for i in range(50)),
                        encoding="utf-8")
        att.write_text("".join(json.dumps({"q": f"os-gen-{i:04d}", "score": i % 2}) + "\n" for i in range(30)),
                       encoding="utf-8")
        return bank, att

    def test_cold_append_truncate_rewrite_equivalence(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=True)
            bank, att = self._seed(root)
            idx = IndexStore(root)
            s1 = idx.sync()
            self.assertGreaterEqual(s1["files"], 2)
            self.assertEqual(idx.records("bank/os.gen.jsonl"), read_jsonl(bank))
            self.assertEqual(idx.records("ledger/attempts.jsonl"), read_jsonl(att))

            # 追加 → O(Δ)
            with att.open("a", encoding="utf-8") as f:
                for i in range(30, 80):
                    f.write(json.dumps({"q": f"os-gen-{i:04d}", "score": 1}) + "\n")
            s2 = idx.sync()
            self.assertGreaterEqual(s2["appended_lines"], 50)
            self.assertEqual(idx.records("ledger/attempts.jsonl"), read_jsonl(att))

            # 截断 → 全量重建
            lines = att.read_text(encoding="utf-8").splitlines()[:10]
            att.write_text("\n".join(lines) + "\n", encoding="utf-8")
            s3 = idx.sync()
            self.assertGreaterEqual(s3["rebuilt_files"], 1)
            self.assertEqual(idx.records("ledger/attempts.jsonl"), read_jsonl(att))

            # 等长重写 → 指纹识别并重建
            old = bank.read_text(encoding="utf-8")
            new = old.replace('"n": 0', '"n": 9')
            self.assertEqual(len(old.encode()), len(new.encode()))
            bank.write_text(new, encoding="utf-8")
            idx.sync()
            self.assertEqual(idx.records("bank/os.gen.jsonl"), read_jsonl(bank))

    def test_index_corruption_auto_rebuild(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=True)
            bank, _ = self._seed(root)
            idx = IndexStore(root)
            idx.sync()
            idx.db_path.write_bytes(b"this is not a sqlite database\x00\x01")
            recs = idx.records("bank/os.gen.jsonl")
            self.assertEqual(recs, read_jsonl(bank))

    def test_holdout_raw_never_indexed(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, with_experiences=False, with_holdout=True)
            (root / "ledger" / "holdout.jsonl").write_text(
                json.dumps({"run": "r1", "q": "secret-0001", "score": 0.5}) + "\n", encoding="utf-8")
            idx = IndexStore(root)
            idx.sync()
            rels = set(idx.stats())
            self.assertIn("ledger/holdout.jsonl", rels)
            self.assertNotIn("holdout/german-secret.jsonl", rels)
            with self.assertRaises(LFError):
                idx.records("holdout/german-secret.jsonl")


class MigrateTests(unittest.TestCase):
    def test_dry_run_then_idempotent_migration(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            exp = root / "packs" / "german" / "experiences.jsonl"
            before = exp.read_bytes()
            dry = migration.migrate(root, dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["experiences_updated"], 1)
            self.assertEqual(exp.read_bytes(), before)
            self.assertFalse((root / "ledger" / ".schema.json").exists())

            r1 = migration.migrate(root, dry_run=False, backup=True)
            self.assertFalse(r1["already_current"])
            self.assertEqual(r1["to_version"], 2)
            self.assertTrue(r1["backup_dir"] and Path(r1["backup_dir"]).exists())
            rec = read_jsonl(exp)[0]
            self.assertEqual(rec["custom_key"], {"keep": True})
            self.assertEqual(rec["tags"], ["legacy"])
            for k in migration.DEFAULT_AUDIT:
                self.assertIn(k, rec)
            self.assertEqual(migration.current_version(root), 2)
            idx1 = (root / "ledger" / ".v2_index.sqlite3").stat().st_mtime_ns

            r2 = migration.migrate(root, dry_run=False)
            self.assertTrue(r2["already_current"])
            self.assertEqual(r2["experiences_updated"], 0)
            self.assertEqual(read_jsonl(exp), [rec])
            self.assertGreaterEqual((root / "ledger" / ".v2_index.sqlite3").stat().st_mtime_ns, idx1)

    def test_migrate_never_opens_holdout_and_cli_works(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d)
            script = r'''
import sys, json
sys.path.insert(0, sys.argv[1])
violations = []
def hook(event, args):
    if event == "open":
        try:
            p = args[0]
        except Exception:
            return
        if isinstance(p, str) and "holdout" in p.replace("\\", "/").split("/"):
            violations.append(p)
sys.addaudithook(hook)
from learnforge import migrate
from learnforge.index_store import IndexStore
r = migrate.migrate(sys.argv[2], dry_run=False)
IndexStore(sys.argv[2]).sync()
print(json.dumps({"violations": violations, "version": r["to_version"]}))
'''
            out = run_py(script, [SRC, root])
            self.assertEqual(out.returncode, 0, out.stderr)
            data = json.loads(out.stdout.strip())
            self.assertEqual(data["violations"], [])
            self.assertEqual(data["version"], 2)

            env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root), "HOME": d}
            cli = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", "migrate", "--dry-run", "--json"],
                                 capture_output=True, text=True, env=env)
            self.assertEqual(cli.returncode, 0, cli.stderr)
            payload = json.loads(cli.stdout)
            self.assertTrue(payload["dry_run"])


if __name__ == "__main__":
    unittest.main()