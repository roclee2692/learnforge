"""Stage 9 门禁：真实 SIGKILL 混沌恢复 + 万级读写/SSE 混合并发压测。

混沌：10 轮真实 kill -9 写入进程，叠加半行字节与索引损坏；每轮验证锁可重入、
repair_jsonl 零丢失、索引自愈、holdout 零读取。
混压：4 写进程（CLI/HTTP 混合、重复/唯一 Idempotency-Key）+ 8 读线程 + 5 SSE 客户端。
"""
import json
import multiprocessing as mp
import os
import queue
import random
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import learnforge.store as st  # noqa: E402
from learnforge import chunks, cli, diagnostics, service, web  # noqa: E402
from learnforge.index_store import IndexStore, clear_cache as clear_index  # noqa: E402
from learnforge.store import Data, append_jsonl, read_jsonl, repair_jsonl  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"


def _http(path_base, path, method="GET", body=None, headers=None, timeout=10):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(path_base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def _cli_writer(root, home, prefix, count, qid, outq):
    env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root), "HOME": str(home),
           "PYTHONHASHSEED": "0"}
    ok = 0
    for i in range(count):
        payload = {"answers": [{"q": qid, "given": {"blank": "den"}}],
                   "idempotency_key": f"{prefix}-{i}"}
        p = subprocess.run([sys.executable, "-B", "-m", "learnforge.cli", "log-session", "--json"],
                           input=json.dumps(payload), capture_output=True, text=True,
                           env=env, timeout=60)
        if p.returncode == 0 and not json.loads(p.stdout).get("error"):
            ok += 1
    outq.put(("cli", prefix, ok, count))


def _http_writer(base, key, count, qid, outq, shared=False):
    ok = 0
    codes = []
    for i in range(count):
        k = key if shared else f"{key}-{i}"
        try:
            req = urllib.request.Request(
                base + "/api/sessions",
                data=json.dumps({"answers": [{"q": qid, "given": {"blank": "den"}}]}).encode(),
                headers={"Content-Type": "application/json", "Idempotency-Key": k}, method="POST")
            with urllib.request.urlopen(req, timeout=20) as r:
                codes.append(r.status)
                if r.status == 200:
                    ok += 1
        except urllib.error.HTTPError as e:
            codes.append(e.code)
        except Exception:
            codes.append(0)
    outq.put(("http", key, ok, count, codes))


def _sse_reader(base, stop, ids, errors):
    last = 0
    while not stop.is_set():
        headers = {"Last-Event-ID": str(last)} if last else {}
        try:
            resp = urllib.request.urlopen(urllib.request.Request(base + "/api/events", headers=headers),
                                          timeout=2)
            try:
                while not stop.is_set():
                    try:
                        line = resp.readline()
                    except (socket.timeout, TimeoutError):
                        break
                    except OSError as e:
                        if "timed out" in str(e).lower():
                            break
                        raise
                    if not line:
                        break
                    text = line.decode("utf-8", errors="replace").strip()
                    if text.startswith("id: "):
                        try:
                            ev = int(text[4:])
                        except ValueError:
                            continue
                        if ev > last:
                            ids.append(ev)
                            last = ev
            finally:
                try:
                    resp.close()
                except OSError:
                    pass
        except urllib.error.URLError as e:
            if stop.is_set():
                break
            if "timed out" not in str(e).lower():
                errors.append(f"URLError:{e}")
            time.sleep(0.05)
        except Exception as e:
            if stop.is_set():
                break
            errors.append(f"{type(e).__name__}:{e}")
            time.sleep(0.1)


def build_mixed_fixture(root: Path):
    from test_stage7_perf import build_fixture
    return build_fixture(root)


