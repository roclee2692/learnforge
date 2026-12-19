"""纯标准库冷启动增量索引（SQLite，派生物，可丢弃）。

- 位置：`<LF_DATA>/ledger/.v2_index.sqlite3`（`ledger/.v2_index.*` 契约）。
- 记录每个 JSONL 的 size / mtime / 已索引字节偏移 / 前缀指纹；文件增长时只读新增字节（O(Δ)）。
- 文件被截断、重写、修复、缺失或索引损坏时自动全量重建；结果与 `store.read_jsonl` 逐值等价。
- 严禁索引 `holdout/*.jsonl` 原文；只允许 `ledger/holdout.jsonl` 已考汇总。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path

from .store import LFError, read_jsonl

SCHEMA_VERSION = 2
INDEX_NAME = ".v2_index.sqlite3"

_CACHE: dict = {}
_CACHE_LOCK = None


def _cache_lock():
    global _CACHE_LOCK
    if _CACHE_LOCK is None:
        import threading
        _CACHE_LOCK = threading.RLock()
    return _CACHE_LOCK


def clear_cache() -> None:
    with _cache_lock():
        _CACHE.clear()

_ALLOWED_LEDGER = {
    "attempts.jsonl", "errors.jsonl", "holdout.jsonl", "sessions.jsonl",
    "chunks.jsonl", "chunk_reviews.jsonl", "review_queue.jsonl", "reviews.jsonl",
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fingerprint(prefix: bytes) -> str:
    """前缀指纹：头 4KiB + 尾 4KiB + 长度，足够识别重写且成本恒定。"""
    head = prefix[:4096]
    tail = prefix[-4096:] if len(prefix) > 4096 else prefix
    return _sha(head) + ":" + _sha(tail) + f":{len(prefix)}"


def _attempt_row(rel: str, line_no: int, obj: dict) -> tuple:
    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    def jdump(v):
        return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else None
    correct = obj.get("correct") if isinstance(obj.get("correct"), bool) else None
    hints = obj.get("hints_used") if isinstance(obj.get("hints_used"), int) and not isinstance(obj.get("hints_used"), bool) else None
    return (rel, line_no, str(obj.get("q", "")), str(obj.get("t", "")),
            num(obj.get("score")), int(correct) if correct is not None else None, hints,
            num(obj.get("seconds")), num(obj.get("confidence")),
            str(obj.get("skill_id")) if obj.get("skill_id") else None,
            str(obj.get("pack")) if obj.get("pack") else None,
            num((obj.get("difficulty") or {}).get("est")
                if isinstance(obj.get("difficulty"), dict) else obj.get("difficulty")),
            jdump(obj.get("concept")), jdump(obj.get("rubric_scores")))


def _fingerprint_file(path: Path, indexed_bytes: int) -> str:
    """只读文件头尾各 4KiB 计算指纹，避免每次追加都重读整个前缀。"""
    if indexed_bytes <= 0:
        return _fingerprint(b"")
    head = b""
    tail = b""
    with path.open("rb") as f:
        head = f.read(min(4096, indexed_bytes))
        f.seek(max(0, indexed_bytes - 4096))
        tail = f.read(indexed_bytes - f.tell())
    return _sha(head) + ":" + _sha(tail) + f":{indexed_bytes}"


class IndexStore:
    def __init__(self, root: Path, *, db_path: Path | None = None):
        self.root = Path(root)
        self.db_path = Path(db_path) if db_path else self.root / "ledger" / INDEX_NAME
        self.last_warnings: list[str] = []

    # ------------------------------------------------------------ 连接/损坏恢复
    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        try:
            con.execute("PRAGMA journal_mode=DELETE")
            con.execute("PRAGMA synchronous=NORMAL")
            ver = con.execute("PRAGMA user_version").fetchone()[0]
            if ver not in (0, SCHEMA_VERSION):
                con.close()
                self.reset()
                con = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
            if ver != SCHEMA_VERSION:
                self._init_schema(con)
        except sqlite3.OperationalError:
            con.close()
            raise
        except sqlite3.DatabaseError:
            try:
                con.close()
            except sqlite3.Error:
                pass
            self.reset()
            con = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
            self._init_schema(con)
        return con

    def _init_schema(self, con: sqlite3.Connection) -> None:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS sources(
                rel TEXT PRIMARY KEY,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                indexed_bytes INTEGER NOT NULL,
                fingerprint TEXT NOT NULL,
                line_count INTEGER NOT NULL,
                updated TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS records(
                rel TEXT NOT NULL,
                line_no INTEGER NOT NULL,
                offset INTEGER NOT NULL,
                length INTEGER NOT NULL,
                data TEXT NOT NULL,
                PRIMARY KEY(rel, line_no)
            );
            CREATE INDEX IF NOT EXISTS idx_records_rel ON records(rel, line_no);
            CREATE TABLE IF NOT EXISTS attempt_fields(
                rel TEXT NOT NULL,
                line_no INTEGER NOT NULL,
                q TEXT,
                t TEXT,
                score REAL,
                correct INTEGER,
                hints INTEGER,
                seconds REAL,
                confidence REAL,
                skill_id TEXT,
                pack TEXT,
                difficulty REAL,
                concept_json TEXT,
                rubric_json TEXT,
                PRIMARY KEY(rel, line_no)
            );
            """
        )
        con.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def reset(self) -> None:
        """索引损坏：删除派生文件，下次访问全量重建。"""
        for suffix in ("", "-journal", "-wal", "-shm"):
            p = Path(str(self.db_path) + suffix)
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    # ------------------------------------------------------------ 候选文件
    def candidate_files(self) -> list[str]:
        rels: list[str] = []
        bank = self.root / "bank"
        if bank.exists():
            rels += [f"bank/{p.name}" for p in sorted(bank.glob("*.jsonl")) if p.is_file()]
        ledger = self.root / "ledger"
        for name in sorted(_ALLOWED_LEDGER):
            if (ledger / name).is_file():
                rels.append(f"ledger/{name}")
        packs = self.root / "packs"
        if packs.exists():
            for pd in sorted(packs.iterdir()):
                if not pd.is_dir():
                    continue
                for name in ("chunks.jsonl", "experiences.jsonl"):
                    if (pd / name).is_file():
                        rels.append(f"packs/{pd.name}/{name}")
        # 硬红线：绝不返回 holdout/ 下原文
        return [r for r in rels if not r.startswith("holdout/") and "/holdout/" not in r]

    def _path(self, rel: str) -> Path:
        if rel.startswith("holdout/") or "/holdout/" in rel or rel.split("/")[0] == "holdout":
            raise LFError("增量索引严禁读取 holdout/ 原文")
        return self.root / rel

    # ------------------------------------------------------------ 同步
    def sync(self, files: list[str] | None = None) -> dict:
        con = self._connect()
        stats = {"files": 0, "appended_lines": 0, "rebuilt_files": 0, "unchanged": 0,
                 "skipped_invalid": 0, "removed": 0}
        try:
            rels = files if files is not None else self.candidate_files()
            present = set(rels)
            for rel in rels:
                p = self._path(rel)
                if not p.exists():
                    continue
                stats["files"] += 1
                action, added, skipped = self._sync_one(con, rel, p)
                stats["appended_lines"] += added
                stats["skipped_invalid"] += skipped
                if action == "rebuild":
                    stats["rebuilt_files"] += 1
                elif action == "unchanged":
                    stats["unchanged"] += 1
            # 删除已消失文件的索引
            for row in con.execute("SELECT rel FROM sources").fetchall():
                rel = row[0]
                if rel not in present and not self._path(rel).exists():
                    con.execute("DELETE FROM records WHERE rel=?", (rel,))
                    con.execute("DELETE FROM sources WHERE rel=?", (rel,))
                    stats["removed"] += 1
        finally:
            con.close()
        return stats

    def _sync_one(self, con: sqlite3.Connection, rel: str, p: Path) -> tuple[str, int, int]:
        st = p.stat()
        row = con.execute(
            "SELECT size, mtime_ns, indexed_bytes, fingerprint, line_count FROM sources WHERE rel=?",
            (rel,)).fetchone()
        if row is None:
            return "rebuild", *self._full_rebuild(con, rel, p)
        size, mtime_ns, indexed_bytes, fp_old, line_count = row
        if st.st_size == indexed_bytes and st.st_mtime_ns == mtime_ns:
            return "unchanged", 0, 0
        # 只读前缀头尾 4KiB 比对指纹，不重读整个文件
        if st.st_size < indexed_bytes or _fingerprint_file(p, indexed_bytes) != fp_old:
            return "rebuild", *self._full_rebuild(con, rel, p)
        if st.st_size == indexed_bytes:
            con.execute("UPDATE sources SET mtime_ns=?, updated=? WHERE rel=?",
                        (st.st_mtime_ns, self._now(), rel))
            return "unchanged", 0, 0
        # 增量：从 indexed_bytes 起追加
        added = skipped = 0
        new_bytes = 0
        with p.open("rb") as f:
            f.seek(indexed_bytes)
            chunk = f.read()
        pos = 0
        line_no = line_count
        rows = []
        attempt_rows = []
        while True:
            start = pos
            nl = chunk.find(b"\n", pos)
            if nl < 0:
                break
            raw = chunk[start:nl]
            new_bytes += nl + 1 - start
            pos = nl + 1
            if not raw.strip():
                continue
            line_no += 1
            try:
                obj = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                skipped += 1
                continue
            rows.append((rel, line_no, indexed_bytes + start,
                         len(raw), json.dumps(obj, ensure_ascii=False)))
            if rel == "ledger/attempts.jsonl":
                attempt_rows.append(_attempt_row(rel, line_no, obj))
            added += 1
        if rows:
            con.execute("BEGIN")
            con.executemany(
                "INSERT OR REPLACE INTO records(rel,line_no,offset,length,data) VALUES(?,?,?,?,?)",
                rows)
            if attempt_rows:
                con.executemany(
                    "INSERT OR REPLACE INTO attempt_fields VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    attempt_rows)
            con.execute("COMMIT")
        new_indexed = indexed_bytes + new_bytes
        con.execute(
            "UPDATE sources SET size=?, mtime_ns=?, indexed_bytes=?, fingerprint=?, line_count=?, updated=? WHERE rel=?",
            (st.st_size, st.st_mtime_ns, new_indexed, _fingerprint_file(p, new_indexed),
             line_count + added + skipped, self._now(), rel))
        return "incremental", added, skipped

    def _full_rebuild(self, con: sqlite3.Connection, rel: str, p: Path) -> tuple[int, int]:
        con.execute("DELETE FROM records WHERE rel=?", (rel,))
        con.execute("DELETE FROM attempt_fields WHERE rel=?", (rel,))
        raw = p.read_bytes()
        rows = []
        attempt_rows = []
        valid = skipped = 0
        offset = 0
        line_no = 0
        start = 0
        while True:
            nl = raw.find(b"\n", start)
            if nl < 0:
                break
            line = raw[start:nl]
            if line.strip():
                line_no += 1
                try:
                    obj = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    skipped += 1
                else:
                    valid += 1
                    rows.append((rel, line_no, start, len(line),
                                 json.dumps(obj, ensure_ascii=False)))
                    if rel == "ledger/attempts.jsonl":
                        attempt_rows.append(_attempt_row(rel, line_no, obj))
            start = nl + 1
        if rows:
            con.execute("BEGIN")
            con.executemany(
                "INSERT OR REPLACE INTO records(rel,line_no,offset,length,data) VALUES(?,?,?,?,?)",
                rows)
            if attempt_rows:
                con.executemany(
                    "INSERT OR REPLACE INTO attempt_fields VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    attempt_rows)
            con.execute("COMMIT")
        indexed_bytes = start  # 只索引完整行；尾部半行留给下次
        st = p.stat()
        con.execute(
            "INSERT OR REPLACE INTO sources(rel,size,mtime_ns,indexed_bytes,fingerprint,line_count,updated) "
            "VALUES(?,?,?,?,?,?,?)",
            (rel, st.st_size, st.st_mtime_ns, indexed_bytes,
             _fingerprint_file(p, indexed_bytes), line_no, self._now()))
        return valid, skipped

    @staticmethod
    def _now() -> str:
        from datetime import datetime
        return datetime.now().isoformat(timespec="seconds")

    # ------------------------------------------------------------ 查询
    def records(self, rel: str, *, sync: bool = True) -> list[dict]:
        p = self._path(rel)
        if sync:
            self.sync([rel])
        try:
            st = p.stat()
            sig = (st.st_size, st.st_mtime_ns)
        except OSError:
            sig = None
        key = (str(self.db_path), rel)
        with _cache_lock():
            hit = _CACHE.get(key)
            if hit and hit[0] == sig:
                return list(hit[1])
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT data FROM records WHERE rel=? ORDER BY line_no", (rel,)).fetchall()
        finally:
            con.close()
        out = [json.loads(r[0]) for r in rows]
        with _cache_lock():
            _CACHE[key] = (sig, out)
        return list(out)

    def attempt_summary(self, rel: str = "ledger/attempts.jsonl", *, sync: bool = True) -> dict:
        """按题号前缀聚合作答数与最新时间；避免 overview 冷路径反序列化万级记录。"""
        if sync:
            self.sync([rel])
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT substr(q,1,instr(q,'-')-1) AS pack, COUNT(*), MAX(t) "
                "FROM attempt_fields WHERE rel=? GROUP BY 1", (rel,)).fetchall()
        finally:
            con.close()
        by_pack = {str(p): int(n) for p, n, _t in rows if p}
        last = max((str(t) for _p, _n, t in rows if t), default=None)
        return {"total": sum(by_pack.values()), "by_pack": by_pack, "last": last}

    def attempt_records(self, rel: str = "ledger/attempts.jsonl", *, pack: str | None = None) -> list[dict]:
        p = self._path(rel)
        self.sync([rel])
        try:
            stt = p.stat()
            sig = (stt.st_size, stt.st_mtime_ns)
        except OSError:
            sig = None
        key = ("attempts", str(self.db_path), rel, pack)
        with _cache_lock():
            hit = _CACHE.get(key)
            if hit and hit[0] == sig:
                return list(hit[1])
        con = self._connect()
        try:
            if pack:
                rows = con.execute(
                    "SELECT q,t,score,correct,hints,seconds,confidence,skill_id,pack,difficulty,"
                    "concept_json,rubric_json FROM attempt_fields WHERE rel=? AND q LIKE ? ORDER BY line_no",
                    (rel, pack + "-%")).fetchall()
            else:
                rows = con.execute(
                    "SELECT q,t,score,correct,hints,seconds,confidence,skill_id,pack,difficulty,"
                    "concept_json,rubric_json FROM attempt_fields WHERE rel=? ORDER BY line_no",
                    (rel,)).fetchall()
        finally:
            con.close()
        out = []
        for (q, t, score, correct, hints, seconds, confidence, skill_id, pack,
             difficulty, concept_json, rubric_json) in rows:
            rec = {"q": q, "t": t}
            if score is not None:
                rec["score"] = score
            if correct is not None:
                rec["correct"] = bool(correct)
            if hints is not None:
                rec["hints_used"] = hints
            if seconds is not None:
                rec["seconds"] = seconds
            if confidence is not None:
                rec["confidence"] = confidence
            if skill_id:
                rec["skill_id"] = skill_id
            if pack:
                rec["pack"] = pack
            if difficulty is not None:
                rec["difficulty"] = {"est": difficulty}
            if concept_json:
                try:
                    rec["concept"] = json.loads(concept_json)
                except json.JSONDecodeError:
                    pass
            if rubric_json:
                try:
                    rec["rubric_scores"] = json.loads(rubric_json)
                except json.JSONDecodeError:
                    pass
            out.append(rec)
        with _cache_lock():
            _CACHE[key] = (sig, out)
        return list(out)

    def count(self, rel: str) -> int:
        con = self._connect()
        try:
            row = con.execute("SELECT COUNT(*) FROM records WHERE rel=?", (rel,)).fetchone()
            return int(row[0]) if row else 0
        finally:
            con.close()

    def line_counts(self) -> dict:
        con = self._connect()
        try:
            rows = con.execute("SELECT rel,line_count FROM sources").fetchall()
        finally:
            con.close()
        return {r[0]: int(r[1]) for r in rows}

    def stats(self) -> dict:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT rel,size,mtime_ns,indexed_bytes,line_count,updated FROM sources ORDER BY rel").fetchall()
        finally:
            con.close()
        return {r[0]: {"size": r[1], "mtime_ns": r[2], "indexed_bytes": r[3],
                       "line_count": r[4], "updated": r[5]} for r in rows}


def indexed_or_jsonl(data, rel: str, *, verify: bool = False) -> tuple[list[dict], str]:
    """优先增量索引；任何索引异常都无损回退纯 JSONL 解析。

    verify=True 时与纯解析逐值对拍（测试/诊断契约用）；生产热路径不重复解析全文件。
    """
    path = data.root / rel
    try:
        recs = IndexStore(data.root).records(rel)
        if verify:
            pure = read_jsonl(path)
            if recs != pure:
                return pure, "jsonl"
        return recs, "index"
    except Exception:
        return read_jsonl(path), "jsonl"