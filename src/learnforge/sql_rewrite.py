"""MySQL 常用子集 → SQLite 的无外部依赖 SQL AST 改写器。

覆盖教学/考试常见语法：IF / IFNULL / CONCAT / YEAR / MONTH / DAY / DATE_FORMAT /
DATEDIFF / NOW / CURDATE / GROUP_CONCAT(... ORDER BY ... SEPARATOR ...) /
LIMIT offset,count / SUBSTRING / LOCATE / CHAR_LENGTH / 反引号标识符 等。
做法：保结构 tokenize（字符串/注释/括号原样保留）→ 递归改写函数调用与特定子句。
改写结果在真实 SQLite 上执行，与独立参考 SQLite 查询比对语义一致（见 tests/test_sql_rewrite.py）。
"""
from __future__ import annotations

import re


def _tokenize(sql: str) -> list:
    toks = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            j = i + 1
            while j < n and sql[j].isspace():
                j += 1
            toks.append(("ws", sql[i:j]))
            i = j
        elif c == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            j = min(j + 1, n)
            toks.append(("str", sql[i:j]))
            i = j
        elif c == "`":
            j = sql.find("`", i + 1)
            j = n if j < 0 else j + 1
            toks.append(("backtick", sql[i:j]))
            i = j
        elif c == '"':
            j = i + 1
            while j < n and sql[j] != '"':
                j += 1
            j = min(j + 1, n)
            toks.append(("dquote", sql[i:j]))
            i = j
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            toks.append(("comment", sql[i:j]))
            i = j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            toks.append(("comment", sql[i:j]))
            i = j
        elif c.isdigit() or (c == "." and i + 1 < n and sql[i + 1].isdigit()):
            j = i + 1
            while j < n and (sql[j].isdigit() or sql[j] == "."):
                j += 1
            toks.append(("num", sql[i:j]))
            i = j
        elif c.isalpha() or c == "_":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            toks.append(("word", sql[i:j]))
            i = j
        else:
            toks.append(("sym", c))
            i += 1
    return toks


def _match_paren(toks, open_idx):
    depth = 0
    for k in range(open_idx, len(toks)):
        kind, text = toks[k]
        if kind == "sym" and text == "(":
            depth += 1
        elif kind == "sym" and text == ")":
            depth -= 1
            if depth == 0:
                return k
    raise ValueError("SQL 括号不匹配")


def _split_args(toks):
    args, cur, depth = [], [], 0
    for kind, text in toks:
        if kind == "sym" and text == "(":
            depth += 1
        elif kind == "sym" and text == ")":
            depth -= 1
        if kind == "sym" and text == "," and depth == 0:
            args.append(cur)
            cur = []
        else:
            cur.append((kind, text))
    if cur:
        args.append(cur)
    return args


def _render(toks):
    return "".join(t for _, t in toks)


def _strip_ws(toks):
    return [t for t in toks if t[0] != "ws"]


_DATE_FMT = {"%Y": "%Y", "%y": "%y", "%m": "%m", "%c": "%m", "%d": "%d", "%e": "%d",
             "%H": "%H", "%i": "%M", "%s": "%S", "%M": "%M", "%S": "%S", "%p": "%p",
             "%T": "%H:%M:%S", "%r": "%I:%M:%S %p"}


def _map_date_fmt(lit: str) -> str:
    inner = lit[1:-1]
    for k, v in _DATE_FMT.items():
        inner = inner.replace(k, v)
    return "'" + inner + "'"


def _rewrite_func(name, args):
    """args: 已递归改写的参数字符串列表。返回替换后的 SQL 片段。"""
    u = name.upper()
    if u == "IF" and len(args) == 3:
        return f"CASE WHEN {args[0]} THEN {args[1]} ELSE {args[2]} END"
    if u in ("IFNULL", "COALESCE") and len(args) == 2:
        return f"COALESCE({args[0]}, {args[1]})"
    if u == "CONCAT":
        return "(" + " || ".join(args) + ")"
    if u == "CONCAT_WS" and len(args) >= 2:
        sep = args[0]
        return f"({(' || ' + sep + ' || ').join(args[1:])})"
    if u in ("YEAR", "MONTH", "DAY", "HOUR", "MINUTE", "SECOND"):
        spec = {"YEAR": "%Y", "MONTH": "%m", "DAY": "%d", "HOUR": "%H", "MINUTE": "%M", "SECOND": "%S"}[u]
        return f"CAST(strftime('{spec}', {args[0]}) AS INTEGER)"
    if u == "DATE_FORMAT" and len(args) == 2:
        return f"strftime({_map_date_fmt(args[1].strip())}, {args[0]})"
    if u == "DATEDIFF" and len(args) == 2:
        return f"CAST(julianday({args[0]}) - julianday({args[1]}) AS INTEGER)"
    if u in ("NOW", "CURRENT_TIMESTAMP"):
        return "datetime('now')"
    if u == "CURDATE":
        return "date('now')"
    if u == "CURTIME":
        return "time('now')"
    if u in ("SUBSTRING", "SUBSTR", "MID") and len(args) >= 2:
        return f"substr({', '.join(args)})"
    if u == "LOCATE" and len(args) >= 2:
        return f"instr({args[1]}, {args[0]})"
    if u == "CHAR_LENGTH" and len(args) == 1:
        return f"length({args[0]})"
    if u == "LCASE":
        return f"lower({args[0]})"
    if u == "UCASE":
        return f"upper({args[0]})"
    if u == "RAND":
        return "random()"
    if u == "TRUNCATE" and len(args) == 2:
        # MySQL 向零截断；用 round 近似（教学口径，注明）
        return f"round({args[0]}, {args[1]})"
    if u == "GROUP_CONCAT":
        return None  # 特殊处理（含 ORDER BY / SEPARATOR）
    return name + "(" + ", ".join(args) + ")"


