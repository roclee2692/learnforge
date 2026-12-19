"""数据层读写。数据仓库是普通文件：YAML 放配置，JSONL 放只追加的记录。

数据仓库位置按顺序查找：环境变量 LF_DATA → 当前目录向上找 learnforge.yaml → ~/.config/learnforge/config.yaml。
holdout/（盲测卷）只有 holdout 命令能碰，其他代码路径一律经过 _guard 拒绝。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from . import yamlcompat as yaml

try:  # Windows 上无 fcntl；保留线程锁与原子写，跨进程锁降级为进程内锁
    import fcntl  # type: ignore
except ImportError:  # pragma: no cover - 取决于平台
    fcntl = None

CONFIG = Path.home() / ".config" / "learnforge" / "config.yaml"
MARKER = "learnforge.yaml"


class LFError(Exception):
    pass


class ETagConflict(LFError):
    """乐观锁冲突。REST 层映射为 412 Precondition Failed。"""

    def __init__(self, expected, current):
        self.expected = expected
        self.current = current
        super().__init__(f"ETag 冲突：期望 {expected!r}，当前 {current!r}")


# ---------------------------------------------------------------- 进程/线程锁

_THREAD_LOCKS: dict = {}
_THREAD_LOCKS_GUARD = threading.Lock()
_HELD = threading.local()  # 当前线程持有的锁路径及计数（支持可重入读）


def _thread_lock(key: str) -> threading.RLock:
    with _THREAD_LOCKS_GUARD:
        lk = _THREAD_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _THREAD_LOCKS[key] = lk
        return lk


def lock_path(path: Path) -> Path:
    """锁文件与目标同目录，隐藏命名，不会被 *.jsonl / *.yaml 通配匹配。"""
    p = Path(path)
    return p.with_name(f".{p.name}.lock")


class LockBusy(Exception):
    """Non-blocking lock contention, distinct from storage failures."""


@contextlib.contextmanager
def file_lock(path: Path, *, shared: bool = False, create: bool = True, blocking: bool = True):
    """跨进程文件锁（fcntl.flock）+ 进程内线程锁。

    同一进程的多个线程先走线程锁，避免 flock 语义在不同平台上的差异；
    跨进程用 flock 独占。create=False 用于严格只读路径（如 repair dry-run）。
    """
    lp = lock_path(Path(path))
    key = os.path.realpath(str(lp))
    tl = _thread_lock(key)
    if not tl.acquire(blocking=blocking):
        raise LockBusy()
    try:
        counts = getattr(_HELD, "counts", None)
        if counts is None:
            counts = {}
            _HELD.counts = counts
        fd = None
        if create:
            lp.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(lp), os.O_RDWR | os.O_CREAT, 0o600)
        elif lp.exists():
            fd = os.open(str(lp), os.O_RDWR)
        counts[key] = counts.get(key, 0) + 1
        try:
            if fd is not None and fcntl is not None:
                flags = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
                try:
                    fcntl.flock(fd, flags if blocking else flags | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    if blocking:
                        raise
                    raise LockBusy() from exc
            yield
        finally:
            counts[key] = counts.get(key, 1) - 1
            if counts[key] <= 0:
                counts.pop(key, None)
            if fd is not None:
                if fcntl is not None:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                os.close(fd)
    finally:
        tl.release()


# ---------------------------------------------------------------- 原子写与 ETag

def atomic_write_bytes(path: Path, data: bytes, *, fsync: bool = True) -> None:
    """同目录临时文件 + fsync + os.replace；读者永远只会看到旧文件或新文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        os.replace(tmp, path)
        if fsync:
            try:
                dfd = os.open(str(path.parent), os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str, *, fsync: bool = True) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), fsync=fsync)


def etag_for_content(content) -> str:
    """确定性强 ETag：sha256(内容字节)，带双引号，可直接放进 HTTP 头。"""
    raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    return '"sha256:' + hashlib.sha256(raw).hexdigest() + '"'


def compute_etag(path: Path) -> str:
    path = Path(path)
    raw = path.read_bytes() if path.exists() else b""
    return etag_for_content(raw)


def write_with_etag(path: Path, content, expected_etag: str | None, *, fsync: bool = True) -> str:
    """乐观锁写入。expected_etag 为 None 表示无条件写；"*" 表示文件必须存在。

    冲突抛 ETagConflict（携带 current），供 REST 返回 412 与最新 ETag。
    """
    path = Path(path)
    raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
    with file_lock(path):
        current = compute_etag(path)
        if expected_etag == "*":
            if not path.exists():
                raise ETagConflict("*", current)
        elif expected_etag is not None and expected_etag != current:
            raise ETagConflict(expected_etag, current)
        atomic_write_bytes(path, raw, fsync=fsync)
        return etag_for_content(raw)


