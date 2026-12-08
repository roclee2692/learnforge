"""纯标准库受限 YAML 解析/发射回退（无 PyYAML 解释器可用）。

覆盖 LearnForge 数据文件用到的 YAML 子集：块映射/块序列、流式 {}/[]、
标量（null/bool/int/float/引号串/普通串）、注释。safe_load/safe_dump 与 PyYAML 同名接口。
非通用 YAML 实现；复杂锚点/多文档/标签不支持（数据文件不用）。
"""
from __future__ import annotations

import re


class YAMLError(Exception):
    pass


def _strip_comment(s):
    out = []
    quote = None
    i = 0
    while i < len(s):
        c = s[i]
        if quote:
            out.append(c)
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
            out.append(c)
        elif c == "#" and (i == 0 or s[i - 1] in " \t"):
            break
        else:
            out.append(c)
        i += 1
    return "".join(out).rstrip()


def _scalar(tok):
    t = tok.strip()
    if t == "" or t in ("null", "~", "Null", "NULL"):
        return None
    if t in ("true", "True", "TRUE", "yes", "Yes", "ON"):
        return True
    if t in ("false", "False", "FALSE", "no", "No", "OFF"):
        return False
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        inner = t[1:-1]
        if t[0] == "'":
            return inner.replace("''", "'")
        return inner.encode().decode("unicode_escape") if "\\" in inner else inner
    if re.fullmatch(r"[+-]?\d+", t):
        return int(t)
    if re.fullmatch(r"[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?", t) and any(c in t for c in ".eE"):
        return float(t)
    if t.startswith("{"):
        return _flow_map(t)
    if t.startswith("["):
        return _flow_seq(t)
    return t


def _split_flow(body):
    parts, depth, quote, cur = [], 0, None, []
    for c in body:
        if quote:
            cur.append(c)
            if c == quote:
                quote = None
            continue
        if c in "'\"":
            quote = c
            cur.append(c)
        elif c in "{[":
            depth += 1
            cur.append(c)
        elif c in "}]":
            depth -= 1
            cur.append(c)
        elif c == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def _flow_map(t):
    body = t.strip()[1:-1]
    out = {}
    for part in _split_flow(body):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        out[_scalar(k)] = _scalar(v)
    return out


def _flow_seq(t):
    body = t.strip()[1:-1]
    return [_scalar(p) for p in _split_flow(body)]


def _lines(text):
    raw = text.splitlines()
    out = []
    for ln in raw:
        s = _strip_comment(ln)
        if s.strip() == "" or s.strip() == "---":
            continue
        indent = len(s) - len(s.lstrip(" "))
        out.append((indent, s.strip()))
    return out


def _is_seq_item(body):
    return body.startswith("- ") or body == "-"


def _child_follows(lines, i, indent, *, seq_allowed_same=False):
    """子块是否紧随其后：普通映射必须缩进更深；YAML 允许块序列与父键同缩进。"""
    if i >= len(lines):
        return False
    ni, nb = lines[i]
    if ni > indent:
        return True
    return bool(seq_allowed_same and ni == indent and _is_seq_item(nb))


def _parse_block(lines, i, indent):
    if i >= len(lines):
        return None, i
    body = lines[i][1]
    if body.startswith("{") or body.startswith("["):
        return _scalar(body), i + 1
    if _is_seq_item(body):
        return _parse_seq(lines, i, indent)
    return _parse_map(lines, i, indent)


