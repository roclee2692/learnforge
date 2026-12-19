"""跨进程事件日志（供 REST SSE 使用）。

真相：`<LF_DATA>/ledger/events.jsonl`，每行 `{id, event, data, t}`。任何进程写入学习数据后
（CLI / MCP / Web / 测试）都会通过 `store.append_jsonl` 的旁路自动发布事件；事件只含类型与
数据仓库相对路径，不含题目、答案、摘录或任何 holdout 明细。

环形缓冲：事件文件超过 4096 行或 2 MiB 时在锁内压缩为最近 2048 行；`read_since` 对
`Last-Event-ID` 做补发，历史已被压缩时返回 `truncated=True` 供 SSE 发 `resync`。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import store

MAX_EVENTS = 4096
KEEP_EVENTS = 2048
MAX_BYTES = 2 * 1024 * 1024
MAX_REPLAY = 2048


def events_path(root: Path) -> Path:
    return Path(root) / "ledger" / "events.jsonl"


def _root_for(path: Path) -> Path | None:
    return store._find_root(Path(path))


_KIND = {
    "attempts.jsonl": "attempt",
    "errors.jsonl": "error_log",
    "sessions.jsonl": "session",
    "chunk_reviews.jsonl": "chunk_review",
    "chunks.jsonl": "chunks",
    "experiences.jsonl": "experience",
    "events.jsonl": "events",
}


def publish_for_path(path: Path) -> dict | None:
    """由 store 写入路径自动发布。holdout/ 与派生锁文件一律跳过。"""
    p = Path(path)
    if p.name.endswith((".lock", ".idem.json")) or p.suffix == ".lock":
        return None
    root = _root_for(p)
    if root is None:
        return None
    try:
        rel = Path(os.path.realpath(str(p))).relative_to(Path(os.path.realpath(str(root))))
    except ValueError:
        return None
    if "holdout" in rel.parts:
        return None
    if rel.as_posix() == "ledger/events.jsonl":
        return None
    kind = _KIND.get(p.name)
    if kind is None:
        kind = "bank" if rel.parts and rel.parts[0] == "bank" else "write"
    return publish(root, kind, {"path": rel.as_posix()})


def _tail_last_id(path: Path) -> int:
    """只读文件尾部，取最大 id；避免每次发布都全量扫描。"""
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            f.seek(max(0, size - 16384))
            chunk = f.read().decode("utf-8", errors="ignore")
        last = 0
        for line in chunk.splitlines():
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and isinstance(obj.get("id"), int):
                last = max(last, obj["id"])
        return last
    except OSError:
        return 0


def publish(root: Path, event: str, data: dict | None = None) -> dict:
    root = Path(root)
    path = events_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with store.file_lock(path):
        nxt = _tail_last_id(path) + 1
        rec = {"id": nxt, "event": str(event), "data": data or {}, "t": store.stamp()}
        store._append_line(path, rec)
        _compact_locked(path)
        return rec


def _compact_locked(path: Path) -> None:
    try:
        size = path.stat().st_size
        if size <= MAX_BYTES:
            return
        lines = path.read_text(encoding="utf-8").splitlines()
        if len(lines) <= KEEP_EVENTS:
            return
        keep = lines[-KEEP_EVENTS:]
        store.atomic_write_text(path, "\n".join(keep) + "\n")
    except OSError:
        return


def latest_id(root: Path) -> int:
    return _tail_last_id(events_path(Path(root)))


def read_since(root: Path, last_id: int = 0, *, limit: int = MAX_REPLAY) -> tuple[list[dict], bool]:
    """返回 (id > last_id 的事件, 是否因环缓冲截断而无法完整补发)。"""
    path = events_path(Path(root))
    if not path.exists():
        return [], False
    events: list[dict] = []
    total_after = 0
    first_retained = None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return [], False
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or not isinstance(obj.get("id"), int):
            continue
        if first_retained is None:
            first_retained = obj["id"]
        if obj["id"] > last_id:
            total_after += 1
            if len(events) < limit:
                events.append(obj)
    # A cursor older than the retained stream is a real event gap, not merely
    # a page-size truncation. Callers must resynchronize instead of skipping.
    gap = first_retained is not None and last_id > 0 and first_retained > last_id + 1
    if last_id == 0 and first_retained is not None and first_retained > 1:
        gap = True
    return events, total_after > limit or gap