# ---------------------------------------------------------------- 定位

def data_root() -> Path:
    env = os.environ.get("LF_DATA")
    if env:
        return Path(env).expanduser().resolve()
    cur = Path.cwd().resolve()
    for p in [cur, *cur.parents]:
        if (p / MARKER).exists():
            return p
    if CONFIG.exists():
        cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
        if cfg.get("data"):
            return Path(cfg["data"]).expanduser().resolve()
    raise LFError("找不到数据仓库：先运行 lf init-data <目录>，或设置环境变量 LF_DATA")


def register(root: Path) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(yaml.safe_dump({"data": str(root)}, allow_unicode=True), encoding="utf-8")


def _guard(path: Path, allow_holdout: bool = False, root: Path | None = None) -> Path:
    """盲测路径守卫。

    - 先把路径解析成真实路径（消掉 .. 与符号链接），再判断，符号链接指向 holdout/ 也拦得住；
    - 只看相对数据仓库根的部分：仓库的上级目录恰好叫 holdout 时不误拦合法路径；
    - 找不到仓库根或在仓库之外时，保守拦截任何含 holdout 分量的路径。
    """
    if allow_holdout:
        return path
    rp = Path(os.path.realpath(str(path)))
    base = Path(os.path.realpath(str(root))) if root is not None else None
    if base is None:
        for p in [rp, *rp.parents]:
            if (p / MARKER).is_file():
                base = p
                break
    if base is not None:
        try:
            rel = rp.relative_to(base)
        except ValueError:
            rel = None
        if rel is not None:
            if "holdout" in rel.parts:
                raise LFError("盲测卷已锁定：只有 lf holdout 命令可以读写 holdout/")
            return path
    if "holdout" in rp.parts:
        raise LFError("盲测卷已锁定：只有 lf holdout 命令可以读写 holdout/")
    return path


# ---------------------------------------------------------------- 文件读写

def _find_root(path: Path) -> Path | None:
    for p in [Path(os.path.realpath(str(path))), *Path(os.path.realpath(str(path))).parents]:
        if (p / MARKER).is_file():
            return p
    return None


def load_yaml(path: Path, default=None):
    _guard(path)
    if not path.exists():
        return default
    return yaml.safe_load(path.read_text(encoding="utf-8")) or default


def read_jsonl(path: Path, allow_holdout: bool = False) -> list:
    _guard(path, allow_holdout)
    path = Path(path)
    if not path.exists():
        return []
    lp = lock_path(path)
    # 只读时共享锁；若当前线程已持有该文件的写锁（可重入调用），直接读，避免 flock 自锁。
    held = getattr(_HELD, "counts", {})
    use_lock = lp.exists() and held.get(os.path.realpath(str(lp)), 0) == 0
    ctx = file_lock(path, shared=True, create=False) if use_lock else contextlib.nullcontext()
    with ctx:
        text = path.read_text(encoding="utf-8")
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise LFError(f"{path} 第 {n} 行不是合法 JSON：{e}") from e
    return out


def _idem_path(path: Path) -> Path:
    p = Path(path)
    return p.with_name(f".{p.name}.idem.json")


def _idem_load(path: Path) -> dict:
    ip = _idem_path(path)
    if not ip.exists():
        return {"meta": {}, "keys": {}}
    try:
        doc = json.loads(ip.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"meta": {}, "keys": {}}
    if not isinstance(doc, dict) or not isinstance(doc.get("keys"), dict):
        return {"meta": {}, "keys": {}}
    doc.setdefault("meta", {})
    return doc


def _idem_rebuild(path: Path, size: int) -> dict:
    keys = {}
    if path.exists():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            text = ""
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict) and rec.get("_idempotency_key"):
                keys[str(rec["_idempotency_key"])] = rec
    return {"meta": {"size": size}, "keys": keys}


def _append_line(path: Path, rec: dict) -> None:
    """调用方必须已持有文件锁。单次 write + fsync，保证追加行完整。"""
    raw = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
    with path.open("ab") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def _publish_write(path: Path) -> None:
    """把写入事件交给 events 模块；事件只带类型与相对路径，不带记录内容。"""
    try:
        from . import events
        events.publish_for_path(path)
    except Exception:
        # 事件总线是可选旁路：绝不让通知失败影响主写入。
        pass


