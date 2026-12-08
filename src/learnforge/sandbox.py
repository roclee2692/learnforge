"""受限实操沙箱（Python + Shell），注册为 `sandbox.check_python` / `sandbox.check_shell`。

双层防护：
1. AST 静态白名单：仅允许 math/statistics/collections/itertools/functools/re/json/
   fractions/decimal/heapq/bisect；拦截危险内建、双下划线属性链、str.format/f-string 反射。
2. OS 隔离：`-I -S -B` 空敏环境子进程、独立进程组、RLIMIT_CPU/FSIZE/AS、RSS 看门狗、
   输出硬截断、临时工作目录、路径穿越/绝对路径/holdout 拒绝；Shell 全程结构化管道，禁用 shell 模式。

返回键（与 docs/V2_CONTRACTS.md 一致）：
correct / ok / passed_cases / total_cases / results / stdout / stderr / duration_ms /
blocked_reason / error。
"""
from __future__ import annotations

import ast
import json
import os
import re
import resource
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ALLOWED_MODULES = {"math", "statistics", "collections", "itertools", "functools", "re",
                   "json", "fractions", "decimal", "heapq", "bisect"}
BLOCKED_NAMES = {
    "eval", "exec", "compile", "open", "__import__", "getattr", "setattr", "delattr",
    "globals", "locals", "vars", "breakpoint", "input", "help", "exit", "quit",
    "memoryview", "dir", "object", "type", "super", "classmethod", "staticmethod",
    "property", "__build_class__",
}
BLOCKED_ATTRS = {
    "format", "format_map", "mro", "subclasses", "globals", "locals", "builtins",
    "code", "func_globals", "gi_frame", "f_globals", "f_locals", "f_builtins",
    "cr_frame", "cr_globals", "tb_frame", "tb_next",
}
MAX_CODE_BYTES = 64 * 1024
MAX_CASES = 200
MAX_PAYLOAD_BYTES = 512 * 1024


class _StaticCheck(ast.NodeVisitor):
    def __init__(self):
        self.reason: str | None = None

    def fail(self, reason: str):
        if self.reason is None:
            self.reason = reason

    def visit_Import(self, node: ast.Import):
        for a in node.names:
            root = a.name.split(".")[0]
            if root not in ALLOWED_MODULES:
                return self.fail(f"禁止导入模块 {a.name}")
            if a.asname and a.asname.startswith("__"):
                return self.fail("禁止导入别名以 __ 开头")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        if node.level or not node.module:
            return self.fail("禁止相对导入")
        root = node.module.split(".")[0]
        if root not in ALLOWED_MODULES:
            return self.fail(f"禁止导入模块 {node.module}")
        for a in node.names:
            if a.name == "*":
                return self.fail("禁止星号导入")
            if a.name.startswith("__") or (a.asname and a.asname.startswith("__")):
                return self.fail("禁止导入双下划线名称")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name):
        if node.id.startswith("__"):
            return self.fail(f"禁止双下划线名称 {node.id}")
        if node.id in BLOCKED_NAMES:
            return self.fail(f"禁止调用/引用 {node.id}")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        attr = node.attr
        if attr.startswith("__") or attr.endswith("__"):
            return self.fail(f"禁止双下划线属性链 {attr}")
        if attr in BLOCKED_ATTRS:
            return self.fail(f"禁止属性 {attr}")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        f = node.func
        if isinstance(f, ast.Name) and f.id in BLOCKED_NAMES:
            return self.fail(f"禁止调用 {f.id}")
        if isinstance(f, ast.Attribute) and f.attr in BLOCKED_ATTRS:
            return self.fail(f"禁止调用 {f.attr}")
        self.generic_visit(node)

    def visit_JoinedStr(self, node: ast.JoinedStr):
        return self.fail("禁止 f-string（防止格式化反射逃逸）")

    def visit_ClassDef(self, node: ast.ClassDef):
        return self.fail("禁止定义类")

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        return self.fail("禁止异步函数")

    def visit_AsyncFor(self, node: ast.AsyncFor):
        return self.fail("禁止异步 for")

    def visit_AsyncWith(self, node: ast.AsyncWith):
        return self.fail("禁止异步 with")

    def visit_Await(self, node: ast.Await):
        return self.fail("禁止 await")

    def visit_With(self, node: ast.With):
        return self.fail("禁止 with 语句")

    def visit_Global(self, node: ast.Global):
        return self.fail("禁止 global")

    def visit_Nonlocal(self, node: ast.Nonlocal):
        return self.fail("禁止 nonlocal")

    def visit_Delete(self, node: ast.Delete):
        return self.fail("禁止 del")


