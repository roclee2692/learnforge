"""SQL practice with isolated real execution, minimal counterexamples and recovery."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .store import LFError, append_jsonl, read_jsonl, stamp
from .verifiers import db_sql

REFERENCE = """SELECT l.learner, COALESCE(SUM(COALESCE(o.amount, 0)), 0) AS paid_total
FROM learners l LEFT JOIN orders o ON o.learner = l.learner AND o.state = 'paid'
GROUP BY l.learner"""


def setup(cases: dict, *, variant: bool = False) -> str:
    rows = list(cases["sql"]["orders"])
    learners = list(cases["sql"]["learners"])
    if variant:
        learners.append("d")
        rows.extend([["c", 7, "paid"], ["d", None, "void"], ["a", 1, "pending"]])
    def q(value):
        return "NULL" if value is None else "'" + str(value).replace("'", "''") + "'"
    values = ",\n".join(f"({q(learner)}, {q(amount) if amount is not None else 'NULL'}, {q(state)})"
                        for learner, amount, state in rows)
    return ("CREATE TABLE learners(learner TEXT PRIMARY KEY);\n"
            "CREATE TABLE orders(learner TEXT, amount REAL, state TEXT);\n"
            + "INSERT INTO learners VALUES " + ",".join(f"({q(x)})" for x in learners) + ";\n"
            + ("INSERT INTO orders VALUES " + values + ";\n" if values else ""))


def task(cases: dict) -> dict:
    return {"contract": "learnforge.sql-task.v1", "task": cases["sql"]["task"],
            "schema": {"learners": ["learner"], "orders": ["learner", "amount", "state"]},
            "rules": ["保留零订单学习者", "重复已付订单必须逐笔计入", "NULL 金额按零", "只计 paid"],
            "reference_visible": False}


def _readonly(sql: str):
    if not isinstance(sql, str) or not sql.strip() or len(sql.encode()) > 100_000:
        raise LFError("SQL 必须是 1..100000 字节的只读查询")
    parts = db_sql._split_statements(sql)
    if len(parts) != 1 or not re.match(r"^\s*(select|with)\b", parts[0], re.I):
        raise LFError("只允许一条 SELECT/WITH 只读查询；请在订正后重试")


def evaluate(data, cases: dict, given: str, request_id: str, instruction_budget: int = 200_000) -> dict:
    _readonly(given)
    if not isinstance(instruction_budget, int) or instruction_budget < 100:
        raise LFError("instruction_budget 必须是 >=100 的整数")
    for old in read_jsonl(data.p("ledger", "sql31.jsonl")):
        if old.get("request_id") == request_id:
            if old.get("given") != given:
                raise LFError("同一 SQL 提交编号对应不同内容")
            return {**old, "idempotent": True}
    original = setup(cases)
    changed = setup(cases, variant=True)
    first = db_sql.grade_sql(given, REFERENCE, [original, changed],
                             instruction_budget=instruction_budget)
    recovery = db_sql.run_sql("SELECT COUNT(*) FROM learners", original,
                              instruction_budget=instruction_budget)
    details = []
    timeout = False
    for row in first["details"]:
        reason = row.get("reason", "")
        is_timeout = "interrupt" in reason.lower()
        timeout = timeout or is_timeout
        details.append({**row, "status": "timeout" if is_timeout else ("ok" if row["ok"] else "mismatch")})
    result = {"contract": "learnforge.sql-attempt.v1", "request_id": request_id,
              "task": cases["sql"]["task"], "given": given, "correct": bool(first["correct"]),
              "status": "timeout" if timeout else ("correct" if first["correct"] else "needs_correction"),
              "details": details, "counterexample": None,
              "recovery": {"query_usable_after_timeout": "rows" in recovery,
                           "resource": "isolated in-memory SQLite; instruction budget"},
              "at": stamp()}
    if not first["correct"]:
        failed = next((d for d in details if not d["ok"]), details[0] if details else {})
        result["counterexample"] = {"dataset": failed.get("dataset"), "difference": failed.get("reason"),
                                    "next": "先根据这个最小失败条件订正，再换数据与题面独立验证"}
    append_jsonl(data.p("ledger", "sql31.jsonl"), result, idempotency_key="sql31:" + request_id)
    return result