def append_jsonl(path: Path, rec: dict, allow_holdout: bool = False,
                 idempotency_key: str | None = None) -> dict | None:
    """加锁追加一行 JSONL。

    - 跨进程/线程零撕裂、零丢行；
    - 可选 idempotency_key：同 key 并发只落盘一次，所有调用返回同一份原记录；
    - 返回落盘记录（带 key 时）或 None（兼容既有调用）。
    """
    if not isinstance(rec, dict):
        raise LFError("JSONL 记录必须是对象")
    _guard(path, allow_holdout)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stored = None
    with file_lock(path):
        if idempotency_key is None:
            _append_line(path, rec)
        else:
            key = str(idempotency_key)
            if not key:
                raise LFError("idempotency_key 不能为空")
            size = path.stat().st_size if path.exists() else 0
            idem = _idem_load(path)
            if idem["meta"].get("size") != size:
                idem = _idem_rebuild(path, size)
            if key in idem["keys"]:
                return idem["keys"][key]
            stored = dict(rec)
            stored["_idempotency_key"] = key
            _append_line(path, stored)
            new_size = path.stat().st_size
            idem["keys"][key] = stored
            idem["meta"]["size"] = new_size
            atomic_write_text(_idem_path(path),
                              json.dumps(idem, ensure_ascii=False, separators=(",", ":")) + "\n")
    _publish_write(path)
    return stored


def set_yaml_key(path: Path, key: str, value) -> None:
    """改顶层键的值，保留文件里的注释和顺序（加锁 + 原子覆写）。"""
    _guard(path)
    with file_lock(path):
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        dumped = yaml.safe_dump({key: value}, allow_unicode=True, default_flow_style=True).strip()
        if dumped.startswith("{") and dumped.endswith("}"):
            dumped = dumped[1:-1].strip()
        pat = re.compile(rf"^{re.escape(key)}:.*$", re.M)
        text = pat.sub(dumped, text, count=1) if pat.search(text) else text.rstrip("\n") + f"\n{dumped}\n"
        atomic_write_text(path, text)
    _publish_write(path)


# ---------------------------------------------------------------- 损坏 JSONL 隔离修复

def repair_jsonl(path: Path, *, dry_run: bool = True) -> dict:
    """识别 BOM / NUL / 截断 UTF-8 / 尾部半行 / 非法 JSON / 非字典行，隔离到 ledger/quarantine/。

    合法记录逐行原样保留（零丢失）。dry_run=True 严格只读：不建目录、不写文件、不建锁。
    绝不触碰 holdout/。
    """
    _guard(path)
    path = Path(path)
    result = {
        "path": str(path), "dry_run": bool(dry_run), "exists": path.exists(),
        "total_lines": 0, "valid_lines": 0, "invalid_lines": 0,
        "issues": {"bom": 0, "nul_byte": 0, "invalid_utf8": 0, "tail_truncated": 0,
                   "invalid_json": 0, "non_dict": 0},
        "quarantine_path": None, "quarantine_count": 0, "written": False,
    }
    if not path.exists():
        return result
    if dry_run:
        raw = path.read_bytes()
    else:
        with file_lock(path):
            raw = path.read_bytes()
            return _repair_jsonl_locked(path, raw, result)
    return _repair_jsonl_parse(raw, result)


def _repair_jsonl_parse(raw: bytes, result: dict) -> dict:
    lines = raw.split(b"\n")
    if raw.endswith(b"\n"):
        lines = lines[:-1]
    bom = raw.startswith(b"\xef\xbb\xbf")
    if bom:
        result["issues"]["bom"] = 1
    valid: list[str] = []
    bad: list[tuple[int, str, bytes]] = []
    for idx, line in enumerate(lines, 1):
        result["total_lines"] += 1
        if idx == 1 and line.startswith(b"\xef\xbb\xbf"):
            line = line[3:]
        if idx == len(lines) and not raw.endswith(b"\n") and line:
            tail = True
        else:
            tail = False
        if not line.strip():
            continue
        if b"\x00" in line:
            bad.append((idx, "nul_byte", line))
            result["issues"]["nul_byte"] += 1
            continue
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError:
            reason = "tail_truncated" if tail else "invalid_utf8"
            bad.append((idx, reason, line))
            result["issues"][reason] += 1
            continue
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            reason = "tail_truncated" if tail else "invalid_json"
            bad.append((idx, reason, line))
            result["issues"][reason] += 1
            continue
        if not isinstance(obj, dict):
            bad.append((idx, "non_dict", line))
            result["issues"]["non_dict"] += 1
            continue
        valid.append(text)
    result["valid_lines"] = len(valid)
    result["invalid_lines"] = len(bad)
    result["_valid_texts"] = valid
    result["_bad"] = bad
    return result