def static_check(source: str, *, mode: str = "exec") -> str | None:
    try:
        tree = ast.parse(source, mode=mode)
    except SyntaxError as e:
        return f"语法错误：{e.msg}"
    visitor = _StaticCheck()
    visitor.visit(tree)
    return visitor.reason


# ---------------------------------------------------------------- 子进程运行器

_RUNNER = r'''
import builtins, json, sys, traceback, types

BLOCK = {"eval","exec","compile","open","__import__","getattr","setattr","delattr",
         "globals","locals","vars","breakpoint","input","help","exit","quit",
         "memoryview","dir","object","type","super","classmethod","staticmethod",
         "property","__build_class__"}
SAFE_BUILTINS = {k: v for k, v in vars(builtins).items()
                 if k not in BLOCK and not k.startswith("__")}
_ALLOWED = {"math","statistics","collections","itertools","functools","re","json",
            "fractions","decimal","heapq","bisect"}
_REAL_IMPORT = builtins.__import__
def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if level or root not in _ALLOWED:
        raise ImportError("sandbox 禁止导入 " + name)
    mod = _REAL_IMPORT(name, globals, locals, fromlist, level)
    # 模块代理：只暴露公开的非模块属性，阻断 collections.abc._sys 之类的内省链
    safe = {k: v for k, v in vars(mod).items()
            if not k.startswith("_") and not isinstance(v, types.ModuleType)}
    return types.SimpleNamespace(**safe)
SAFE_BUILTINS["__import__"] = _safe_import

def cmp(a, b, atol, rtol):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if a != a or b != b:
            return False
        return abs(a - b) <= max(atol, rtol * abs(b))
    if isinstance(a, dict) and isinstance(b, dict):
        return set(map(str, a)) == set(map(str, b)) and all(
            cmp(a[k], b[k], atol, rtol) for k in b)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(cmp(x, y, atol, rtol) for x, y in zip(a, b))
    return a == b

def main():
    payload = json.load(open(sys.argv[1], encoding="utf-8"))
    result = {"results": [], "error": None}
    g = {"__name__": "__sandbox__", "__builtins__": SAFE_BUILTINS}
    try:
        exec(compile(payload["code"], "<user>", "exec"), g)
    except BaseException as e:
        result["error"] = type(e).__name__ + ": " + str(e)
        json.dump(result, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
        return
    for idx, case in enumerate(payload["cases"]):
        atol = float(case.get("atol", 1e-9))
        rtol = float(case.get("rtol", 1e-9))
        item = {"index": idx, "passed": False, "expected": case.get("expected"),
                "actual": None, "error": None}
        try:
            if "fn" in case:
                name = case["fn"]
                if not isinstance(name, str) or name not in g or not callable(g[name]):
                    raise NameError("函数不存在或不可调用: %r" % (name,))
                args = json.loads(json.dumps(case.get("args", [])))
                kwargs = json.loads(json.dumps(case.get("kwargs", {})))
                actual = g[name](*args, **kwargs)
            elif "expr" in case:
                actual = eval(compile(case["expr"], "<expr>", "eval"), g)
            else:
                raise ValueError("测试用例必须含 fn 或 expr")
            item["actual"] = json.loads(json.dumps(actual, ensure_ascii=False, default=str))
            item["passed"] = bool(cmp(actual, case.get("expected"), atol, rtol))
        except BaseException as e:
            item["error"] = type(e).__name__ + ": " + str(e)
        result["results"].append(item)
    json.dump(result, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)

try:
    main()
except BaseException as e:
    try:
        json.dump({"results": [], "error": type(e).__name__ + ": " + str(e)},
                  open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
    except BaseException:
        pass
'''


