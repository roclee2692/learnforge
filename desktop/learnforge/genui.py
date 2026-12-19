"""LearnForge v3 声明式 Generative UI 协议：服务端安全校验器。

渲染红线见 docs/V3_GENUI_FRONTEND_SPEC.md §5。本模块不执行任何 HTML/JS，
只接受白名单组件、严格字段与安全字符串；被拒绝的载荷只返回机器可读原因，
绝不回显原始恶意内容。前端渲染器与 /api/studio/genui/validate 共用同一份规则。
"""
from __future__ import annotations

import json
import re
from typing import Any

PROTOCOL_VERSION = "1.0"
MAX_COMPONENTS = 12
MAX_ENVELOPE_BYTES = 256 * 1024
MAX_COMPONENT_BYTES = 64 * 1024
MAX_DEPTH = 8
MAX_ARRAY = 500

COMPONENT_TYPES = {
    "text", "callout", "resourceList", "dataTable", "chart",
    "functionSimulator", "algorithmPlayer", "schemaDiagram", "sqlCompare",
    "quiz", "pronunciation", "chunkReview", "errorContrast", "observation",
    "diagnostics", "studyPlan", "flowchart",
}
SOURCE_TYPES = {"bank", "ai", "variant", "curated"}
VERIFICATION = {"verified_original", "summary_only", "unverifiable"}
QUIZ_KINDS = {"single", "multi", "judge", "fill", "multiFill", "match", "order",
              "short", "sql", "code", "steps"}

FORBIDDEN_KEYS = {
    "answer", "answers", "explain", "rubric", "reference", "solution", "holdout",
    "dataset_answer", "grading_key", "answer_key", "correct_answer", "explanation",
    "rubric_text", "holdout_content", "hidden_answer",
    "api_key", "apikey", "authorization", "password", "secret", "bearer_token",
}
FORBIDDEN_PATTERNS = [
    re.compile(r"<\s*/?\s*script", re.I),
    re.compile(r"<\s*/?\s*iframe", re.I),
    re.compile(r"<\s*/?\s*object", re.I),
    re.compile(r"<\s*/?\s*embed", re.I),
    re.compile(r"<\s*/?\s*svg", re.I),
    re.compile(r"<\s*/?\s*math", re.I),
    re.compile(r"<\s*img\b", re.I),
    re.compile(r"<\s*link\b", re.I),
    re.compile(r"<\s*style\b", re.I),
    re.compile(r"<\s*!doctype", re.I),
    re.compile(r"<!--"),
    re.compile(r"javascript\s*:", re.I),
    re.compile(r"vbscript\s*:", re.I),
    re.compile(r"data\s*:\s*text/html", re.I),
    re.compile(r"data\s*:\s*image/svg", re.I),
    re.compile(r"file\s*:", re.I),
    re.compile(r"\bsrcdoc\s*=", re.I),
    re.compile(r"\bformaction\s*=", re.I),
    re.compile(r"\bxlink:href\s*=", re.I),
    re.compile(r"\bon[a-z]{3,20}\s*=", re.I),
]
ID_RE = re.compile(r"^[a-zA-Z0-9._:-]{1,64}$")
URL_RE = re.compile(r"^https://[^\s<>'\"]+$", re.I)


