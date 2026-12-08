"""判分。客观题直接比对；计算题逐项比对，答案不唯一的项交给 check 函数；SQL 题实际执行；
简答、设计、代码题返回 auto=False，由模型按 rubric 打分后用 lf record --score 记录。
"""
from __future__ import annotations

import re
import unicodedata

from . import sandbox, verifiers
from .store import Data, LFError

OBJECTIVE = {"choice", "judge", "fill", "calc", "sql", "sandbox"}


def _n(s) -> str:
    s = unicodedata.normalize("NFKC", str(s)).strip().lower()
    return re.sub(r"[\s，,;；]+", "", s).rstrip("。.")


def _num_eq(a, b) -> bool:
    # Python 中 bool 是 int 的子类，必须隔离 True/False 与数值 1/0。
    if isinstance(a, bool) or isinstance(b, bool):
        return False
    try:
        fa, fb = float(a), float(b)
    except (TypeError, ValueError):
        return False
    if fa != fa or fb != fb:  # NaN
        return False
    return abs(fa - fb) <= max(0.01, 0.005 * abs(fb))


def _eq(given, ans) -> bool:
    if isinstance(ans, dict):
        if isinstance(given, str):
            import json
            try:
                given = json.loads(given)
            except (TypeError, ValueError):
                return False
        if not isinstance(given, dict):
            return False
        gmap = {str(k): v for k, v in given.items()}
        amap = {str(k): v for k, v in ans.items()}
        return set(gmap) == set(amap) and all(_eq(gmap[k], amap[k]) for k in amap)
    if isinstance(ans, list):
        if isinstance(given, str):
            given = [g for g in re.split(r"[,，、\s→]+|->", given) if g]
        return isinstance(given, list) and len(given) == len(ans) and all(_eq(g, a) for g, a in zip(given, ans))
    if isinstance(ans, bool):
        return _judge(given) == ans
    if isinstance(ans, (int, float)) and not isinstance(ans, bool):
        return _num_eq(given, ans)
    return _n(given) == _n(ans) or _num_eq(given, ans)


def _judge(x):
    t = _n(x)
    if t in ("对", "正确", "是", "能", "可以", "安全", "t", "true", "√", "✓", "yes", "y", "1"):
        return True
    if t in ("错", "错误", "否", "不能", "不可以", "不安全", "f", "false", "×", "✗", "no", "n", "0"):
        return False
    return None


def _letters(x) -> str:
    """选项规范化：只留 ASCII 字母 A~Z，去重排序。中文修饰语（“答案A”“选 A”）不影响判定。"""
    if isinstance(x, (list, tuple, set)):
        x = "".join(str(v) for v in x)
    return "".join(sorted({ch for ch in str(x).upper() if "A" <= ch <= "Z"}))


def grade(data: Data, q: dict, given) -> dict:
    t = q["type"]
    ans = q.get("answer")
    if t == "choice":
        g, a = _letters(given), _letters(ans)
        ok = bool(a) and g == a
        return {"auto": True, "correct": ok, "score": 1.0 if ok else 0.0,
                "feedback": "" if ok else f"正确答案 {ans}"}
    if t == "judge":
        want = _judge(ans) if isinstance(ans, str) else bool(ans)
        if want is None:
            raise LFError(f"{q.get('id', '?')} 的 answer 不是合法的判断题答案：{ans!r}")
        ok = _judge(given) == want
        return {"auto": True, "correct": ok, "score": 1.0 if ok else 0.0,
                "feedback": "" if ok else f"正确答案：{'对' if want else '错'}"}
    if t == "fill":
        blanks = ans if isinstance(ans, list) else [ans]
        if not blanks:
            raise LFError(f"{q.get('id', '?')} 的 answer 是空列表，无法判分")
        if isinstance(given, str):
            given = [g.strip() for g in re.split(r"[|｜]", given)] if len(blanks) > 1 else [given]
        if not isinstance(given, list):
            given = [given]
        hits = []
        for i, b in enumerate(blanks):
            alts = b if isinstance(b, list) else [b]
            hits.append(i < len(given) and any(_eq(given[i], a) for a in alts))
        score = sum(hits) / len(blanks)
        return {"auto": True, "correct": score == 1.0, "score": score,
                "feedback": "" if score == 1 else "错的空：" + "、".join(str(i + 1) for i, h in enumerate(hits) if not h)}
    if t == "calc":
        return _grade_calc(q, given)
    if t == "sandbox":
        return _grade_sandbox(q, given)
    if t == "sql":
        ds = [str(data.resolve(q, d)) for d in q.get("datasets", [])]
        if not ds:
            raise LFError(f"{q['id']} 没有配置 datasets")
        ref = ans["sql"] if isinstance(ans, dict) else ans
        try:
            r = verifiers.get("db.grade_sql")(given, ref, ds, q.get("check_tables"))
        except (ValueError, OSError) as e:
            raise LFError(f"SQL 判分无法进行：{e}") from e
        bad = [f"{d['dataset']}：{d['reason']}" for d in r["details"] if not d["ok"]]
        return {"auto": True, "correct": r["correct"], "score": 1.0 if r["correct"] else 0.0,
                "feedback": "；".join(bad)}
    return {"auto": False, "correct": None, "score": None,
            "feedback": "主观题：请按 rubric 打分，再用 lf record <qid> --score 记录",
            "rubric": q.get("rubric", []), "reference": ans}