def _result(*, correct=False, ok=False, passed=0, total=0, results=None, stdout="",
            stderr="", duration_ms=0.0, blocked_reason=None, error=None, **extra) -> dict:
    out = {"correct": bool(correct), "ok": bool(ok), "passed_cases": int(passed),
           "total_cases": int(total), "results": results or [], "stdout": stdout,
           "stderr": stderr, "duration_ms": round(float(duration_ms), 2),
           "blocked_reason": blocked_reason, "error": error}
    out.update(extra)
    return out


def _read_capped(path: Path, cap: int) -> tuple[str, bool]:
    try:
        raw = path.read_bytes()
    except OSError:
        return "", False
    truncated = len(raw) > cap
    return raw[:cap].decode("utf-8", errors="replace"), truncated


def _validate_cases(test_cases) -> tuple[list[dict], str | None]:
    if not isinstance(test_cases, list):
        return [], "test_cases 必须是列表"
    if len(test_cases) > MAX_CASES:
        return [], "测试用例过多"
    out = []
    for i, c in enumerate(test_cases):
        if not isinstance(c, dict):
            return [], f"第 {i} 个测试用例必须是对象"
        if "fn" not in c and "expr" not in c:
            return [], f"第 {i} 个测试用例缺少 fn 或 expr"
        if "fn" in c:
            fn = c.get("fn")
            if not isinstance(fn, str) or not fn.isidentifier() or fn.startswith("__"):
                return [], f"第 {i} 个测试用例函数名非法"
        if "expr" in c:
            if not isinstance(c["expr"], str):
                return [], f"第 {i} 个表达式必须是字符串"
            reason = static_check(c["expr"], mode="eval")
            if reason:
                return [], f"ast:第 {i} 个表达式被拦截：{reason}"
        for k in ("atol", "rtol"):
            if k in c and (not isinstance(c[k], (int, float)) or isinstance(c[k], bool) or c[k] < 0):
                return [], f"第 {i} 个测试用例 {k} 必须是非负数"
        out.append(c)
    return out, None


def _limit_child(timeout_s: float, max_mem_mb: int, max_output_bytes: int):
    def _apply():
        cpu = int(max(1, int(timeout_s) + 1))
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
        except (ValueError, OSError):
            pass
        fsize = max(8 * 1024 * 1024, max_output_bytes * 4)
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
        except (ValueError, OSError):
            pass
        mem = max(32, int(max_mem_mb)) * 1024 * 1024
        try:
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        except (ValueError, OSError):
            pass  # macOS 等内核不支持 RLIMIT_AS 时由外部内存看门狗兜底
        try:
            resource.setrlimit(resource.RLIMIT_NPROC, (16, 16))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except (ValueError, OSError):
            pass
    return _apply