class Rejected(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _depth(value: Any, level: int = 0) -> int:
    if level > MAX_DEPTH + 2:
        return level
    if isinstance(value, dict):
        return max([level] + [_depth(v, level + 1) for v in value.values()])
    if isinstance(value, list):
        return max([level] + [_depth(v, level + 1) for v in value])
    return level


def _scan(value: Any, path: str = "$") -> None:
    """递归拒绝可执行字符串、内联事件与泄密字段键。"""
    if isinstance(value, dict):
        for k, v in value.items():
            key = str(k)
            if key.strip().lower() in FORBIDDEN_KEYS:
                raise Rejected("forbidden_field", f"{path} 含禁止字段（答案/解析/评分细则/盲测内容不得下发）")
            _scan(v, f"{path}.{key}")
        return
    if isinstance(value, list):
        if len(value) > MAX_ARRAY:
            raise Rejected("payload_too_large", f"{path} 数组过长")
        for i, v in enumerate(value):
            _scan(v, f"{path}[{i}]")
        return
    if isinstance(value, str):
        if len(value) > 8000:
            raise Rejected("payload_too_large", f"{path} 文本过长")
        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", value):
            raise Rejected("unsafe_content", f"{path} 含控制字符")
        for pat in FORBIDDEN_PATTERNS:
            if pat.search(value):
                raise Rejected("unsafe_content", f"{path} 含可执行或危险的 HTML/脚本/协议片段")
        return
    if isinstance(value, (int, float, bool)) or value is None:
        return
    raise Rejected("invalid_type", f"{path} 含不允许的值类型")


def _obj(value: Any, path: str) -> dict:
    if not isinstance(value, dict):
        raise Rejected("invalid_type", f"{path} 必须是对象")
    return value


def _arr(value: Any, path: str, *, max_len: int = 50, min_len: int = 0) -> list:
    if not isinstance(value, list):
        raise Rejected("invalid_type", f"{path} 必须是数组")
    if not min_len <= len(value) <= max_len:
        raise Rejected("invalid_length", f"{path} 数组长度必须在 {min_len}..{max_len}")
    return value


def _str(value: Any, path: str, *, max_len: int = 8000, required: bool = True) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise Rejected("invalid_type", f"{path} 必须是字符串")
    if len(value) > max_len:
        raise Rejected("payload_too_large", f"{path} 超过 {max_len} 字符")
    return value


def _num(value: Any, path: str, *, required: bool = True) -> float | int | None:
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Rejected("invalid_type", f"{path} 必须是数字")
    if value != value or value in (float("inf"), float("-inf")):
        raise Rejected("invalid_type", f"{path} 必须是有限数字")
    return value


def _bool(value: Any, path: str, *, required: bool = True) -> bool | None:
    if value is None and not required:
        return None
    if not isinstance(value, bool):
        raise Rejected("invalid_type", f"{path} 必须是布尔值")
    return value


def _allowed(props: dict, allowed: set[str], path: str) -> None:
    extra = set(props) - allowed
    if extra:
        raise Rejected("unknown_prop", f"{path} 含未声明字段：{', '.join(sorted(extra))}")


def _req(props: dict, key: str, path: str, kind: str = "str", **kw) -> Any:
    required = kw.pop("required", True)
    if key not in props:
        if not required:
            return None
        raise Rejected("missing_prop", f"{path}.{key} 必填")
    fn = {"str": _str, "num": _num, "bool": _bool, "arr": _arr, "obj": _obj}[kind]
    return fn(props[key], f"{path}.{key}", **kw)


def _url(value: Any, path: str) -> str:
    s = _str(value, path, max_len=2048)
    assert s is not None
    if s.startswith("//") or s.startswith("data:") or s.startswith("javascript:") or s.startswith("file:"):
        raise Rejected("unsafe_url", f"{path} 只允许 https:// 或站内绝对路径")
    if not (URL_RE.match(s) or (s.startswith("/") and not s.startswith("//"))):
        raise Rejected("unsafe_url", f"{path} 只允许 https:// 或站内绝对路径")
    return s


def _validate_text(props: dict, path: str) -> None:
    _allowed(props, {"text"}, path)
    _req(props, "text", path, max_len=8000)


def _validate_callout(props: dict, path: str) -> None:
    _allowed(props, {"tone", "title", "text"}, path)
    if props.get("tone") not in {"info", "success", "warn", "danger"}:
        raise Rejected("invalid_enum", f"{path}.tone 非法")
    _req(props, "text", path)
    _req(props, "title", path, required=False, max_len=500)


def _validate_resource_list(props: dict, path: str) -> None:
    _allowed(props, {"title", "items"}, path)
    items = _arr(_req(props, "items", path, "arr", max_len=12, min_len=1), f"{path}.items")
    seen = set()
    for i, item in enumerate(items):
        ip = f"{path}.items[{i}]"
        item = _obj(item, ip)
        _allowed(item, {"id", "title", "url", "provider", "level", "reason", "verification",
                        "segments", "mediaType", "note", "popularityNote"}, ip)
        cid = _str(_req(item, "id", ip, max_len=64), f"{ip}.id")
        if not ID_RE.match(cid or ""):
            raise Rejected("invalid_id", f"{ip}.id 非法")
        if cid in seen:
            raise Rejected("duplicate_id", f"{ip}.id 重复")
        seen.add(cid)
        _req(item, "title", ip, max_len=500)
        _url(_req(item, "url", ip), f"{ip}.url")
        _req(item, "provider", ip, max_len=500)
        if item.get("level") not in {"入门", "进阶", "冲刺", "通用"}:
            raise Rejected("invalid_enum", f"{ip}.level 非法")
        _req(item, "reason", ip)
        if item.get("verification") not in VERIFICATION:
            raise Rejected("invalid_enum", f"{ip}.verification 非法")
        if "mediaType" in item and item["mediaType"] not in {"course", "docs", "video", "audio", "practice", "paper", "book", "animation"}:
            raise Rejected("invalid_enum", f"{ip}.mediaType 非法")
        if "segments" in item:
            for j, seg in enumerate(_arr(item["segments"], f"{ip}.segments", max_len=8)):
                sp = f"{ip}.segments[{j}]"
                seg = _obj(seg, sp)
                _allowed(seg, {"label", "at"}, sp)
                _req(seg, "label", sp, max_len=500)
                _req(seg, "at", sp, max_len=32)


def _validate_data_table(props: dict, path: str) -> None:
    _allowed(props, {"caption", "columns", "rows", "highlightRow", "sortable", "filterable"}, path)
    cols = _arr(_req(props, "columns", path, "arr", max_len=12, min_len=1), f"{path}.columns")
    keys = set()
    for i, col in enumerate(cols):
        cp = f"{path}.columns[{i}]"
        col = _obj(col, cp)
        _allowed(col, {"key", "label", "type"}, cp)
        key = _str(_req(col, "key", cp, max_len=64), f"{cp}.key")
        if not ID_RE.match(key or ""):
            raise Rejected("invalid_id", f"{cp}.key 非法")
        if key in keys:
            raise Rejected("duplicate_id", f"{cp}.key 重复")
        keys.add(key)
        _req(col, "label", cp, max_len=500)
        if "type" in col and col["type"] not in {"text", "number", "muted", "code"}:
            raise Rejected("invalid_enum", f"{cp}.type 非法")
    rows = _arr(_req(props, "rows", path, "arr", max_len=500), f"{path}.rows")
    for i, row in enumerate(rows):
        rp = f"{path}.rows[{i}]"
        row = _obj(row, rp)
        if set(row) - keys:
            raise Rejected("unknown_prop", f"{rp} 含未声明列")
    if "highlightRow" in props:
        hr = _num(props["highlightRow"], f"{path}.highlightRow")
        if int(hr) != hr or hr < 0:
            raise Rejected("invalid_value", f"{path}.highlightRow 必须是非负整数")


def _validate_series(series: list, path: str) -> None:
    for i, s in enumerate(series):
        sp = f"{path}[{i}]"
        s = _obj(s, sp)
        _allowed(s, {"name", "points"}, sp)
        _req(s, "name", sp, max_len=500)
        pts = _arr(_req(s, "points", sp, "arr", max_len=200, min_len=1), f"{sp}.points")
        for j, v in enumerate(pts):
            _num(v, f"{sp}.points[{j}]")


def _validate_chart(props: dict, path: str) -> None:
    _allowed(props, {"kind", "title", "series", "xLabels", "xLabel", "yLabel", "annotations"}, path)
    if props.get("kind") not in {"line", "bar", "scatter"}:
        raise Rejected("invalid_enum", f"{path}.kind 非法")
    _validate_series(_arr(_req(props, "series", path, "arr", max_len=8, min_len=1), f"{path}.series"), f"{path}.series")
    if "xLabels" in props:
        for i, label in enumerate(_arr(props["xLabels"], f"{path}.xLabels", max_len=200)):
            _str(label, f"{path}.xLabels[{i}]", max_len=500)
    if "annotations" in props:
        for i, ann in enumerate(_arr(props["annotations"], f"{path}.annotations", max_len=16)):
            ap = f"{path}.annotations[{i}]"
            ann = _obj(ann, ap)
            _allowed(ann, {"text", "x", "y"}, ap)
            _req(ann, "text", ap, max_len=500)
            _num(ann.get("x", 0), f"{ap}.x", required=False)
            _num(ann.get("y", 0), f"{ap}.y", required=False)


def _validate_simulator(props: dict, path: str) -> None:
    _allowed(props, {"mode", "title", "params", "expression", "question"}, path)
    if props.get("mode") not in {"function", "normal", "binomial"}:
        raise Rejected("invalid_enum", f"{path}.mode 非法")
    if "expression" in props and props["expression"] not in {"quadratic", "cubic", "sine", "logistic"}:
        raise Rejected("invalid_enum", f"{path}.expression 非法")
    params = _arr(_req(props, "params", path, "arr", max_len=6, min_len=1), f"{path}.params")
    for i, p in enumerate(params):
        pp = f"{path}.params[{i}]"
        p = _obj(p, pp)
        _allowed(p, {"key", "label", "min", "max", "step", "value"}, pp)
        key = _str(_req(p, "key", pp, max_len=64), f"{pp}.key")
        if not ID_RE.match(key or ""):
            raise Rejected("invalid_id", f"{pp}.key 非法")
        _req(p, "label", pp, max_len=500)
        lo = _num(_req(p, "min", pp, "num"), f"{pp}.min")
        hi = _num(_req(p, "max", pp, "num"), f"{pp}.max")
        step = _num(_req(p, "step", pp, "num"), f"{pp}.step")
        val = _num(_req(p, "value", pp, "num"), f"{pp}.value")
        if step <= 0 or hi < lo or not (lo <= val <= hi):
            raise Rejected("invalid_value", f"{pp} 参数范围非法")


def _validate_algorithm(props: dict, path: str) -> None:
    _allowed(props, {"title", "subtitle", "steps", "initial"}, path)
    _req(props, "title", path, max_len=500)
    steps = _arr(_req(props, "steps", path, "arr", max_len=80, min_len=1), f"{path}.steps")
    for i, step in enumerate(steps):
        sp = f"{path}.steps[{i}]"
        step = _obj(step, sp)
        _allowed(step, {"title", "state", "note"}, sp)
        _req(step, "title", sp, max_len=500)
        for j, cell in enumerate(_arr(_req(step, "state", sp, "arr", max_len=40), f"{sp}.state")):
            _str(cell, f"{sp}.state[{j}]", max_len=120)
        _req(step, "note", sp, required=False)
    if "initial" in props:
        for i, cell in enumerate(_arr(props["initial"], f"{path}.initial", max_len=40)):
            _str(cell, f"{path}.initial[{i}]", max_len=120)


def _validate_schema_diagram(props: dict, path: str) -> None:
    _allowed(props, {"title", "tables", "relations", "focus"}, path)
    tables = _arr(_req(props, "tables", path, "arr", max_len=12, min_len=1), f"{path}.tables")
    names = set()
    for i, table in enumerate(tables):
        tp = f"{path}.tables[{i}]"
        table = _obj(table, tp)
        _allowed(table, {"name", "columns", "x", "y"}, tp)
        name = _str(_req(table, "name", tp, max_len=64), f"{tp}.name")
        if not ID_RE.match(name or ""):
            raise Rejected("invalid_id", f"{tp}.name 非法")
        names.add(name)
        _num(table.get("x", 0), f"{tp}.x", required=False)
        _num(table.get("y", 0), f"{tp}.y", required=False)
        cols = _arr(_req(table, "columns", tp, "arr", max_len=24, min_len=1), f"{tp}.columns")
        for j, col in enumerate(cols):
            cp = f"{tp}.columns[{j}]"
            col = _obj(col, cp)
            _allowed(col, {"name", "type", "pk", "fk"}, cp)
            _req(col, "name", cp, max_len=64)
            _req(col, "type", cp, max_len=500)
            _bool(col.get("pk", False), f"{cp}.pk", required=False)
            _bool(col.get("fk", False), f"{cp}.fk", required=False)
    for i, rel in enumerate(_arr(props.get("relations", []), f"{path}.relations", max_len=24)):
        rp = f"{path}.relations[{i}]"
        rel = _obj(rel, rp)
        _allowed(rel, {"from", "to", "label"}, rp)
        a = _str(_req(rel, "from", rp, max_len=64), f"{rp}.from")
        b = _str(_req(rel, "to", rp, max_len=64), f"{rp}.to")
        if a not in names or b not in names:
            raise Rejected("invalid_reference", f"{rp} 引用了不存在的关系表")
    if "focus" in props and props["focus"] not in names:
        raise Rejected("invalid_reference", f"{path}.focus 引用了不存在的关系表")


def _validate_sql_compare(props: dict, path: str) -> None:
    _allowed(props, {"title", "schema", "query", "columns", "before", "after", "note"}, path)
    _req(props, "query", path)
    cols = _arr(_req(props, "columns", path, "arr", max_len=12, min_len=1), f"{path}.columns")
    keys = set()
    for i, col in enumerate(cols):
        cp = f"{path}.columns[{i}]"
        col = _obj(col, cp)
        _allowed(col, {"key", "label", "type"}, cp)
        key = _req(col, "key", cp, max_len=64)
        if not ID_RE.match(str(key)):
            raise Rejected("invalid_id", f"{cp}.key 非法")
        keys.add(str(key))
        _req(col, "label", cp, max_len=500)
        if "type" in col and col["type"] not in {"text", "number", "muted", "code"}:
            raise Rejected("invalid_enum", f"{cp}.type 非法")
    for side in ("before", "after"):
        for i, row in enumerate(_arr(_req(props, side, path, "arr", max_len=200), f"{path}.{side}")):
            row = _obj(row, f"{path}.{side}[{i}]")
            if set(row) - keys:
                raise Rejected("unknown_prop", f"{path}.{side}[{i}] 含未声明列")
    _req(props, "schema", path, required=False)
    _req(props, "note", path, required=False)


def _validate_quiz(props: dict, path: str) -> None:
    _allowed(props, {"kind", "bankId", "stem", "concept", "score", "options", "blanks",
                     "pairs", "items", "keys", "schema", "starter", "language", "steps", "hintCount"}, path)
    if props.get("kind") not in QUIZ_KINDS:
        raise Rejected("invalid_enum", f"{path}.kind 非法")
    _req(props, "stem", path)
    if "bankId" in props:
        bid = _req(props, "bankId", path, max_len=64)
        if not ID_RE.match(str(bid)):
            raise Rejected("invalid_id", f"{path}.bankId 非法")
    if "score" in props:
        s = _num(props["score"], f"{path}.score")
        if not 0 <= s <= 100:
            raise Rejected("invalid_value", f"{path}.score 超出范围")
    if "options" in props:
        for i, opt in enumerate(_arr(props["options"], f"{path}.options", max_len=12)):
            op = f"{path}.options[{i}]"
            opt = _obj(opt, op)
            _allowed(opt, {"key", "label"}, op)
            _req(opt, "key", op, max_len=2)
            _req(opt, "label", op)
    if "blanks" in props:
        for i, blank in enumerate(_arr(props["blanks"], f"{path}.blanks", max_len=12)):
            bp = f"{path}.blanks[{i}]"
            blank = _obj(blank, bp)
            _allowed(blank, {"id", "label", "placeholder"}, bp)
            bid = _req(blank, "id", bp, max_len=64)
            if not ID_RE.match(str(bid)):
                raise Rejected("invalid_id", f"{bp}.id 非法")
            _req(blank, "label", bp, required=False, max_len=500)
            _req(blank, "placeholder", bp, required=False, max_len=500)
    if "pairs" in props:
        for i, pair in enumerate(_arr(props["pairs"], f"{path}.pairs", max_len=12)):
            pp = f"{path}.pairs[{i}]"
            pair = _obj(pair, pp)
            _allowed(pair, {"left", "right"}, pp)
            _req(pair, "left", pp, max_len=500)
            _req(pair, "right", pp, max_len=500)
    for key in ("items", "keys", "steps"):
        if key in props:
            for i, v in enumerate(_arr(props[key], f"{path}.{key}", max_len=12)):
                _str(v, f"{path}.{key}[{i}]", max_len=8000)
    for key in ("concept",):
        if key in props:
            _req(props, key, path, max_len=500)
    for key in ("schema", "starter"):
        if key in props:
            _req(props, key, path)
    if "language" in props and props["language"] not in {"python", "shell"}:
        raise Rejected("invalid_enum", f"{path}.language 非法")
    if "hintCount" in props:
        hc = _num(props["hintCount"], f"{path}.hintCount")
        if int(hc) != hc or not 0 <= hc <= 20:
            raise Rejected("invalid_value", f"{path}.hintCount 超出范围")


def _validate_pronunciation(props: dict, path: str) -> None:
    _allowed(props, {"word", "ipa", "meaning", "example", "audioUrl", "speechText", "lang", "source", "note"}, path)
    _req(props, "word", path, max_len=500)
    _req(props, "meaning", path)
    if props.get("source") not in {"dictionary", "tts", "none"}:
        raise Rejected("invalid_enum", f"{path}.source 非法")
    if "audioUrl" in props:
        _url(props["audioUrl"], f"{path}.audioUrl")
    if "lang" in props and props["lang"] not in {"de-DE", "en-US", "en-GB", "zh-CN"}:
        raise Rejected("invalid_enum", f"{path}.lang 非法")
    for key in ("ipa", "speechText"):
        if key in props:
            _req(props, key, path, max_len=500)
    for key in ("example", "note"):
        if key in props:
            _req(props, key, path)


def _validate_chunk_review(props: dict, path: str) -> None:
    _allowed(props, {"pack", "chunk", "prompt"}, path)
    _req(props, "pack", path, max_len=64)
    _req(props, "chunk", path, "obj")
    _req(props, "prompt", path, required=False)


def _validate_error_contrast(props: dict, path: str) -> None:
    _allowed(props, {"title", "wrong", "right", "notes"}, path)
    _req(props, "wrong", path)
    _req(props, "right", path)
    _req(props, "title", path, required=False, max_len=500)
    if "notes" in props:
        for i, n in enumerate(_arr(props["notes"], f"{path}.notes", max_len=8)):
            _str(n, f"{path}.notes[{i}]", max_len=8000)


def _validate_observation(props: dict, path: str) -> None:
    _allowed(props, {"title", "prompt", "placeholder", "minChars"}, path)
    _req(props, "prompt", path)
    _req(props, "title", path, required=False, max_len=500)
    _req(props, "placeholder", path, required=False, max_len=500)
    if "minChars" in props:
        n = _num(props["minChars"], f"{path}.minChars")
        if int(n) != n or not 0 <= n <= 500:
            raise Rejected("invalid_value", f"{path}.minChars 超出范围")


def _validate_diagnostics(props: dict, path: str) -> None:
    _allowed(props, {"pack", "window"}, path)
    _req(props, "pack", path, max_len=64)
    if "window" in props:
        n = _num(props["window"], f"{path}.window")
        if int(n) != n or not 3 <= n <= 30:
            raise Rejected("invalid_value", f"{path}.window 超出范围")



def _validate_flowchart(props: dict, path: str) -> None:
    _allowed(props, {"title", "nodes", "edges", "focus"}, path)
    _req(props, "title", path, required=False, max_len=500)
    nodes = _arr(_req(props, "nodes", path, "arr", max_len=20, min_len=1), f"{path}.nodes")
    ids = set()
    for i, node in enumerate(nodes):
        np = f"{path}.nodes[{i}]"
        node = _obj(node, np)
        _allowed(node, {"id", "label", "x", "y", "kind"}, np)
        nid = _req(node, "id", np, max_len=64)
        if not ID_RE.match(str(nid)):
            raise Rejected("invalid_id", f"{np}.id 非法")
        ids.add(str(nid))
        _req(node, "label", np, max_len=500)
        _num(node.get("x", 0), f"{np}.x", required=False)
        _num(node.get("y", 0), f"{np}.y", required=False)
        if "kind" in node and node["kind"] not in {"start", "step", "decision", "end", "note"}:
            raise Rejected("invalid_enum", f"{np}.kind 非法")
    for i, edge in enumerate(_arr(props.get("edges", []), f"{path}.edges", max_len=40)):
        ep = f"{path}.edges[{i}]"
        edge = _obj(edge, ep)
        _allowed(edge, {"from", "to", "label"}, ep)
        a = _req(edge, "from", ep, max_len=64)
        b = _req(edge, "to", ep, max_len=64)
        if str(a) not in ids or str(b) not in ids:
            raise Rejected("invalid_reference", f"{ep} 引用了不存在的节点")
        _req(edge, "label", ep, required=False, max_len=500)
    if "focus" in props and str(props["focus"]) not in ids:
        raise Rejected("invalid_reference", f"{path}.focus 引用了不存在的节点")


def _validate_study_plan(props: dict, path: str) -> None:
    _allowed(props, {"title", "items"}, path)
    items = _arr(_req(props, "items", path, "arr", max_len=8, min_len=1), f"{path}.items")
    for i, item in enumerate(items):
        ip = f"{path}.items[{i}]"
        item = _obj(item, ip)
        _allowed(item, {"id", "title", "why", "minutes", "action"}, ip)
        cid = _req(item, "id", ip, max_len=64)
        if not ID_RE.match(str(cid)):
            raise Rejected("invalid_id", f"{ip}.id 非法")
        _req(item, "title", ip, max_len=500)
        _req(item, "why", ip)
        if "minutes" in item:
            n = _num(item["minutes"], f"{ip}.minutes")
            if int(n) != n or not 1 <= n <= 240:
                raise Rejected("invalid_value", f"{ip}.minutes 超出范围")
        if "action" in item and item["action"] not in {"simulator", "quiz", "resource", "diagnostics", "chunks"}:
            raise Rejected("invalid_enum", f"{ip}.action 非法")


VALIDATORS = {
    "text": _validate_text,
    "callout": _validate_callout,
    "resourceList": _validate_resource_list,
    "dataTable": _validate_data_table,
    "chart": _validate_chart,
    "functionSimulator": _validate_simulator,
    "algorithmPlayer": _validate_algorithm,
    "schemaDiagram": _validate_schema_diagram,
    "sqlCompare": _validate_sql_compare,
    "quiz": _validate_quiz,
    "pronunciation": _validate_pronunciation,
    "chunkReview": _validate_chunk_review,
    "errorContrast": _validate_error_contrast,
    "observation": _validate_observation,
    "diagnostics": _validate_diagnostics,
    "studyPlan": _validate_study_plan,
    "flowchart": _validate_flowchart,
}


def validate_component(component: Any, index: int = 0) -> dict:
    path = f"$.components[{index}]"
    comp = _obj(component, path)
    _allowed(comp, {"id", "type", "props", "meta"}, path)
    cid = comp.get("id")
    if not isinstance(cid, str) or not ID_RE.match(cid):
        raise Rejected("invalid_id", f"{path}.id 必须是 1..64 位安全标识")
    ctype = comp.get("type")
    if ctype not in COMPONENT_TYPES:
        raise Rejected("unknown_component", f"{path}.type 未注册：{str(ctype)[:40]}")
    props = _obj(comp.get("props"), f"{path}.props")
    _scan(props, f"{path}.props")
    if "meta" in comp:
        meta = _obj(comp["meta"], f"{path}.meta")
        _allowed(meta, {"pack", "source", "label"}, f"{path}.meta")
        if "source" in meta and meta["source"] not in SOURCE_TYPES:
            raise Rejected("invalid_enum", f"{path}.meta.source 非法")
        _req(meta, "pack", f"{path}.meta", required=False, max_len=64)
        _req(meta, "label", f"{path}.meta", required=False, max_len=500)
    VALIDATORS[str(ctype)](props, f"{path}.props")
    try:
        size = len(json.dumps(comp, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError) as e:
        raise Rejected("invalid_payload", f"{path} 无法序列化") from e
    if size > MAX_COMPONENT_BYTES:
        raise Rejected("payload_too_large", f"{path} 超过 {MAX_COMPONENT_BYTES} 字节")
    # 只回传清洗后的白名单字段，未知字段在上方已拒绝
    clean = {"id": cid, "type": ctype, "props": props}
    if "meta" in comp:
        clean["meta"] = comp["meta"]
    return clean


def validate_envelope(payload: Any) -> dict:
    """返回 {ok, version, components, rejected, issues}；永不在 issues 中回显原始载荷。"""
    issues: list[dict] = []
    rejected: list[dict] = []
    if not isinstance(payload, dict):
        return {"ok": False, "version": None, "components": [], "rejected": [],
                "issues": [{"code": "invalid_envelope", "path": "$", "message": "协议载荷必须是 JSON 对象"}]}
    if payload.get("version") != PROTOCOL_VERSION:
        return {"ok": False, "version": payload.get("version"), "components": [], "rejected": [],
                "issues": [{"code": "unsupported_version", "path": "$.version", "message": "仅支持协议版本 1.0"}]}
    if _depth(payload) > MAX_DEPTH:
        return {"ok": False, "version": PROTOCOL_VERSION, "components": [], "rejected": [],
                "issues": [{"code": "payload_too_deep", "path": "$", "message": "嵌套过深"}]}
    try:
        raw_len = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        raw_len = 0
    if raw_len > MAX_ENVELOPE_BYTES:
        return {"ok": False, "version": PROTOCOL_VERSION, "components": [], "rejected": [],
                "issues": [{"code": "payload_too_large", "path": "$", "message": "载荷超过 256 KiB"}]}
    comps = payload.get("components")
    if not isinstance(comps, list) or not 1 <= len(comps) <= MAX_COMPONENTS:
        return {"ok": False, "version": PROTOCOL_VERSION, "components": [], "rejected": [],
                "issues": [{"code": "invalid_components", "path": "$.components", "message": "components 必须是 1..12 个组件的数组"}]}
    clean = []
    seen = set()
    for i, comp in enumerate(comps):
        try:
            c = validate_component(comp, i)
            if c["id"] in seen:
                raise Rejected("duplicate_id", f"$.components[{i}].id 重复")
            seen.add(c["id"])
            clean.append(c)
        except Rejected as e:
            rejected.append({"id": str(comp.get("id", ""))[:64] if isinstance(comp, dict) else "",
                             "code": e.code, "message": e.message})
            issues.append({"code": e.code, "path": f"$.components[{i}]", "message": e.message})
    return {"ok": not rejected, "version": PROTOCOL_VERSION, "components": clean,
            "rejected": rejected, "issues": issues}