def _repair_jsonl_locked(path: Path, raw: bytes, result: dict) -> dict:
    parsed = _repair_jsonl_parse(raw, result)
    valid = parsed.pop("_valid_texts")
    bad = parsed.pop("_bad")
    if bad:
        root = _find_root(path)
        qdir = (root / "ledger" / "quarantine") if root else (path.parent / "quarantine")
        ts = now().strftime("%Y%m%dT%H%M%S%f")
        qpath = qdir / f"{path.stem}.{ts}.quarantine.jsonl"
        rows = []
        for line_no, reason, rawline in bad:
            try:
                raw_txt = rawline.decode("utf-8", errors="replace")
                rows.append({"line": line_no, "reason": reason, "raw": raw_txt})
            except Exception:  # pragma: no cover - 防御
                import base64
                rows.append({"line": line_no, "reason": reason,
                             "raw_b64": base64.b64encode(rawline).decode("ascii")})
        atomic_write_text(qpath, "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
        parsed["quarantine_path"] = str(qpath)
        parsed["quarantine_count"] = len(rows)
    body = ("\n".join(valid) + "\n") if valid else ""
    atomic_write_text(path, body)
    parsed["written"] = True
    return parsed


def now() -> datetime:
    fake = os.environ.get("LF_NOW")  # 测试用：固定“现在”的时间
    return datetime.fromisoformat(fake) if fake else datetime.now()


def stamp() -> str:
    return now().strftime("%Y-%m-%dT%H:%M")


# ---------------------------------------------------------------- 热路径只读缓存（按文件 size/mtime_ns 失效）

_CACHE_LOCK = threading.RLock()
_PACK_CACHE: dict = {}
_MAP_CACHE: dict = {}
_BANK_CACHE: dict = {}
_META_CACHE: dict = {}
_BANK_DISK_CACHE: dict = {}


def _stat_sig(path: Path):
    try:
        st = Path(path).stat()
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def _dir_sig(paths) -> tuple:
    return tuple(sorted((str(p), _stat_sig(p)) for p in paths))


def _meta_path(root: Path) -> Path:
    return Path(root) / "ledger" / ".v2_meta.json"


def _bank_disk_path(root: Path) -> Path:
    return Path(root) / "ledger" / ".v2_bank.json"


def _bank_disk_get(root: Path, sig):
    root = Path(root)
    path = _bank_disk_path(root)
    fsig = _stat_sig(path)
    key = str(root.resolve())
    with _CACHE_LOCK:
        hit = _BANK_DISK_CACHE.get(key)
        if hit and hit[0] == fsig:
            doc = hit[1]
        else:
            doc = None
    if doc is None:
        if not path.exists():
            return None
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        with _CACHE_LOCK:
            _BANK_DISK_CACHE[key] = (fsig, doc)
    try:
        stored = doc.get("sig")
        if stored is None:
            return None
        norm = tuple((x[0], tuple(x[1]) if isinstance(x[1], list) else x[1]) for x in stored)
        if norm != sig:
            return None
        qs = doc.get("questions")
        return qs if isinstance(qs, dict) else None
    except (TypeError, IndexError):
        return None


def _bank_disk_set(root: Path, sig, qs: dict) -> None:
    root = Path(root)
    path = _bank_disk_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"sig": [[a, list(b) if isinstance(b, tuple) else b] for a, b in sig],
               "questions": qs}
    try:
        atomic_write_text(path, json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")
        fsig = _stat_sig(path)
        with _CACHE_LOCK:
            _BANK_DISK_CACHE[str(root.resolve())] = (fsig, payload)
    except OSError:
        pass


def _meta_read(root: Path) -> dict:
    path = _meta_path(root)
    sig = _stat_sig(path)
    key = str(Path(root).resolve())
    with _CACHE_LOCK:
        hit = _META_CACHE.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    doc = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                doc = raw
        except (OSError, json.JSONDecodeError):
            doc = {}
    with _CACHE_LOCK:
        _META_CACHE[key] = (sig, doc)
    return doc


def _meta_get(root: Path, key: str, sig) -> dict | list | None:
    doc = _meta_read(root)
    entry = doc.get(key)
    if not isinstance(entry, dict):
        return None
    try:
        stored = entry.get("sig")
        if stored is not None and tuple(tuple(x) if isinstance(x, list) else x for x in stored) ==                 tuple(tuple(x) if isinstance(x, list) else x for x in sig):
            return entry.get("value")
    except TypeError:
        return None
    return None


def _meta_set(root: Path, key: str, sig, value) -> None:
    root = Path(root)
    path = _meta_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    sig_json = [list(x) if isinstance(x, tuple) else x for x in sig]
    with file_lock(path):
        doc = {}
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    doc = raw
            except (OSError, json.JSONDecodeError):
                doc = {}
        doc = dict(doc)
        doc[key] = {"sig": sig_json, "value": value}
        atomic_write_text(path, json.dumps(doc, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")
        new_sig = _stat_sig(path)
        with _CACHE_LOCK:
            _META_CACHE[str(root.resolve())] = (new_sig, doc)


class Data:
    def __init__(self, root: Path | None = None, *, overview_read: bool = False):
        self.root = root or data_root()
        self.cfg = load_yaml(self.root / MARKER, {}) or {}
        if (self.root / "ledger" / ".committed-session.json").exists():
            from .service import recover_session
            if overview_read:
                # A writer holds the session lock until projection publication.
                # Only overview can read the last complete snapshot while busy.
                from .service import _project_commit
                try:
                    with file_lock(self.p("ledger", "sessions.sessionlock"), blocking=False):
                        _project_commit(self, self.p("ledger", ".committed-session.json"))
                except LockBusy:
                    pass
            else:
                recover_session(self)

    # 路径
    def p(self, *parts) -> Path:
        return _guard(self.root.joinpath(*parts), root=self.root)

    @property
    def attempts_path(self):
        return self.p("ledger", "attempts.jsonl")

    @property
    def errors_path(self):
        return self.p("ledger", "errors.jsonl")

    # 学科包
    def packs(self) -> list:
        d = self.p("packs")
        return sorted(x.name for x in d.iterdir() if (x / "pack.yaml").exists()) if d.exists() else []

    def pack(self, name: str) -> dict:
        path = self.p("packs", name, "pack.yaml")
        key = (str(self.root.resolve()), name)
        sig = _stat_sig(path)
        with _CACHE_LOCK:
            hit = _PACK_CACHE.get(key)
            if hit and hit[0] == sig and sig is not None:
                return dict(hit[1])
        if sig is not None:
            disk = _meta_get(self.root, "pack:" + name, (sig,))
            if isinstance(disk, dict):
                with _CACHE_LOCK:
                    _PACK_CACHE[key] = (sig, dict(disk))
                return dict(disk)
        info = load_yaml(path)
        if info is None:
            raise LFError(f"没有学科包 {name}；现有：{', '.join(self.packs()) or '无'}")
        with _CACHE_LOCK:
            _PACK_CACHE[key] = (sig, dict(info))
        if sig is not None:
            try:
                _meta_set(self.root, "pack:" + name, (sig,), dict(info))
            except OSError:
                pass
        return info

    def concept_map(self, pack: str) -> list:
        """展开 map.yaml：[{id, name, chapter, chapter_name, prereq, weight}]。"""
        mp = self.p("packs", pack, "map.yaml")
        bpp = self.p("packs", pack, "blueprint.yaml")
        key = (str(self.root.resolve()), pack)
        sig = (_stat_sig(mp), _stat_sig(bpp))
        with _CACHE_LOCK:
            hit = _MAP_CACHE.get(key)
            if hit and hit[0] == sig:
                return [dict(c) for c in hit[1]]
        if all(x is not None for x in sig):
            disk = _meta_get(self.root, "map:" + pack, (sig[0], sig[1]))
            if isinstance(disk, list):
                with _CACHE_LOCK:
                    _MAP_CACHE[key] = (sig, [dict(c) for c in disk])
                return [dict(c) for c in disk]
        m = load_yaml(mp, {}) or {}
        bp = load_yaml(bpp, {}) or {}
        weights = bp.get("weights", {}) or {}
        out = []
        for ch in m.get("chapters", []):
            for c in ch.get("concepts", []):
                tier = c.get("tier", "core")
                if tier not in ("core", "exam_only", "lookup"):
                    tier = "core"
                out.append({"id": c["id"], "name": c["name"], "chapter": ch["id"], "chapter_name": ch["name"],
                            "prereq": c.get("prereq", []), "weight": weights.get(c["id"], 0.0),
                            "tier": tier, "lookup_note": c.get("lookup_note", ""), "pack": pack})
        total = sum(c["weight"] for c in out)
        for c in out:
            c["weight"] = c["weight"] / total if total else 1 / max(len(out), 1)
        with _CACHE_LOCK:
            _MAP_CACHE[key] = (sig, [dict(c) for c in out])
        if all(x is not None for x in sig):
            try:
                _meta_set(self.root, "map:" + pack, (sig[0], sig[1]), [dict(c) for c in out])
            except OSError:
                pass
        return out

    # 题库
    def bank(self) -> dict:
        d = self.p("bank")
        files = sorted(d.glob("*.jsonl")) if d.exists() else []
        key = str(self.root.resolve())
        sig = _dir_sig(files)
        with _CACHE_LOCK:
            hit = _BANK_CACHE.get(key)
            if hit and hit[0] == sig:
                return dict(hit[1])
        disk = _bank_disk_get(self.root, sig)
        if disk:
            with _CACHE_LOCK:
                _BANK_CACHE[key] = (sig, disk)
            return dict(disk)
        qs = {}
        for f in files:
            for q in read_jsonl(f):
                q["_file"] = f.name
                qs[q["id"]] = q
        with _CACHE_LOCK:
            _BANK_CACHE[key] = (sig, qs)
        _bank_disk_set(self.root, sig, qs)
        return qs

    def question(self, qid: str) -> dict:
        q = self.bank().get(qid)
        if not q:
            raise LFError(f"题库里没有 {qid}")
        return q

    def pack_of(self, q: dict) -> str:
        return q.get("pack") or q["id"].split("-")[0]

    def resolve(self, q: dict, rel: str) -> Path:
        return self.p("packs", self.pack_of(q), rel)

    def add_question(self, q: dict) -> dict:
        pack = q.get("pack") or (q.get("concept") or ["?"])[0].split(".")[0]
        if pack not in self.packs():
            raise LFError(f"题目的学科包 {pack} 不存在（由 pack 字段或第一个 concept 的前缀决定）")
        source = q.get("source", "gen")
        if source not in ("real", "gen", "seed"):
            raise LFError("source 只能是 real / gen / seed")
        for k in ("concept", "type", "stem"):
            if not q.get(k):
                raise LFError(f"题目缺少字段 {k}")
        known = {c["id"] for c in self.concept_map(pack)}
        unknown = [c for c in q["concept"] if c not in known]
        if unknown:
            raise LFError(f"知识点不在能力地图里：{unknown}（先在 packs/{pack}/map.yaml 里加上）")
        bank = self.bank()
        if not q.get("id"):
            prefix = f"{pack}-{source}-"
            nums = [int(i[len(prefix):]) for i in bank if i.startswith(prefix) and i[len(prefix):].isdigit()]
            q["id"] = f"{prefix}{max(nums, default=0) + 1:04d}"
        elif q["id"] in bank:
            raise LFError(f"题号 {q['id']} 已存在")
        q.setdefault("source", source)
        q.setdefault("created", now().strftime("%Y-%m-%d"))
        q.pop("_file", None)
        # 红线：含 verify 或 SQL 的题，落盘前必须先通过确定性验算；验算失败拒绝入库，不留脏记录。
        from . import grade as grading
        probe = dict(q)
        probe.setdefault("pack", pack)
        v = grading.verify(self, probe)
        if v["ok"] is False:
            raise LFError(f"{q['id']} 验算未通过，拒绝入库：{v['reason']}")
        append_jsonl(self.p("bank", f"{pack}.{source}.jsonl"), q)
        return q

    # 记录
    def attempts(self) -> list:
        """Raw attempt history, including superseded review verdicts."""
        return read_jsonl(self.attempts_path)

    def current_attempts(self) -> list:
        """Effective graded conclusions; revoked/unknown reviews are excluded."""
        from .submissions31 import effective_attempts
        return effective_attempts(self)

    def errors(self) -> list:
        return read_jsonl(self.errors_path)

    def open_errors(self) -> dict:
        """Raw error-event projection retained for compatibility and audit."""
        state: dict = {}
        for e in self.errors():
            if e.get("event") == "fix" or e.get("fixed") is True:
                state.pop(e["q"], None)
            else:
                state[e["q"]] = e
        return state

    def current_errors(self) -> dict:
        from .submissions31 import effective_errors
        return effective_errors(self)
