"""SQL 题判分：参考答案与作答在同一组数据集上实际执行，比对结果。

用 SQLite 内存库，每个数据集每次都从建表脚本重建，所以作答里写 DELETE/DROP 也不会弄脏数据。
一个数据集可能让错误写法碰巧通过，所以每道题至少配两个数据集：教材样例 + 专门构造的边界数据。
方言：考试和实验用 MySQL，这里用 SQLite 执行。标准 SQL（SELECT/JOIN/子查询/GROUP BY/EXISTS）
两边一致；MySQL 专有函数（YEAR()、IFNULL 以外的函数等）可能需要改写。
"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter
from pathlib import Path


def _norm(row):
    return tuple(round(v, 6) if isinstance(v, float) else v for v in row)


def _mask(sql: str) -> str:
    """把字符串字面量、引用标识符和注释的内容替换成空格（保留长度与换行）。

    切分语句、找顶层 ORDER BY 都在掩码后的文本上做，
    这样 'x;y'、'order by' 这类字面量和 -- order by 这类注释不会干扰解析。
    """
    out = list(sql)
    i, n = 0, len(sql)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        ch = sql[i]
        if ch in ("'", '"', "`"):
            j = i + 1
            while j < n:
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:  # 相邻两个引号是转义，不是结束
                        j += 2
                        continue
                    break
                j += 1
            blank(i, j + 1)
            i = j + 1
        elif ch == "[":  # [标识符] 写法
            j = sql.find("]", i + 1)
            j = n - 1 if j < 0 else j
            blank(i, j + 1)
            i = j + 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
        else:
            i += 1
    return "".join(out)


def _split_statements(sql: str) -> list:
    """按掩码后文本里顶层的 ';' 切分语句，返回原文切片；纯注释/空白段丢弃。"""
    masked = _mask(sql)
    stmts, start = [], 0
    for i, ch in enumerate(masked):
        if ch == ";":
            if masked[start:i].strip():
                stmts.append(sql[start:i])
            start = i + 1
    if masked[start:].strip():
        stmts.append(sql[start:])
    return stmts


def _has_top_order_by(sql: str) -> bool:
    depth = 0
    for m in re.finditer(r"\(|\)|\border\s+by\b", _mask(sql), re.I):
        tok = m.group(0)
        if tok == "(":
            depth += 1
        elif tok == ")":
            depth -= 1
        elif depth == 0:
            return True
    return False


_SQL_BUDGET = 5000  # 进度_handler 每 10000 条 VM 指令回调一次；上限约 5×10^7 条，防递归 CTE DoS


def _authorizer(action, arg1, arg2, dbname, source):
    """拒绝危险操作：ATTACH/DETACH（任意文件读写）、PRAGMA、虚拟表（可加载扩展）。"""
    deny = {sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA,
            sqlite3.SQLITE_CREATE_VTABLE, sqlite3.SQLITE_DROP_VTABLE}
    if action in deny:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _run(setup: str, sql: str, check_tables: list | None, instruction_budget: int | None = None):
    con = sqlite3.connect(":memory:")
    try:
        con.set_authorizer(_authorizer)
        steps = [0]

        budget = instruction_budget or _SQL_BUDGET

        def progress():
            steps[0] += 1
            return 1 if steps[0] > budget else 0
        con.set_progress_handler(progress, 10000)
        con.executescript(setup)
        cur = con.cursor()
        stmts = _split_statements(sql)
        rows = None
        for st in stmts:
            cur.execute(st)
            if cur.description:
                rows = [_norm(r) for r in cur.fetchall()]
                cols = len(cur.description)
        if check_tables:
            state = {}
            for t in check_tables:
                cur.execute(f"SELECT * FROM {t}")
                state[t] = Counter(_norm(r) for r in cur.fetchall())
            return {"state": state}
        if rows is None:
            return {"error": "语句没有返回结果集"}
        return {"rows": rows, "cols": cols}
    except sqlite3.Error as e:
        return {"error": str(e)}
    finally:
        con.close()


def _setup_text(dataset) -> str:
    if isinstance(dataset, str) and ("\n" in dataset or dataset.lstrip().upper().startswith("CREATE TABLE")):
        return dataset
    return Path(dataset).read_text(encoding="utf-8")


def run_sql(sql: str, dataset: str, limit: int = 30, instruction_budget: int | None = None) -> dict:
    """在某个数据集上执行一条查询，返回结果（用于讲解时“跑给你看”）。"""
    res = _run(_setup_text(dataset), sql, None, instruction_budget)
    if "rows" in res:
        res["rows"] = res["rows"][:limit]
    return res


def grade_sql(given: str, reference: str, datasets: list, check_tables: list | None = None,
              instruction_budget: int | None = None) -> dict:
    """在每个数据集上比对作答与参考答案。参考答案有外层 ORDER BY 时比较顺序，否则按多重集合比较。"""
    ordered = _has_top_order_by(reference)
    details = []
    for ds in datasets:
        setup = _setup_text(ds)
        ref = _run(setup, reference, check_tables, instruction_budget)
        got = _run(setup, given, check_tables, instruction_budget)
        name = Path(ds).stem
        if "error" in ref:
            raise ValueError(f"参考答案在 {name} 上执行失败：{ref['error']}")
        if "error" in got:
            details.append({"dataset": name, "ok": False, "reason": f"执行出错：{got['error']}"})
            continue
        if check_tables:
            ok = got["state"] == ref["state"]
            details.append({"dataset": name, "ok": ok, "reason": "" if ok else "执行后表中数据与参考答案不同"})
            continue
        if got["cols"] != ref["cols"]:
            details.append({"dataset": name, "ok": False,
                            "reason": f"列数不同：应为 {ref['cols']} 列，实际 {got['cols']} 列"})
            continue
        ok = got["rows"] == ref["rows"] if ordered else Counter(got["rows"]) == Counter(ref["rows"])
        reason = ""
        if not ok:
            missing = list((Counter(ref["rows"]) - Counter(got["rows"])).elements())[:5]
            extra = list((Counter(got["rows"]) - Counter(ref["rows"])).elements())[:5]
            if not missing and not extra:
                reason = "行相同但顺序不对"
            else:
                reason = f"少了 {missing}；多了 {extra}"
        details.append({"dataset": name, "ok": ok, "reason": reason})
    return {"correct": all(d["ok"] for d in details), "details": details}


REGISTRY = {"db.run_sql": run_sql, "db.grade_sql": grade_sql}