def _grade_sandbox(q: dict, given) -> dict:
    spec = q.get("sandbox") or {}
    if not isinstance(spec, dict):
        raise LFError(f"{q.get('id', '?')} 的 sandbox 配置必须是对象")
    kind = spec.get("kind")
    if kind == "python":
        code = given.get("code") if isinstance(given, dict) else given
        if not isinstance(code, str):
            raise LFError("Python 沙箱题需要提交代码字符串或 {code} 对象")
        r = sandbox.run_python_check(
            code, spec.get("test_cases") or [],
            timeout_s=spec.get("timeout_s", 2.0),
            max_output_bytes=spec.get("max_output_bytes", 8192),
            max_mem_mb=spec.get("max_mem_mb", 128))
    elif kind == "shell":
        cmd = given.get("command") if isinstance(given, dict) else given
        if not isinstance(cmd, str):
            raise LFError("Shell 沙箱题需要提交命令字符串或 {command} 对象")
        r = sandbox.run_shell_check(
            cmd, spec.get("fixture_files") or {}, spec.get("expected_stdout", ""),
            timeout_s=spec.get("timeout_s", 2.0),
            max_output_bytes=spec.get("max_output_bytes", 8192),
            strip=spec.get("strip", True))
    else:
        raise LFError(f"未知沙箱类型：{kind!r}")
    score = (r["passed_cases"] / r["total_cases"]) if r.get("total_cases") else 0.0
    if r.get("blocked_reason"):
        feedback = f"沙箱拦截：{r['blocked_reason']}"
    elif r.get("error"):
        feedback = f"沙箱执行错误：{r['error']}"
    else:
        feedback = f"通过 {r.get('passed_cases', 0)}/{r.get('total_cases', 0)} 个用例"
    return {"auto": True, "correct": bool(r.get("correct")), "score": round(score, 3),
            "feedback": feedback, "sandbox": r}


def _grade_calc(q: dict, given) -> dict:
    ans = q.get("answer")
    checks = q.get("check", {})  # 字段 → {"fn":..., "args":...}，用于答案不唯一的字段
    if not isinstance(ans, dict):
        ok = _eq(given, ans)
        return {"auto": True, "correct": ok, "score": 1.0 if ok else 0.0, "feedback": "" if ok else f"答案 {ans}"}
    if not isinstance(given, dict):
        if len(ans) == 1:
            given = {next(iter(ans)): given}
        else:
            raise LFError(f"这道题要逐项作答，请按 JSON 给出这些键：{list(ans)}")
    wrong, notes = [], []
    for k, a in ans.items():
        if k not in given:
            wrong.append(k)
            continue
        if k in checks:
            spec = checks[k]
            r = verifiers.get(spec["fn"])(given[k], **spec.get("args", {}))
            if not r.get("correct"):
                wrong.append(k)
                notes.append(f"{k}：{r.get('reason', '')}")
        elif not _eq(given[k], a):
            wrong.append(k)
            notes.append(f"{k}：应为 {a}")
    score = 1 - len(wrong) / len(ans)
    return {"auto": True, "correct": not wrong, "score": round(score, 3), "wrong": wrong,
            "feedback": "；".join(notes)}


def _pick_field(res, field):
    """按字段路径取验算结果：支持 "dist.B"、"subnets.0.network" 这类点号嵌套路径。"""
    cur = res
    for part in str(field).split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            cur = cur[int(part)] if int(part) < len(cur) else None
        else:
            return None
    return cur


def verify(data: Data, q: dict) -> dict:
    """出题质检：用验算器重算答案，与题目里存的答案核对。"""
    if q["type"] == "sql":
        if "answer" not in q:
            return {"ok": False, "reason": "SQL 题缺少 answer 字段"}
        ref = q["answer"]["sql"] if isinstance(q["answer"], dict) else q["answer"]
        ds = [str(data.resolve(q, d)) for d in q.get("datasets", [])]
        if len(ds) < 2:
            return {"ok": False, "reason": "SQL 题至少要两个数据集"}
        try:
            r = verifiers.get("db.grade_sql")(ref, ref, ds, q.get("check_tables"))
        except ValueError as e:
            return {"ok": False, "reason": str(e)}
        except OSError as e:
            return {"ok": False, "reason": f"数据集文件读不到：{e}"}
        return {"ok": r["correct"],
                "reason": "参考答案在所有数据集上可执行" if r["correct"]
                else "；".join(f"{d['dataset']}：{d['reason']}" for d in r["details"] if not d["ok"])}
    spec = q.get("verify")
    if not spec and not q.get("check"):
        return {"ok": None, "reason": "没有验算配置（非计算题，或需要人工/双次作答核对）"}
    if "answer" not in q:
        return {"ok": False, "reason": "有验算配置但缺少 answer 字段"}
    ans = q["answer"] if isinstance(q["answer"], dict) else {"_": q["answer"]}
    checked, mism = set(), []
    specs = spec if isinstance(spec, list) else ([spec] if spec else [])
    for sp in specs:
        res = verifiers.get(sp["fn"])(**sp.get("args", {}))
        pick = sp.get("pick") or {k: k for k in ans if k in res}  # 答案字段 → 验算结果字段
        for k, field in pick.items():
            checked.add(k)
            if not _eq(ans[k], _pick_field(res, field)):
                mism.append(f"{k}: 题目答案 {ans[k]}，验算结果 {_pick_field(res, field)}")
    for k, sp in q.get("check", {}).items():
        checked.add(k)
        r = verifiers.get(sp["fn"])(ans[k], **sp.get("args", {}))
        if not r.get("correct"):
            mism.append(f"{k}: 参考答案没通过检查（{r.get('reason')}）")
    missing = [k for k in ans if k not in checked]
    if missing:
        mism.append(f"这些答案字段没有被验算覆盖：{missing}")
    return {"ok": not mism, "reason": "；".join(mism) or "答案与验算结果一致"}