def _rss_bytes(pid: int) -> int:
    proc_status = Path(f"/proc/{pid}/status")
    if proc_status.exists():
        try:
            for line in proc_status.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            return 0
        return 0
    try:
        out = subprocess.check_output(
            ["/bin/ps", "-o", "rss=", "-p", str(pid)],
            stderr=subprocess.DEVNULL, timeout=0.2, text=True,
        ).strip()
        return int(out) * 1024 if out else 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def run_python_check(code: str, test_cases: list, *, timeout_s: float = 2.0,
                     max_output_bytes: int = 8192, max_mem_mb: int = 128) -> dict:
    started = time.monotonic()
    if not isinstance(code, str):
        return _result(total=0, blocked_reason="code 必须是字符串", duration_ms=(time.monotonic() - started) * 1000)
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        return _result(blocked_reason="代码超过 64KB 上限", duration_ms=(time.monotonic() - started) * 1000)
    if not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or not (0 < timeout_s <= 10):
        return _result(blocked_reason="timeout_s 必须在 (0,10] 秒内")
    if not isinstance(max_output_bytes, int) or isinstance(max_output_bytes, bool) or max_output_bytes < 1:
        return _result(blocked_reason="max_output_bytes 必须是正整数")
    if not isinstance(max_mem_mb, int) or isinstance(max_mem_mb, bool) or max_mem_mb < 16:
        return _result(blocked_reason="max_mem_mb 必须 >=16")
    cases, err = _validate_cases(test_cases)
    if err:
        return _result(blocked_reason=err, duration_ms=(time.monotonic() - started) * 1000)
    reason = static_check(code)
    if reason:
        return _result(total=len(cases), blocked_reason=f"ast:{reason}",
                       duration_ms=(time.monotonic() - started) * 1000)
    payload = {"code": code, "cases": cases}
    raw_payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(raw_payload) > MAX_PAYLOAD_BYTES:
        return _result(total=len(cases), blocked_reason="测试载荷超过 512KB")

    with tempfile.TemporaryDirectory(prefix="lf-sbx-py-") as d:
        td = Path(d)
        pf, rf = td / "payload.json", td / "result.json"
        out_f, err_f = td / "stdout.txt", td / "stderr.txt"
        pf.write_bytes(raw_payload)
        env = {"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": "0", "PYTHONIOENCODING": "utf-8",
               "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C.UTF-8"}
        with out_f.open("wb") as so, err_f.open("wb") as se:
            try:
                p = subprocess.Popen(
                    [sys.executable, "-I", "-S", "-B", "-c", _RUNNER, str(pf), str(rf)],
                    stdin=subprocess.DEVNULL, stdout=so, stderr=se, cwd=str(td), env=env,
                    start_new_session=True,
                    preexec_fn=_limit_child(float(timeout_s), int(max_mem_mb), int(max_output_bytes)))
            except OSError as e:
                return _result(total=len(cases), error=str(e),
                               blocked_reason="spawn_failed",
                               duration_ms=(time.monotonic() - started) * 1000)
            blocked = None
            deadline = time.monotonic() + float(timeout_s)
            while True:
                if p.poll() is not None:
                    break
                if _rss_bytes(p.pid) > max_mem_mb * 1024 * 1024:
                    blocked = "memory_limit"
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    break
                if time.monotonic() > deadline:
                    blocked = "timeout"
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    break
                time.sleep(0.02)
            try:
                p.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                try:
                    p.kill()
                except OSError:
                    pass
                p.wait()

        stdout, out_trunc = _read_capped(out_f, max_output_bytes)
        stderr, err_trunc = _read_capped(err_f, max_output_bytes)
        duration = (time.monotonic() - started) * 1000
        if blocked:
            err_msg = "MemoryError: memory limit exceeded" if blocked == "memory_limit" else None
            return _result(total=len(cases), stdout=stdout, stderr=stderr, duration_ms=duration,
                           error=err_msg, blocked_reason=blocked, output_truncated=out_trunc or err_trunc)
        try:
            doc = json.loads(rf.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return _result(total=len(cases), stdout=stdout, stderr=stderr, duration_ms=duration,
                           error="sandbox_runner_no_result", blocked_reason="runner_crashed",
                           output_truncated=out_trunc or err_trunc)
        results = doc.get("results") or []
        passed = sum(1 for r in results if r.get("passed"))
        fatal = doc.get("error")
        mem = any(str(r.get("error", "")).startswith("MemoryError") for r in results)
        if str(fatal or "").startswith("MemoryError"):
            mem = True
        if mem:
            blocked = "memory_limit"
        return _result(correct=(len(cases) > 0 and passed == len(cases) and not fatal),
                       ok=(fatal is None and not blocked),
                       passed=passed, total=len(cases), results=results,
                       stdout=stdout, stderr=stderr, duration_ms=duration, error=fatal,
                       blocked_reason=blocked, output_truncated=out_trunc or err_trunc)


# ---------------------------------------------------------------- Shell 管道沙箱

_ALLOWED_COMMANDS = {
    "grep", "sort", "uniq", "cut", "tr", "head", "tail", "wc", "cat", "nl",
    "paste", "comm", "rev", "fold", "diff",
}
_BLOCKED_COMMANDS = {"sed", "awk", "find", "xargs", "python", "python3", "sh", "bash",
                     "zsh", "dash", "env", "perl", "ruby", "tee", "dd", "cp", "mv", "rm",
                     "ln", "chmod", "chown", "curl", "wget", "nc", "socat", "timeout",
                     "nice", "nohup", "base64", "od", "xxd", "split", "csplit", "install",
                     "mktemp", "touch", "mkdir", "rmdir", "unlink"}
_SHORT = {
    "grep": (set("iEcvneFwxoqlhs"), set("e")),
    "sort": (set("rntkufbghMV"), set("tk")),
    "uniq": (set("cduifsw"), set("fsw")),
    "cut": (set("dfcs"), set("dfc")),
    "tr": (set("sdc"), set()),
    "head": (set("nc"), set("nc")),
    "tail": (set("nc"), set("nc")),
    "wc": (set("lwcmL"), set()),
    "cat": (set("nbsETAv"), set()),
    "nl": (set("bnwsv"), set("bnwsv")),
    "paste": (set("ds"), set("ds")),
    "comm": (set("123"), set()),
    "rev": (set(), set()),
    "fold": (set("wbs"), set("w")),
    "diff": (set("uiwbBqscNa"), set()),
}
_LONG = {
    "grep": ({"--ignore-case", "--extended-regexp", "--count", "--invert-match", "--line-number",
              "--regexp", "--fixed-strings", "--word-regexp", "--line-regexp", "--only-matching",
              "--quiet", "--files-with-matches", "--no-filename", "--no-messages"}, {"--regexp"}),
    "sort": ({"--reverse", "--numeric-sort", "--field-separator", "--key", "--unique",
              "--ignore-case", "--ignore-leading-blanks", "--general-numeric-sort",
              "--human-numeric-sort", "--month-sort", "--version-sort"},
             {"--field-separator", "--key"}),
    "uniq": ({"--count", "--repeated", "--unique", "--ignore-case", "--skip-fields",
              "--skip-chars", "--check-chars"}, {"--skip-fields", "--skip-chars", "--check-chars"}),
    "cut": ({"--delimiter", "--fields", "--characters", "--only-delimited", "--complement",
             "--output-delimiter"}, {"--delimiter", "--fields", "--characters", "--output-delimiter"}),
    "tr": ({"--squeeze-repeats", "--delete", "--complement"}, set()),
    "head": ({"--lines", "--bytes"}, {"--lines", "--bytes"}),
    "tail": ({"--lines", "--bytes"}, {"--lines", "--bytes"}),
    "wc": ({"--lines", "--words", "--bytes", "--chars", "--max-line-length"}, set()),
    "cat": ({"--number", "--number-nonblank", "--squeeze-blank", "--show-ends", "--show-tabs",
             "--show-all", "--show-nonprinting"}, set()),
    "nl": ({"--body-numbering", "--number-separator", "--number-width", "--number-format",
            "--starting-line-number", "--no-renumber"}, {"--body-numbering", "--number-separator",
                                                          "--number-width", "--number-format",
                                                          "--starting-line-number"}),
    "paste": ({"--delimiters", "--serial"}, {"--delimiters"}),
    "comm": ({"--output-delimiter", "--total", "--check-order"}, {"--output-delimiter"}),
    "rev": (set(), set()),
    "fold": ({"--width", "--bytes", "--spaces"}, {"--width"}),
    "diff": ({"--unified", "--ignore-case", "--ignore-all-space", "--ignore-space-change",
              "--ignore-blank-lines", "--brief", "--report-identical-files", "--context",
              "--new-file", "--text"}, set()),
}
_DANGER_CHARS = set(";<>`$()&{}\n\r\x00")


def _bad_path_token(tok: str) -> bool:
    if tok == "-":
        return False
    if tok.startswith(("/", "~", "\\")):
        return True
    if ".." in tok.replace("\\", "/").split("/"):
        return True
    if "holdout" in tok.replace("\\", "/").lower():
        return True
    return False


def _validate_stage(argv: list[str]) -> str | None:
    if not argv:
        return "空命令"
    cmd = argv[0]
    if cmd in _BLOCKED_COMMANDS:
        return f"禁止命令 {cmd}"
    if cmd not in _ALLOWED_COMMANDS:
        return f"命令不在白名单：{cmd}"
    short_ok, short_arg = _SHORT[cmd]
    long_ok, long_arg = _LONG[cmd]
    args = argv[1:]
    i = 0
    while i < len(args):
        t = args[i]
        if t == "--":
            i += 1
            continue
        if t.startswith("--") and len(t) > 2:
            name = t.split("=", 1)[0]
            if name not in long_ok:
                return f"{cmd} 不允许选项 {name}"
            if name in long_arg and "=" not in t:
                i += 1
                if i >= len(args):
                    return f"{cmd} 选项 {name} 缺少参数"
            i += 1
            continue
        if t.startswith("-") and t != "-" and not re.fullmatch(r"-\d+(\.\d+)?", t):
            chars = t[1:]
            j = 0
            while j < len(chars):
                ch = chars[j]
                if ch not in short_ok:
                    return f"{cmd} 不允许选项 -{ch}"
                if ch in short_arg:
                    if j + 1 < len(chars):
                        j = len(chars)
                    else:
                        i += 1
                        if i >= len(args):
                            return f"{cmd} 选项 -{ch} 缺少参数"
                    break
                j += 1
            i += 1
            continue
        if _bad_path_token(t):
            return f"禁止路径/穿越：{t}"
        i += 1
    return None


def _split_pipeline(command: str) -> tuple[list[list[str]], str | None]:
    if not isinstance(command, str) or not command.strip():
        return [], "command 必须是非空字符串"
    for ch in _DANGER_CHARS:
        if ch in command:
            return [], f"禁止 shell 控制字符 {ch!r}"
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars="|")
        lex.whitespace_split = True
        lex.commenters = ""
        tokens = list(lex)
    except ValueError as e:
        return [], f"命令解析失败：{e}"
    stages: list[list[str]] = []
    cur: list[str] = []
    for tok in tokens:
        if tok == "|":
            if not cur:
                return [], "管道存在空阶段"
            stages.append(cur)
            cur = []
            continue
        if "|" in tok and tok.count("|") > 1:
            return [], f"禁止 || 或重复管道字符出现在参数中：{tok!r}"
        if any(c in tok for c in _DANGER_CHARS):
            return [], f"禁止 shell 控制字符出现在参数中：{tok!r}"
        cur.append(tok)
    if not cur:
        return [], "管道存在空阶段"
    stages.append(cur)
    if not stages:
        return [], "未解析出命令"
    for st in stages:
        reason = _validate_stage(st)
        if reason:
            return [], reason
    return stages, None


