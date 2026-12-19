"""Optional exact filesystem invalidation with Linux inotify.

No background polling and no stale grace period: generation() drains pending
kernel events synchronously. Unsupported platforms return None and callers use
ordinary per-file signatures instead.
"""
from __future__ import annotations

import atexit
import ctypes
import errno
import os
from pathlib import Path
import struct
import threading
from collections import OrderedDict

# Do not include IN_ACCESS: scanning directories must not generate new work.
_MASK = (0x00000002 | 0x00000008 | 0x00000040 | 0x00000080 |
         0x00000100 | 0x00000200 | 0x00000004)
_IN_ISDIR = 0x40000000
_IN_Q_OVERFLOW = 0x00004000
_LIBC = None
try:
    if os.name == "posix":
        _LIBC = ctypes.CDLL(None, use_errno=True)
        _LIBC.inotify_init1.argtypes = [ctypes.c_int]
        _LIBC.inotify_init1.restype = ctypes.c_int
        _LIBC.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        _LIBC.inotify_add_watch.restype = ctypes.c_int
except Exception:  # pragma: no cover - non-Linux fallback
    _LIBC = None


class _Watch:
    def __init__(self, root: Path):
        self.root = root
        self.generation = 0
        self.safe_generation = 0
        self.unsafe_generation = 0
        self.lock = threading.Lock()
        self.fd = _LIBC.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC) if _LIBC else -1
        if self.fd < 0:
            raise OSError("inotify unavailable")
        self.wds = {}
        self._add_tree(root)

    def _watch(self, path: Path):
        if "holdout" in path.parts or path in self.wds.values():
            return
        wd = _LIBC.inotify_add_watch(self.fd, os.fsencode(path), _MASK)
        if wd >= 0:
            self.wds[wd] = path

    def _add_tree(self, root: Path):
        self._watch(root)
        try:
            for base, dirs, _files in os.walk(root):
                dirs[:] = [d for d in dirs if d != "holdout" and not d.startswith(".git")]
                for d in dirs:
                    self._watch(Path(base) / d)
        except OSError:
            pass

    def drain(self) -> int:
        with self.lock:
            while True:
                try:
                    raw = os.read(self.fd, 262144)
                except BlockingIOError:
                    break
                except OSError as e:
                    if e.errno == errno.EINTR:
                        continue
                    return self.generation
                if not raw:
                    break
                offset = 0
                dirty_dirs = False
                while offset + 16 <= len(raw):
                    wd, mask, _cookie, length = struct.unpack_from("iIII", raw, offset)
                    name = raw[offset + 16:offset + 16 + length].split(b"\0", 1)[0]
                    offset += 16 + length
                    self.generation += 1
                    base = self.wds.get(wd)
                    changed = (base / os.fsdecode(name)) if base is not None else None
                    if changed is not None:
                        safe = changed.name in (".committed-projection-v1.json", ".committed-session.json") or \
                               changed.name.startswith((".committed-projection-v1.json.tmp-", ".committed-session.json.tmp-"))
                        relevant = (changed.name in ("attempts.jsonl", "errors.jsonl", "sessions.jsonl", "reviews.jsonl", "review_queue.jsonl")
                                    or changed.suffix in (".jsonl", ".yaml", ".yml"))
                        if safe:
                            self.safe_generation = self.generation
                        elif relevant:
                            self.unsafe_generation = self.generation
                    if mask & _IN_Q_OVERFLOW:
                        self.generation += 1
                        self.unsafe_generation = self.generation
                    if mask & _IN_ISDIR:
                        dirty_dirs = True
                if dirty_dirs:
                    self._add_tree(self.root)
            return self.generation

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


_WATCHES = OrderedDict()
_GUARD = threading.Lock()


def generation(root: Path) -> int | None:
    root = Path(root).resolve()
    with _GUARD:
        watch = _WATCHES.get(root)
        if watch:
            _WATCHES.move_to_end(root)
        if watch is None:
            try:
                watch = _Watch(root)
            except OSError:
                _WATCHES[root] = False
                return None
            _WATCHES[root] = watch
            while len(_WATCHES) > 32:
                _old_root, old = _WATCHES.popitem(last=False)
                if old:
                    old.close()
    if watch is False:
        return None
    return watch.drain()


def snapshot_trusted(root: Path) -> bool:
    root = Path(root).resolve()
    with _GUARD:
        watch = _WATCHES.get(root)
    if not watch:
        return False
    watch.drain()
    return watch.safe_generation > 0 and watch.safe_generation >= watch.unsafe_generation


def _close_all():
    for watch in list(_WATCHES.values()):
        if watch:
            watch.close()


atexit.register(_close_all)