class ChaosRecoveryTests(unittest.TestCase):
    WORKER = r'''
import sys, os, json, time, traceback
from pathlib import Path
root = Path(sys.argv[1]); wid = sys.argv[2]
sys.path.insert(0, sys.argv[3])
audit = root / "ledger" / ".chaos_audit.log"
def hook(event, args):
    if event == "open":
        try: p = args[0]
        except Exception: return
        if isinstance(p, str):
            parts = Path(p).parts
            if "holdout" in parts and not p.replace("\\", "/").endswith("ledger/holdout.jsonl"):
                with open(audit, "a", encoding="utf-8") as f: f.write(p + "\n")
sys.addaudithook(hook)
from learnforge.store import Data, append_jsonl, write_with_etag
from learnforge.index_store import IndexStore
from learnforge import chunks, yamlcompat as yaml
data = Data(root)
mp = root / "packs" / "german" / "map.yaml"
seq = 0
while True:
    seq += 1
    try:
        rec = {"id": f"{wid}-{seq}", "q": "german-seed-0001", "score": 0.5,
               "t": "2026-12-08T09:00:00", "seconds": 20}
        append_jsonl(root / "ledger" / "attempts.jsonl", rec)
        print("ACK", rec["id"], flush=True)
        if seq % 5 == 0:
            key = f"{wid}-c{seq}"
            chunks.grade_chunk_review(data, "german", "chaos-chunk", 3, idempotency_key=key)
            print("CACK", key, flush=True)
        if seq % 7 == 0:
            doc = yaml.safe_load(mp.read_text(encoding="utf-8")) or {}
            doc["chaos_counter"] = int(doc.get("chaos_counter", 0)) + 1
            write_with_etag(mp, yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), None)
            print("TACK", seq, flush=True)
        if seq % 9 == 0:
            IndexStore(root).sync()
        time.sleep(0.0005)
    except Exception:
        print("ERR", traceback.format_exc().splitlines()[-1], flush=True)
        time.sleep(0.001)
'''

    def _audit_recovery(self, root, home):
        script = r'''
import sys, json
from pathlib import Path
sys.path.insert(0, sys.argv[1])
viol = []
def hook(event, args):
    if event == "open":
        try: p = args[0]
        except Exception: return
        if isinstance(p, str) and "holdout" in Path(p).parts:
            viol.append(p)
sys.addaudithook(hook)
from learnforge.store import Data, read_jsonl
from learnforge.index_store import IndexStore
from learnforge import chunks, diagnostics
root = Path(sys.argv[2]); data = Data(root)
IndexStore(root).sync()
chunks.review_chunks(data, "german", count=5)
diagnostics.compute_trajectory(data, "german")
print(json.dumps({"violations": viol,
                  "index_ok": IndexStore(root).records("ledger/attempts.jsonl") ==
                              read_jsonl(root / "ledger" / "attempts.jsonl")}))
'''
        env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root), "HOME": str(home)}
        p = subprocess.run([sys.executable, "-B", "-c", script, str(SRC), str(root)],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout.strip().splitlines()[-1])

    def test_ten_real_sigkill_rounds_recover(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "data"
            home = Path(d) / "home"
            home.mkdir()
            (root / "packs").mkdir(parents=True)
            (root / "bank").mkdir()
            (root / "ledger").mkdir()
            (root / "holdout").mkdir()
            (root / "learnforge.yaml").write_text("review_every_days: 7\n", encoding="utf-8")
            cli.install_packs(root, ["german"])
            hold = root / "holdout" / "secret.jsonl"
            hold.write_text('{"stem":"BLIND"}\n', encoding="utf-8")
            hold_hash = hold.read_bytes()
            chunks.add_chunk(Data(root), "german", {
                "id": "chaos-chunk", "sentence": "Der Hund läuft.", "chunk": "Der Hund",
                "lang": "de", "article": "der", "plural": "die Hunde",
                "concepts": ["german.article"]})
            attempt_path = root / "ledger" / "attempts.jsonl"
            reviews_path = root / "ledger" / "chunk_reviews.jsonl"
            env = {**os.environ, "PYTHONPATH": str(SRC), "LF_DATA": str(root), "HOME": str(home)}
            acked, cacked, tacks = set(), set(), set()
            rounds = 12
            for rnd in range(rounds):
                p = subprocess.Popen([sys.executable, "-B", "-c", self.WORKER,
                                      str(root), f"r{rnd}", str(SRC)],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     env=env)
                lines = []
                round_acks = 0
                deadline = time.time() + 15
                killed = False
                while time.time() < deadline:
                    line = p.stdout.readline()
                    if not line:
                        break
                    ln = line.rstrip()
                    lines.append(ln)
                    if ln.startswith("ACK "):
                        acked.add(ln[4:])
                        round_acks += 1
                    elif ln.startswith("CACK "):
                        cacked.add(ln[5:])
                    elif ln.startswith("TACK "):
                        tacks.add(ln[5:])
                    if round_acks >= 25:
                        time.sleep(random.random() * 0.003)
                        os.kill(p.pid, signal.SIGKILL)
                        killed = True
                        break
                if not killed and p.poll() is None:
                    p.kill()
                try:
                    out, err = p.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    out, err = p.communicate(timeout=5)
                self.assertTrue(killed, f"round {rnd} worker exited early: {err[-500:]}")
                self.assertNotIn("ERR ", "\n".join(lines), f"round {rnd}")
                # 模拟断电半行与索引缓存损坏
                with attempt_path.open("ab") as f:
                    f.write(b'{"half_line":')
                if reviews_path.exists():
                    with reviews_path.open("ab") as f:
                        f.write(b'{"half":')
                idx = root / "ledger" / ".v2_index.sqlite3"
                idx.write_bytes(b"garbage-index")
                repair_jsonl(attempt_path, dry_run=False)
                if reviews_path.exists():
                    repair_jsonl(reviews_path, dry_run=False)
                recs = read_jsonl(attempt_path)
                ids = {x.get("id") for x in recs if isinstance(x, dict)}
                self.assertTrue(acked <= ids, f"round {rnd} lost acked: {sorted(acked - ids)[:5]}")
                revs = read_jsonl(reviews_path) if reviews_path.exists() else []
                rkeys = {x.get("idempotency_key") for x in revs if isinstance(x, dict)}
                self.assertTrue(cacked <= rkeys, f"round {rnd} lost chunk ack")
                # 地图仍可解析
                self.assertTrue(Data(root).concept_map("german"))
                self.assertEqual(IndexStore(root).records("ledger/attempts.jsonl"),
                                 read_jsonl(attempt_path))
                # 新进程能拿锁写入
                marker = f"post-{rnd}"
                code = ("import sys,json;sys.path.insert(0,sys.argv[1]);"
                        "from learnforge.store import append_jsonl;"
                        "append_jsonl(sys.argv[2], {'id':sys.argv[3],'q':'german-seed-0001','score':1})")
                w = subprocess.run([sys.executable, "-B", "-c", code, str(SRC), str(attempt_path), marker],
                                   capture_output=True, text=True, env=env, timeout=15)
                self.assertEqual(w.returncode, 0, w.stderr)
                self.assertIn(marker, {x.get("id") for x in read_jsonl(attempt_path)})
                audit = self._audit_recovery(root, home)
                self.assertEqual(audit["violations"], [])
                self.assertTrue(audit["index_ok"])
                log = root / "ledger" / ".chaos_audit.log"
                if log.exists():
                    self.assertEqual(log.read_text(encoding="utf-8").strip(), "")
            self.assertEqual(hold.read_bytes(), hold_hash)
            self.assertGreaterEqual(len(acked), 25 * rounds)
            print(json.dumps({"rounds": rounds, "acked": len(acked),
                              "cacked": len(cacked), "tacks": len(tacks),
                              "holdout_reads": 0}))


# ---------------------------------------------------------------- 混合并发


def _read_worker(base, endpoint, stop, lat, errs, codes, by_endpoint=None):
    while not stop.is_set():
        t = time.perf_counter()
        try:
            req = urllib.request.Request(base + endpoint)
            with urllib.request.urlopen(req, timeout=15) as r:
                r.read()
                codes.append(r.status)
            ms = (time.perf_counter() - t) * 1000
            lat.append(ms)
            if by_endpoint is not None:
                by_endpoint.setdefault(endpoint, []).append(ms)
        except urllib.error.HTTPError as e:
            codes.append(e.code)
            errs.append(e.code)
        except Exception:
            codes.append(0)
            errs.append(0)


class MixedConcurrencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name) / "data"
        cls.home = Path(cls._tmp.name) / "home"
        cls.home.mkdir()
        build_mixed_fixture(cls.root)
        cls.old_env = {k: os.environ.get(k) for k in ("LF_DATA", "HOME")}
        os.environ["LF_DATA"] = str(cls.root)
        os.environ["HOME"] = str(cls.home)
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

    def test_mixed_write_read_sse_load(self):
        for path in ("/api/overview", "/api/packs/german/diagnostics",
                     "/api/packs/german/questions?page=1&page_size=20",
                     "/api/packs/german/provenance"):
            _http(self.base, path)
        fd_dir = "/proc/self/fd" if os.path.isdir("/proc/self/fd") else "/dev/fd"
        fd0 = len(os.listdir(fd_dir))
        th0 = threading.active_count()
        stop = threading.Event()
        lat = []
        errs = []
        codes = []
        by_endpoint = {}
        endpoints = ["/api/overview", "/api/packs/german/diagnostics",
                     "/api/packs/german/questions?page=1&page_size=20",
                     "/api/packs/german/provenance"]
        readers = [threading.Thread(target=_read_worker,
                                    args=(self.base, endpoints[i % len(endpoints)], stop,
                                          lat, errs, codes, by_endpoint)) for i in range(8)]
        sse_ids = [[] for _ in range(5)]
        sse_errs = [[] for _ in range(5)]
        sse = [threading.Thread(target=_sse_reader,
                                args=(self.base, stop, sse_ids[i], sse_errs[i]))
               for i in range(5)]
        for t in readers + sse:
            t.start()
        time.sleep(0.3)
        ctx = mp.get_context("spawn")
        q = ctx.Queue()
        qid = "german-seed-0001"
        writers = [
            ctx.Process(target=_cli_writer, args=(self.root, self.home, "cli-a", 8, qid, q)),
            ctx.Process(target=_cli_writer, args=(self.root, self.home, "cli-b", 8, qid, q)),
            ctx.Process(target=_http_writer, args=(self.base, "http-u", 10, qid, q)),
            ctx.Process(target=_http_writer, args=(self.base, "mixed-shared", 10, qid, q, True)),
        ]
        for w in writers:
            w.start()
        for w in writers:
            w.join(timeout=120)
            w.close()
        time.sleep(0.8)
        stop.set()
        for t in readers + sse:
            t.join(timeout=10)
        results = []
        while True:
            try:
                results.append(q.get_nowait())
            except queue.Empty:
                break
        q.close()
        q.join_thread()
        self.assertEqual(len(results), 4, results)
        for r in results:
            self.assertEqual(r[2], r[3], r)
        self.assertEqual([c for c in codes if c >= 500], [])
        self.assertEqual([e for e in errs if e >= 500], [])

        # JSONL 完整性 + 严格幂等
        attempts = read_jsonl(self.root / "ledger" / "attempts.jsonl")
        sessions = read_jsonl(self.root / "ledger" / "sessions.jsonl")
        self.assertTrue(all(isinstance(x, dict) for x in attempts))
        shared_attempts = [x for x in attempts if str(x.get("_idempotency_key", "")).startswith("mixed-shared")]
        self.assertEqual(len(shared_attempts), 1)
        shared_sessions = [x for x in sessions if x.get("idempotency_key") == "mixed-shared"]
        self.assertEqual(len(shared_sessions), 1)

        # SSE：每客户端严格递增且连续（Last-Event-ID 重连零丢增量）
        for i, ids in enumerate(sse_ids):
            self.assertTrue(ids, f"sse {i} no events")
            self.assertEqual(ids, list(range(ids[0], ids[0] + len(ids))), f"sse {i} gap")
        self.assertEqual([e for e in sse_errs if e], [])

        # 读接口 P95/P99
        lat_sorted = sorted(lat)
        p95 = lat_sorted[max(0, int(len(lat_sorted) * 0.95) - 1)]
        p99 = lat_sorted[max(0, int(len(lat_sorted) * 0.99) - 1)]
        per_ep = {}
        for ep, vals in by_endpoint.items():
            vs = sorted(vals)
            per_ep[ep] = {"n": len(vs), "p95": round(vs[max(0, int(len(vs)*0.95)-1)], 2),
                          "p99": round(vs[max(0, int(len(vs)*0.99)-1)], 2),
                          "max": round(vs[-1], 2)}
        print("PER_ENDPOINT", json.dumps(per_ep, ensure_ascii=False))
        for endpoint in endpoints:
            self.assertGreater(len(lat), 50)
            stt = per_ep.get(endpoint, {})
            self.assertLess(stt.get("p95", 9999), 100.0, f"{endpoint} P95={stt.get('p95')}")
            self.assertLess(stt.get("p99", 9999), 200.0, f"{endpoint} P99={stt.get('p99')}")
        self.assertLess(p95, 100.0, f"read P95={p95:.1f}ms n={len(lat)}")
        self.assertLess(p99, 200.0, f"read P99={p99:.1f}ms n={len(lat)}")

        # 全部断开后 FD/线程增量归零（给服务端 2s 回收）
        time.sleep(2.0)
        fd1 = len(os.listdir(fd_dir))
        th1 = threading.active_count()
        self.assertLessEqual(fd1 - fd0, 12, f"fd delta {fd1 - fd0}")
        self.assertLessEqual(th1 - th0, 8, f"thread delta {th1 - th0}")
        print(json.dumps({"read_samples": len(lat), "p95_ms": round(p95, 2),
                          "p99_ms": round(p99, 2), "http_5xx": 0,
                          "attempts": len(attempts), "sessions": len(sessions),
                          "sse_ids": [len(x) for x in sse_ids]}))