def _normalize_fixtures(fixture_files) -> tuple[dict[str, bytes], str | None]:
    if fixture_files is None:
        return {}, None
    items = []
    if isinstance(fixture_files, dict):
        items = [{"path": k, "content": v} for k, v in fixture_files.items()]
    elif isinstance(fixture_files, list):
        for i, f in enumerate(fixture_files):
            if not isinstance(f, dict) or not f.get("path"):
                return {}, f"第 {i} 个 fixture 必须是 {{path,content}}"
            items.append(f)
    else:
        return {}, "fixture_files 必须是 {path: content} 或列表"
    if len(items) > 100:
        return {}, "fixture 文件过多"
    out = {}
    total = 0
    for f in items:
        rel = str(f["path"]).replace("\\", "/")
        if rel.startswith("/") or ".." in Path(rel).parts or "holdout" in Path(rel).parts:
            return {}, f"fixture 路径非法：{rel}"
        content = f.get("content", "")
        raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        total += len(raw)
        if total > 1024 * 1024:
            return {}, "fixture 总大小超过 1MB"
        out[rel] = raw
    return out, None


def run_shell_check(command: str, fixture_files=None, expected_stdout: str = "", *,
                    timeout_s: float = 2.0, max_output_bytes: int = 8192,
                    strip: bool = True) -> dict:
    started = time.monotonic()
    if not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or not (0 < timeout_s <= 10):
        return _result(blocked_reason="timeout_s 必须在 (0,10] 秒内")
    if not isinstance(max_output_bytes, int) or isinstance(max_output_bytes, bool) or max_output_bytes < 1:
        return _result(blocked_reason="max_output_bytes 必须是正整数")
    stages, reason = _split_pipeline(command)
    if reason:
        return _result(blocked_reason=reason, duration_ms=(time.monotonic() - started) * 1000)
    fixtures, ferr = _normalize_fixtures(fixture_files)
    if ferr:
        return _result(blocked_reason=ferr, duration_ms=(time.monotonic() - started) * 1000)
    want = expected_stdout if isinstance(expected_stdout, str) else "\n".join(map(str, expected_stdout or []))
    with tempfile.TemporaryDirectory(prefix="lf-sbx-sh-") as d:
        td = Path(d)
        for rel, raw in fixtures.items():
            p = td / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw)
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}
        procs = []
        err_files = []
        out_path = td / ".stdout"
        try:
            prev = None
            for i, argv in enumerate(stages):
                if i == len(stages) - 1:
                    so = out_path.open("wb")
                else:
                    so = subprocess.PIPE
                se = (td / f".stderr.{i}").open("wb")
                err_files.append(se)
                try:
                    p = subprocess.Popen(
                        argv, cwd=str(td), env=env,
                        stdin=(prev.stdout if prev else subprocess.DEVNULL),
                        stdout=so, stderr=se, start_new_session=(i == 0),
                        preexec_fn=(_limit_child(float(timeout_s), 128, int(max_output_bytes))
                                    if i == 0 else None))
                except OSError as e:
                    try:
                        so.close()
                    except OSError:
                        pass
                    try:
                        se.close()
                    except OSError:
                        pass
                    return _result(total=1, stdout="", stderr=str(e),
                                   duration_ms=(time.monotonic() - started) * 1000,
                                   blocked_reason="spawn_failed", error=str(e))
                if prev is not None:
                    prev.stdout.close()
                procs.append(p)
                prev = p
                if i == len(stages) - 1:
                    so.close()
            blocked = None
            deadline = time.monotonic() + float(timeout_s)
            while True:
                if all(p.poll() is not None for p in procs):
                    break
                if _rss_bytes(procs[0].pid) > 128 * 1024 * 1024:
                    blocked = "memory_limit"
                    break
                if time.monotonic() > deadline:
                    blocked = "timeout"
                    break
                time.sleep(0.02)
            if blocked:
                try:
                    os.killpg(procs[0].pid, signal.SIGKILL)
                except OSError:
                    pass
            for p in procs:
                try:
                    p.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    try:
                        p.kill()
                    except OSError:
                        pass
                    p.wait()
        finally:
            for f in err_files:
                try:
                    f.close()
                except OSError:
                    pass
        stdout, out_trunc = _read_capped(out_path, max_output_bytes)
        stderr = ""
        trunc = out_trunc
        for i in range(len(stages)):
            s, t = _read_capped(td / f".stderr.{i}", max_output_bytes)
            stderr += s
            trunc = trunc or t
        if strip:
            got, want_cmp = stdout.strip(), want.strip()
        else:
            got, want_cmp = stdout, want
        duration = (time.monotonic() - started) * 1000
        if blocked:
            return _result(total=1, stdout=stdout, stderr=stderr, duration_ms=duration,
                           blocked_reason=blocked, output_truncated=trunc)
        passed = got == want_cmp
        return _result(correct=passed, ok=True, passed=1 if passed else 0, total=1,
                       results=[{"index": 0, "passed": passed, "expected": want_cmp,
                                 "actual": got, "error": None}],
                       stdout=stdout, stderr=stderr, duration_ms=duration,
                       output_truncated=trunc)