def _parse_seq(lines, i, indent):
    out = []
    while i < len(lines) and lines[i][0] == indent and (lines[i][1].startswith("- ") or lines[i][1] == "-"):
        body = lines[i][1][1:].strip()
        i += 1
        if body == "":
            if _child_follows(lines, i, indent, seq_allowed_same=True):
                val, i = _parse_block(lines, i, lines[i][0])
            else:
                val = None
            out.append(val)
        elif ":" in body and not body.startswith("{"):
            # 块映射作为序列项：首键在 "- " 后，后续键缩进对齐
            k, v = body.split(":", 1)
            item = {}
            if v.strip():
                item[_scalar(k)] = _scalar(v)
            else:
                if _child_follows(lines, i, indent, seq_allowed_same=True):
                    val, i = _parse_block(lines, i, lines[i][0])
                else:
                    val = None
                item[_scalar(k)] = val
            # 同层后续键（缩进 == indent+2 视为该 item 的键）
            while i < len(lines) and lines[i][0] == indent + 2 and not lines[i][1].startswith("- "):
                kk, vv = lines[i][1].split(":", 1)
                i += 1
                if vv.strip():
                    item[_scalar(kk)] = _scalar(vv)
                else:
                    key_indent = indent + 2
                    if _child_follows(lines, i, key_indent, seq_allowed_same=True):
                        val, i = _parse_block(lines, i, lines[i][0])
                    else:
                        val = None
                    item[_scalar(kk)] = val
            out.append(item)
        else:
            out.append(_scalar(body))
    return out, i


def _parse_map(lines, i, indent):
    out = {}
    while i < len(lines) and lines[i][0] == indent and not lines[i][1].startswith("- "):
        key, _, val = lines[i][1].partition(":")
        i += 1
        val = val.strip()
        if val:
            out[_scalar(key)] = _scalar(val)
        else:
            if _child_follows(lines, i, indent, seq_allowed_same=True):
                child, i = _parse_block(lines, i, lines[i][0])
                out[_scalar(key)] = child
            else:
                out[_scalar(key)] = None
    return out, i


def safe_load(text):
    if text is None:
        return None
    lines = _lines(text)
    if not lines:
        return None
    val, _ = _parse_block(lines, 0, lines[0][0])
    return val


def _dump_scalar(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    if s == "" or re.search(r"[:#{}\[\],&*?|>'\"%@`]", s) or s != s.strip() or s.lower() in ("null", "true", "false", "yes", "no"):
        return "'" + s.replace("'", "''") + "'"
    return s


def _dump_flow(obj):
    if isinstance(obj, dict):
        return "{" + ", ".join(f"{_dump_scalar(k)}: {_dump_flow(v)}" for k, v in obj.items()) + "}"
    if isinstance(obj, (list, tuple)):
        return "[" + ", ".join(_dump_flow(v) for v in obj) + "]"
    return _dump_scalar(obj)


def _dump_block(obj, indent, sort_keys):
    lines = []
    pad = " " * indent
    if isinstance(obj, dict):
        keys = sorted(obj) if sort_keys else list(obj)
        for k in keys:
            v = obj[k]
            if isinstance(v, dict) and v:
                lines.append(f"{pad}{_dump_scalar(k)}:")
                lines.extend(_dump_block(v, indent + 2, sort_keys))
            elif isinstance(v, (list, tuple)) and v:
                lines.append(f"{pad}{_dump_scalar(k)}:")
                ipad = " " * (indent + 2)
                for item in v:
                    if isinstance(item, dict):
                        inner = _dump_flow(item)
                        lines.append(f"{ipad}- {inner}")
                    else:
                        lines.append(f"{ipad}- {_dump_scalar(item)}")
            elif isinstance(v, dict):
                lines.append(f"{pad}{_dump_scalar(k)}: {{}}")
            elif isinstance(v, (list, tuple)):
                lines.append(f"{pad}{_dump_scalar(k)}: []")
            else:
                lines.append(f"{pad}{_dump_scalar(k)}: {_dump_scalar(v)}")
    return lines


def safe_dump(obj, allow_unicode=True, default_flow_style=False, sort_keys=True):
    if default_flow_style:
        return _dump_flow(obj) + "\n"
    if isinstance(obj, dict):
        return "\n".join(_dump_block(obj, 0, sort_keys)) + "\n"
    return _dump_flow(obj) + "\n"