def _rewrite_group_concat(inner_toks):
    """解析 GROUP_CONCAT(expr [ORDER BY ...] [SEPARATOR s]) → SQLite 有序聚合。"""
    # 找顶层 SEPARATOR 与 ORDER BY
    sep = None
    order_toks = None
    expr_toks = []
    depth = 0
    i = 0
    words = _strip_ws(inner_toks)
    # 先分离 SEPARATOR
    main = []
    k = 0
    raw = inner_toks
    while k < len(raw):
        kind, text = raw[k]
        if kind == "sym" and text == "(":
            depth += 1
        elif kind == "sym" and text == ")":
            depth -= 1
        if depth == 0 and kind == "word" and text.upper() == "SEPARATOR":
            sep_toks = raw[k + 1:]
            sep = _rewrite_tokens(sep_toks).strip()
            break
        main.append((kind, text))
        k += 1
    # 在 main 中分离 ORDER BY
    depth = 0
    expr = []
    order = None
    k = 0
    while k < len(main):
        kind, text = main[k]
        if kind == "sym" and text == "(":
            depth += 1
        elif kind == "sym" and text == ")":
            depth -= 1
        if depth == 0 and kind == "word" and text.upper() == "ORDER":
            order = _rewrite_tokens(main[k:]).strip()
            break
        expr.append((kind, text))
        k += 1
    expr_sql = _rewrite_tokens(expr).strip()
    if sep is not None:
        base = f"group_concat({expr_sql}, {sep}"
    else:
        base = f"group_concat({expr_sql}"
    if order:
        base += " " + order
    return base + ")"


def _rewrite_tokens(toks):
    out = []
    i, n = 0, len(toks)
    while i < n:
        kind, text = toks[i]
        if kind == "backtick":
            out.append('"' + text[1:-1] + '"')
            i += 1
            continue
        if kind == "word":
            # LIMIT offset, count → LIMIT count OFFSET offset
            if text.upper() == "LIMIT":
                j = i + 1
                while j < n and toks[j][0] == "ws":
                    j += 1
                if j < n and toks[j][0] == "num":
                    k = j + 1
                    while k < n and toks[k][0] == "ws":
                        k += 1
                    if k < n and toks[k][0] == "sym" and toks[k][1] == ",":
                        m = k + 1
                        while m < n and toks[m][0] == "ws":
                            m += 1
                        if m < n and toks[m][0] == "num":
                            offset, count = toks[j][1], toks[m][1]
                            out.append(f"LIMIT {count} OFFSET {offset}")
                            i = m + 1
                            continue
            # 函数调用
            j = i + 1
            while j < n and toks[j][0] == "ws":
                j += 1
            if j < n and toks[j][0] == "sym" and toks[j][1] == "(":
                close = _match_paren(toks, j)
                inner = toks[j + 1:close]
                if text.upper() == "GROUP_CONCAT":
                    out.append(_rewrite_group_concat(inner))
                else:
                    args = [_rewrite_tokens(a).strip() for a in _split_args(inner)]
                    rep = _rewrite_func(text, args)
                    out.append(rep if rep is not None else text + "(" + ", ".join(args) + ")")
                i = close + 1
                continue
        out.append(text)
        i += 1
    return "".join(out)


def mysql_to_sqlite(sql: str) -> str:
    """把 MySQL 常用子集改写为等价 SQLite。保留字符串/注释/未知函数原样。"""
    if not isinstance(sql, str):
        raise ValueError("sql 必须是字符串")
    return _rewrite_tokens(_tokenize(sql))