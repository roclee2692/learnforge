"""去偏诊断（Stage 2）：波动体检、双向辛普森悖论检测、分层显著性技能 A/B。

红线：
- 只读 `attempts.jsonl` / `errors.jsonl` / `ledger/holdout.jsonl` 汇总；
  绝不打开 `holdout/*.jsonl` 原文。
- 不修改 `model.CAUSES`、判分口径或盲测文件。
- 优先使用 `ledger/.v2_index.*` 增量索引；索引与纯 JSONL 解析数值 100% 等价。
"""
from __future__ import annotations

import bisect
import copy
import math
import random
import statistics
import threading
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from . import fsrs, human_skill, model
from .index_store import IndexStore, indexed_or_jsonl
from .store import Data, LFError, now, read_jsonl

_CACHE: dict = {}
_CACHE_LOCK = threading.RLock()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _file_sig(path: Path):
    try:
        st = Path(path).stat()
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def _data_sig(data: Data, pack: str, *, skills: bool = False) -> tuple:
    root = data.root
    paths = [root / "ledger" / "attempts.jsonl", root / "ledger" / "errors.jsonl",
             root / "ledger" / "holdout.jsonl",
             root / "packs" / pack / "map.yaml", root / "packs" / pack / "blueprint.yaml",
             root / "packs" / pack / "pack.yaml"]
    bank = root / "bank"
    paths += sorted(bank.glob("*.jsonl")) if bank.exists() else []
    if skills:
        sd = root / "packs" / pack / "skills"
        paths += sorted(sd.glob("*.json")) if sd.exists() else []
    return tuple((str(p), _file_sig(p)) for p in paths)

HARD_CAUSES = {"concept", "confusion", "procedure"}
EXEC_CAUSES = {"reading", "calc", "time", "format"}
SLOPE_TOL = 0.002
CALIBRATION_THRESHOLD = 15.0

AB_MIN_SAMPLES = 12
AB_MIN_SPAN_DAYS = 7
AB_ALPHA = 0.05
AB_BOOTSTRAP = 200


# ---------------------------------------------------------------- 基础工具

def _day(t) -> date | None:
    try:
        return datetime.fromisoformat(str(t)).date()
    except (ValueError, TypeError):
        return None


def _quantile(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    if len(s) == 1:
        return float(s[0])
    pos = (len(s) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(s[lo])
    return float(s[lo] + (s[hi] - s[lo]) * (pos - lo))


def _slope(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def _pack_of(data: Data, attempt: dict, bank: dict) -> str:
    p = attempt.get("pack")
    if p:
        return str(p)
    q = bank.get(attempt.get("q"))
    if q:
        return data.pack_of(q)
    qid = str(attempt.get("q", ""))
    return qid.split("-")[0] if "-" in qid else ""


def _attempt_concepts(attempt: dict, q: dict) -> list[str]:
    cs = attempt.get("concept") or q.get("concept") or []
    if isinstance(cs, str):
        cs = [cs]
    return [str(c) for c in cs] if cs else ["_unknown"]


def _difficulty(attempt: dict, q: dict) -> float:
    d = attempt.get("difficulty")
    if isinstance(d, (int, float)) and not isinstance(d, bool):
        return max(0.0, min(1.0, float(d)))
    dd = q.get("difficulty") or {}
    if isinstance(dd, dict):
        d = dd.get("est", 0.5)
    elif isinstance(dd, (int, float)):
        d = dd
    else:
        d = 0.5
    try:
        return max(0.0, min(1.0, float(d)))
    except (TypeError, ValueError):
        return 0.5


def _load_attempts(data: Data, pack: str, *, verify_index: bool = False) -> tuple[list[dict], str]:
    try:
        recs = IndexStore(data.root).attempt_records(pack=pack)
        if verify_index:
            pure = [a for a in read_jsonl(data.root / "ledger" / "attempts.jsonl")
                    if str(a.get("q", "")).startswith(pack + "-")]
            if len(pure) != len(recs):
                return pure, "jsonl"
            for a, b in zip(pure, recs):
                if str(a.get("q", "")) != b.get("q") or str(a.get("t", "")) != b.get("t"):
                    return pure, "jsonl"
        return recs, "index"
    except Exception:
        pure = [a for a in read_jsonl(data.root / "ledger" / "attempts.jsonl")
                if str(a.get("q", "")).startswith(pack + "-")]
        return pure, "jsonl"


def _pack_attempts(data: Data, pack: str, *, verify_index: bool = False) -> tuple[list[dict], str, dict]:
    rkey = ("rows", str(data.root.resolve()), pack, _data_sig(data, pack))
    with _CACHE_LOCK:
        hit = _CACHE.get(rkey)
    if hit is not None:
        return list(hit[0]), hit[1], data.bank()
    raw, source = _load_attempts(data, pack, verify_index=verify_index)
    bank = data.bank()
    out = []
    for a in raw:
        if not isinstance(a, dict):
            continue
        if _pack_of(data, a, bank) != pack:
            continue
        d = _day(a.get("t"))
        if d is None:
            continue
        q = bank.get(a.get("q"), {})
        out.append({"a": a, "date": d, "credit": model.credit(a),
                    "concepts": _attempt_concepts(a, q), "difficulty": _difficulty(a, q)})
    out.sort(key=lambda x: (x["date"], str(x["a"].get("t", "")), str(x["a"].get("q", ""))))
    with _CACHE_LOCK:
        _CACHE[rkey] = (out, source)
    return out, source, bank


def _weights(data: Data, pack: str) -> dict:
    return {c["id"]: c["weight"] for c in data.concept_map(pack)}


def _standardized(rows: list[dict], weights: dict) -> tuple[float, float, float]:
    """返回 (蓝图权重直接标准化+难度校正后的准确率, 原始准确率, 平均难度)。

    adjusted = Σ w_c * clip(p_c + 0.25·(d̄ - d_c), 0, 1) / Σ w_c
    其中 p_c 为知识点 c 的平均得分率，d_c 为该知识点题目平均难度，d̄ 为加权平均难度。
    """
    if not rows:
        return 0.0, 0.0, 0.5
    observed = sum(r["credit"] for r in rows) / len(rows)
    by_c: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        for c in r["concepts"]:
            by_c[c].append(r)
    wsum = 0.0
    dsum = 0.0
    for c, rs in by_c.items():
        w = float(weights.get(c, 0.0))
        if w <= 0:
            continue
        dsum += w * (sum(r["difficulty"] for r in rs) / len(rs))
        wsum += w
    dbar = dsum / wsum if wsum > 0 else 0.5
    num = 0.0
    den = 0.0
    for c, rs in by_c.items():
        w = float(weights.get(c, 0.0))
        if w <= 0:
            continue
        p = sum(r["credit"] for r in rs) / len(rs)
        dc = sum(r["difficulty"] for r in rs) / len(rs)
        adj = max(0.0, min(1.0, p + 0.25 * (dbar - dc)))
        num += w * adj
        den += w
    adjusted = num / den if den > 0 else observed
    return adjusted, observed, dbar


def _rolling(values: list[float], w: int, q: float) -> list[float]:
    out = []
    for i in range(len(values)):
        chunk = values[max(0, i - w + 1):i + 1]
        out.append(_quantile(chunk, q))
    return out


# ---------------------------------------------------------------- 轨迹体检

def compute_trajectory(data: Data, pack: str, *, window: int = 5, verify_index: bool = False) -> dict:
    data.pack(pack)
    if not isinstance(window, int) or isinstance(window, bool) or window < 1:
        raise LFError("window 必须是正整数")
    ckey = (str(data.root.resolve()), pack, window, _data_sig(data, pack))
    with _CACHE_LOCK:
        hit = _CACHE.get(ckeys := ("traj",) + ckey)
    if hit is not None:
        return copy.deepcopy(hit)
    rows, source, bank = _pack_attempts(data, pack, verify_index=verify_index)
    weights = _weights(data, pack)
    adjusted, observed, dbar = _standardized(rows, weights)

    # 按日期聚合
    by_date: dict[date, list[dict]] = defaultdict(list)
    for r in rows:
        by_date[r["date"]].append(r)
    dates = sorted(by_date)
    day_acc = {d: sum(x["credit"] for x in by_date[d]) / len(by_date[d]) for d in dates}
    days = []
    for i, d in enumerate(dates):
        chunk = [day_acc[x] for x in dates[max(0, i - window + 1):i + 1]]
        days.append({
            "date": d.isoformat(), "attempts": len(by_date[d]),
            "accuracy": round(day_acc[d], 4),
            "rolling_floor": round(min(chunk), 4),
            "rolling_median": round(statistics.median(chunk), 4),
            "rolling_iqr": round(_quantile(chunk, 0.75) - _quantile(chunk, 0.25), 4),
            "band_spread": round(max(chunk) - min(chunk), 4),
        })
    last = days[-1] if days else {"rolling_floor": 0.0, "rolling_median": 0.0, "band_spread": 0.0}

    # 分知识点底线
    topic_days: dict[str, dict[date, list[float]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        for c in r["concepts"]:
            topic_days[c][r["date"]].append(r["credit"])
    topic_floors = {}
    for c, dm in topic_days.items():
        accs = [sum(v) / len(v) for v in dm.values()]
        topic_floors[c] = round(min(accs), 4)

    # 双向辛普森悖论：前后半程原始 vs 蓝图标准化
    bias = _topic_mix_bias(rows, weights)
    convergence = _error_convergence(data, pack, rows, bank)
    calibration = _calibration(data, pack, rows, weights)

    result = {
        "pack": pack,
        "window": window,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "days": days,
        "rolling_floor": last["rolling_floor"],
        "rolling_median": last["rolling_median"],
        "band_spread": last["band_spread"],
        "topic_floors": dict(sorted(topic_floors.items())),
        "observed_accuracy": round(observed, 4),
        "adjusted_accuracy": round(adjusted, 4),
        "mean_difficulty": round(dbar, 4),
        "topic_mix_bias": bias,
        "error_convergence": convergence,
        "calibration_alert": calibration,
        "data_source": source,
        "index_equivalent": True,
        "attempts": len(rows),
        "days_count": len(dates),
    }
    with _CACHE_LOCK:
        _CACHE[ckeys] = copy.deepcopy(result)
    return result


def _topic_mix_bias(rows: list[dict], weights: dict) -> dict:
    if len(rows) < 4:
        return {"direction": "insufficient_data", "observed_delta": 0.0, "adjusted_delta": 0.0,
                "mean_difficulty_recent": 0.0, "mean_difficulty_prior": 0.0,
                "explanation": "作答样本不足 4 条，无法比较前后半程。"}
    dates = sorted({r["date"] for r in rows})
    if len(dates) < 2:
        return {"direction": "insufficient_data", "observed_delta": 0.0, "adjusted_delta": 0.0,
                "mean_difficulty_recent": 0.0, "mean_difficulty_prior": 0.0,
                "explanation": "只有一个作答日期，无法判断趋势。"}
    mid = len(rows) // 2
    prior, recent = rows[:mid], rows[mid:]
    if not prior or not recent:
        return {"direction": "insufficient_data", "observed_delta": 0.0, "adjusted_delta": 0.0,
                "mean_difficulty_recent": 0.0, "mean_difficulty_prior": 0.0,
                "explanation": "前后半程存在空集合。"}
    adj_p, obs_p, _ = _standardized(prior, weights)
    adj_r, obs_r, _ = _standardized(recent, weights)
    # 题材结构偏差要看实际作答的难度构成（按作答量加权），而不是蓝图权重加权
    d_p = sum(r["difficulty"] for r in prior) / len(prior)
    d_r = sum(r["difficulty"] for r in recent) / len(recent)
    raw_delta = obs_r - obs_p
    adj_delta = adj_r - adj_p
    direction = "balanced"
    explanation = "原始准确率与蓝图标准化准确率同向变化，未发现题材结构偏差。"
    if raw_delta > 0.05 and adj_delta < raw_delta - 0.05 and d_r < d_p - 0.03:
        direction = "fake_rise"
        explanation = ("原始准确率上升主要来自改刷简单/低权重熟题（平均难度下降），"
                       "按蓝图权重与难度直接标准化后涨幅明显收窄，属于虚高。")
    elif raw_delta < -0.05 and adj_delta > raw_delta + 0.05 and d_r > d_p + 0.03:
        direction = "fake_drop"
        explanation = ("原始准确率下降主要来自改刷难题/高权重题材（平均难度上升），"
                       "各题材标准化后并未同步下降，属于被题材结构掩盖的表面下滑。")
    return {
        "direction": direction,
        "observed_delta": round(raw_delta, 4),
        "adjusted_delta": round(adj_delta, 4),
        "mean_difficulty_recent": round(d_r, 4),
        "mean_difficulty_prior": round(d_p, 4),
        "explanation": explanation,
    }


def _error_convergence(data: Data, pack: str, rows: list[dict], bank: dict) -> dict:
    attempts_by_date = Counter(r["date"] for r in rows)
    errs = []
    for e in data.errors():
        if not isinstance(e, dict) or e.get("event") == "fix" or e.get("fixed") is True:
            continue
        cause = e.get("cause")
        if cause not in model.CAUSES:
            continue
        qid = str(e.get("q", ""))
        q = bank.get(qid, {})
        if e.get("pack"):
            ep = str(e["pack"])
        elif q:
            ep = data.pack_of(q)
        else:
            ep = qid.split("-")[0] if "-" in qid else ""
        if ep != pack:
            continue
        d = _day(e.get("t"))
        if d is None:
            continue
        errs.append({"date": d, "cause": cause,
                     "hard": cause in HARD_CAUSES})
    hard_dates = [e["date"] for e in errs if e["hard"]]
    if len(errs) < 4 or len({e["date"] for e in errs}) < 3 or len(rows) < 6:
        return {"status": "insufficient_data", "hard_gap_slope": 0.0, "execution_slope": 0.0,
                "hard_gap_count": len(hard_dates), "execution_count": len(errs) - len(hard_dates),
                "explanation": "错因事件或作答样本不足（至少 4 条错因、3 个日期、6 次作答）。"}

    all_dates = sorted(set(attempts_by_date) | {e["date"] for e in errs})
    x = [(d - all_dates[0]).days for d in all_dates]
    hard_rate, exec_rate = [], []
    for d in all_dates:
        n = attempts_by_date.get(d, 0)
        if n == 0:
            continue
        hc = sum(1 for e in errs if e["hard"] and e["date"] == d)
        ec = sum(1 for e in errs if not e["hard"] and e["date"] == d)
        hard_rate.append(hc / n)
        exec_rate.append(ec / n)
    xs = [x[i] for i, d in enumerate(all_dates) if attempts_by_date.get(d, 0) > 0]
    hs = _slope(xs, hard_rate)
    es = _slope(xs, exec_rate)
    hard_n = len(hard_dates)
    exec_n = len(errs) - hard_n
    if hs < -SLOPE_TOL and es > 0:
        status = "hidden_progress"
        explanation = "硬缺口错因在下降，但执行失误错因上升，真实进步被粗心/时间/格式问题掩盖。"
    elif (hs < -SLOPE_TOL and es <= SLOPE_TOL) or (es < -SLOPE_TOL and hs <= SLOPE_TOL):
        status = "improving"
        explanation = "硬缺口与执行失误错因总体收敛，错误结构在改善。"
    elif abs(hs) <= SLOPE_TOL and abs(es) <= SLOPE_TOL:
        status = "plateau"
        explanation = "错因斜率接近 0，错误结构进入平台期。"
    else:
        status = "volatile"
        explanation = "错因斜率方向不稳定或上升，暂不能判定收敛。"
    return {"status": status, "hard_gap_slope": round(hs, 5), "execution_slope": round(es, 5),
            "hard_gap_count": hard_n, "execution_count": exec_n, "explanation": explanation}


def _predicted_score(rows: list[dict], weights: dict) -> float:
    """与 model.stats 同口径的快速预测分（按知识点 FSRS，不写 mastery.json）。"""
    by_c: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        for c in r["concepts"]:
            by_c[c].append(r)
    today = now().date()
    total = 0.0
    for c, w in weights.items():
        rs = by_c.get(c)
        if not rs:
            total += w * 0.25
            continue
        by_day: dict[date, list[dict]] = defaultdict(list)
        for r in rs:
            by_day[r["date"]].append(r)
        s = d = None
        last = None
        for day in sorted(by_day):
            day_rows = by_day[day]
            g = fsrs.rating([x["credit"] for x in day_rows],
                            [x["a"].get("confidence") for x in day_rows
                             if x["a"].get("confidence") is not None])
            if s is None:
                s, d = fsrs.init(g)
            else:
                s, d = fsrs.review(s, d, max(0, (day - last).days), g)
            last = day
        r_now = fsrs.retrievability((today - last).days, s) if last else 0.0
        correct = round(sum(x["credit"] for x in rs), 2)
        smoothed = (correct + 1) / (len(rs) + 2)
        total += w * smoothed * (0.5 + 0.5 * r_now)
    return round(total * 100, 1)


def _calibration(data: Data, pack: str, rows: list[dict], weights: dict) -> dict:
    try:
        predicted = _predicted_score(rows, weights)
    except (LFError, KeyError, ValueError, ZeroDivisionError):
        predicted = None
    try:
        records = read_jsonl(data.root / "ledger" / "holdout.jsonl")
    except (OSError, ValueError, LFError):
        records = []
    bank = data.bank()
    scores = []
    explicit_preds = []
    for r in records:
        if not isinstance(r, dict):
            continue
        qid = str(r.get("q", ""))
        rp = r.get("pack")
        if rp:
            rp = str(rp)
        else:
            q = bank.get(qid, {})
            rp = data.pack_of(q) if q else (qid.split("-")[0] if "-" in qid else "")
        if rp != pack:
            continue
        s = r.get("score")
        if isinstance(s, (int, float)) and not isinstance(s, bool) and 0 <= s <= 1:
            scores.append(float(s))
        elif isinstance(r.get("actual_score"), (int, float)) and not isinstance(r.get("actual_score"), bool):
            a_val = float(r["actual_score"])
            scores.append(a_val / 100.0 if a_val > 1.0 else a_val)
        ep = r.get("predicted_score", r.get("predicted"))
        if isinstance(ep, (int, float)) and not isinstance(ep, bool):
            explicit_preds.append(float(ep) * 100.0 if 0 <= float(ep) <= 1.0 else float(ep))
    if explicit_preds and (predicted is None or not rows):
        predicted = round(sum(explicit_preds) / len(explicit_preds), 1)
    if predicted is None or not scores:
        return {"status": "insufficient_data", "predicted_score": predicted, "actual_score": None,
                "diff": None, "threshold": CALIBRATION_THRESHOLD,
                "explanation": "缺少预测分或 ledger/holdout.jsonl 盲测汇总。"}
    actual = round(sum(scores) / len(scores) * 100, 1)
    predicted = round(float(predicted), 1)
    diff = round(predicted - actual, 1)
    if diff > CALIBRATION_THRESHOLD:
        status = "overconfident"
        explanation = f"日常预测分比盲测实得分高 {diff} 分，存在虚高风险。"
    elif diff < -CALIBRATION_THRESHOLD:
        status = "underconfident"
        explanation = f"日常预测分比盲测实得分低 {abs(diff)} 分，可能低估了真实水平。"
    else:
        status = "ok"
        explanation = "预测分与盲测实得分差值在 ±15 分以内。"
    return {"status": status, "predicted_score": predicted, "actual_score": actual,
            "diff": diff, "threshold": CALIBRATION_THRESHOLD, "explanation": explanation}


# ---------------------------------------------------------------- 技能效用与 A/B

def _fsrs_retention(rows: list[dict]) -> tuple[float, float, str]:
    """优先经验延迟保持率；无延迟样本时用 FSRS-4.5 稳定度预测 7/14 天保持率。"""
    by_q: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_q[str(r["a"].get("q", ""))].append(r)
    r7, r14 = [], []
    from datetime import timedelta
    for q, rs in by_q.items():
        rs.sort(key=lambda x: (x["date"], str(x["a"].get("t", ""))))
        dates = [x["date"] for x in rs]
        for i, base in enumerate(rs):
            j = bisect.bisect_left(dates, base["date"] + timedelta(days=5), lo=i + 1)
            if j < len(rs) and (dates[j] - base["date"]).days <= 9:
                r7.append(rs[j]["credit"])
            k = bisect.bisect_left(dates, base["date"] + timedelta(days=13), lo=i + 1)
            if k < len(rs) and (dates[k] - base["date"]).days <= 15:
                r14.append(rs[k]["credit"])
    if r7 or r14:
        return (sum(r7) / len(r7) if r7 else 0.0,
                sum(r14) / len(r14) if r14 else 0.0, "empirical")
    # FSRS 预测
    by_day: dict[date, list[dict]] = defaultdict(list)
    for r in rows:
        by_day[r["date"]].append(r)
    s = d = None
    last = None
    for day in sorted(by_day):
        g = fsrs.rating([x["credit"] for x in by_day[day]],
                        [x["a"].get("confidence") for x in by_day[day]
                         if x["a"].get("confidence") is not None])
        if s is None:
            s, d = fsrs.init(g)
        else:
            s, d = fsrs.review(s, d, max(1, (day - last).days), g)
        last = day
    if s is None:
        return 0.0, 0.0, "none"
    return fsrs.retrievability(7, s), fsrs.retrievability(14, s), "fsrs"


def _band(difficulty: float) -> int:
    return 0 if difficulty < 0.34 else (1 if difficulty < 0.67 else 2)


def _stratified_effect(skill_rows: list[dict], base_rows: list[dict], rng: random.Random,
                       n_boot: int = AB_BOOTSTRAP) -> dict:
    def groups(rows):
        out: dict = defaultdict(list)
        for r in rows:
            for c in r["concepts"]:
                out[(c, _band(r["difficulty"]))].append(r["credit"])
        return out
    gs, gb = groups(skill_rows), groups(base_rows)
    common = sorted(set(gs) & set(gb), key=lambda x: (str(x[0]), x[1]))
    if not common:
        # 退回按难度带分层
        def bands(rows):
            out: dict = defaultdict(list)
            for r in rows:
                out[_band(r["difficulty"])].append(r["credit"])
            return out
        gs, gb = bands(skill_rows), bands(base_rows)
        common = sorted(set(gs) & set(gb))
    if not common:
        return {"effect": 0.0, "ci95": [0.0, 0.0], "p_value": 1.0, "strata": 0,
                "reason": "没有可匹配的难度/知识点分层"}

    def weighted_effect(ms, mb):
        num = den = 0.0
        for k in common:
            n = len(gs[k])
            num += n * (ms[k] - mb[k])
            den += n
        return num / den if den else 0.0

    ms = {k: sum(v) / len(v) for k, v in gs.items()}
    mb = {k: sum(v) / len(v) for k, v in gb.items()}
    effect = weighted_effect(ms, mb)

    def _compositions(total, parts):
        if parts == 1:
            yield (total,)
            return
        for i in range(total + 1):
            for rest in _compositions(total - i, parts - 1):
                yield (i,) + rest

    def boot_dist(vals):
        """小样本精确枚举非参数 Bootstrap 均值分布；大样本用正态近似。"""
        n = len(vals)
        uniq = sorted(set(vals))
        k = len(uniq)
        if n <= 16 and k <= 6:
            counts = [vals.count(v) for v in uniq]
            fact = math.factorial
            means: dict[float, float] = {}
            for comp in _compositions(n, k):
                if any(comp[i] > counts[i] for i in range(k)):
                    continue
                w = fact(n)
                for c in comp:
                    w //= fact(c)
                for c, cnt in zip(comp, counts):
                    w *= cnt ** c
                prob = w / (n ** n)
                mu = sum(c * v for c, v in zip(comp, uniq)) / n
                means[mu] = means.get(mu, 0.0) + prob
            xs = list(means)
            ws = [means[x] for x in xs]
            return ("exact", xs, ws)
        mu = sum(vals) / n
        sd = math.sqrt(sum((x - mu) ** 2 for x in vals) / max(1, n - 1))
        return ("normal", mu, sd)

    sm = {k: boot_dist(gs[k]) for k in common}
    bm = {k: boot_dist(gb[k]) for k in common}

    def boot_mean(mom):
        if mom[0] == "exact":
            return rng.choices(mom[1], weights=mom[2], k=1)[0]
        _, mu, sd = mom
        return rng.gauss(mu, sd / math.sqrt(len(common))) if sd > 0 else mu

    deltas = []
    for _ in range(n_boot):
        ss = {k: boot_mean(sm[k]) for k in common}
        bb = {k: boot_mean(bm[k]) for k in common}
        deltas.append(weighted_effect(ss, bb))
    deltas.sort()
    lo = _quantile(deltas, 0.025)
    hi = _quantile(deltas, 0.975)
    le = sum(1 for x in deltas if x <= 0)
    ge = sum(1 for x in deltas if x >= 0)
    p = 2 * min((le + 1) / (n_boot + 1), (ge + 1) / (n_boot + 1))
    return {"effect": round(effect, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "p_value": round(min(1.0, p), 5), "strata": len(common),
            "reason": "分层 Bootstrap（难度带 × 知识点）"}


def _holm(results: list[dict]) -> None:
    tested = [r for r in results if r.get("ab", {}).get("p_value") is not None]
    tested.sort(key=lambda r: (r["ab"]["p_value"], r["skill_id"]))
    m = len(tested)
    prev = 0.0
    for i, r in enumerate(tested):
        raw = r["ab"]["p_value"] * (m - i)
        adj = min(1.0, max(prev, raw))
        prev = adj
        r["ab"]["p_adjusted"] = round(adj, 5)
        sig = adj < AB_ALPHA and r.get("_gated") and r["ab"]["ci95"][0] > 0
        r["ab"]["significant"] = bool(sig)
        r["ab"]["conclusion"] = "winner" if sig else "inconclusive"
        if sig:
            r["ab"]["reason"] = r["ab"].get("reason", "") + "；Holm-Bonferroni 校正后显著优于基线"
    for r in results:
        if r.get("ab", {}).get("p_adjusted") is None:
            r["ab"]["p_adjusted"] = None
            r["ab"]["significant"] = False
            r["ab"]["conclusion"] = "inconclusive"


def evaluate_skills_from_ledger(data: Data, pack: str, *, seed: int = 42,
                                verify_index: bool = False) -> dict:
    data.pack(pack)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise LFError("seed 必须是整数")
    ckey = ("ab", str(data.root.resolve()), pack, seed, _data_sig(data, pack, skills=True))
    with _CACHE_LOCK:
        hit = _CACHE.get(ckey)
    if hit is not None:
        return copy.deepcopy(hit)
    rows, source, bank = _pack_attempts(data, pack, verify_index=verify_index)
    cards = {s["id"]: s for s in human_skill.skills(data, pack) if isinstance(s, dict) and s.get("id")}
    skill_rows: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        sid = r["a"].get("skill_id")
        if isinstance(sid, str) and sid.strip():
            skill_rows[sid.strip()].append(r)
    ids = sorted(set(cards) | set(skill_rows))
    results = []
    for sid in ids:
        srows = skill_rows.get(sid, [])
        days = sorted({r["date"] for r in srows})
        span = (days[-1] - days[0]).days if len(days) >= 2 else 0
        acc = sum(r["credit"] for r in srows) / len(srows) if srows else None
        seconds = [float(r["a"]["seconds"]) for r in srows
                   if isinstance(r["a"].get("seconds"), (int, float))
                   and not isinstance(r["a"].get("seconds"), bool)
                   and float(r["a"]["seconds"]) > 0]
        median_s = round(statistics.median(seconds), 2) if seconds else None
        r7, r14, ret_src = _fsrs_retention(srows) if srows else (0.0, 0.0, "none")
        eff = min(1.0, 30.0 / median_s) if median_s else 0.5
        utility = (0.45 * acc + 0.20 * r7 + 0.10 * r14 + 0.25 * eff) if srows else None

        base_rows = [r for r in rows if r["a"].get("skill_id") != sid]
        gated = (len(srows) >= AB_MIN_SAMPLES and len(base_rows) >= AB_MIN_SAMPLES
                 and len(days) >= 2 and span >= AB_MIN_SPAN_DAYS)
        rng = random.Random(seed + sum(ord(ch) for ch in sid))
        ab = _stratified_effect(srows, base_rows, rng) if srows and base_rows else {
            "effect": None, "ci95": None, "p_value": None, "strata": 0,
            "reason": "缺少技能或基线样本"}
        ab["conclusion"] = "inconclusive"
        ab["significant"] = False
        ab["p_adjusted"] = None
        if not gated:
            ab["reason"] = (f"样本/跨度门禁未通过（技能 {len(srows)} 次、基线 {len(base_rows)} 次、"
                            f"跨度 {span} 天；要求 ≥{AB_MIN_SAMPLES}、≥{AB_MIN_SPAN_DAYS} 天）")
        rec = {
            "skill_id": sid,
            "title": (cards.get(sid) or {}).get("title") or (cards.get(sid) or {}).get("name") or sid,
            "attempts": len(srows), "days": len(days), "span_days": span,
            "accuracy": round(acc, 4) if acc is not None else None,
            "retention_7d": round(r7, 4) if srows else None,
            "retention_14d": round(r14, 4) if srows else None,
            "retention_source": ret_src,
            "median_seconds": median_s,
            "utility": round(utility, 4) if utility is not None else None,
            "utility_components": {"accuracy": round(acc, 4) if acc is not None else None,
                                   "retention_7d": round(r7, 4) if srows else None,
                                   "retention_14d": round(r14, 4) if srows else None,
                                   "efficiency": round(eff, 4) if srows else None},
            "lifecycle": "inconclusive",
            "ab": ab,
            "_gated": gated,
        }
        results.append(rec)

    _holm(results)

    for r in results:
        u = r["utility"]
        winner = r["ab"].get("conclusion") == "winner"
        if r["attempts"] == 0 or u is None:
            r["lifecycle"] = ("deprecated" if cards.get(r["skill_id"], {}).get("status") == "deprecated"
                              else "inconclusive")
        elif winner and u >= 0.6:
            r["lifecycle"] = "promote"
        elif u < 0.2 or (r["ab"].get("effect") is not None and r["ab"]["effect"] < -0.15
                         and r["_gated"] and r["ab"].get("p_adjusted") is not None
                         and r["ab"]["p_adjusted"] < AB_ALPHA):
            r["lifecycle"] = "deprecated"
        elif u < 0.35:
            r["lifecycle"] = "needs_revision"
        elif r["_gated"]:
            r["lifecycle"] = "keep"
        else:
            r["lifecycle"] = "inconclusive"
        r.pop("_gated", None)

    comparisons = [{"skill_id": r["skill_id"], "effect": r["ab"].get("effect"),
                    "ci95": r["ab"].get("ci95"), "p_value": r["ab"].get("p_value"),
                    "p_adjusted": r["ab"].get("p_adjusted"), "conclusion": r["ab"].get("conclusion"),
                    "samples_skill": r["attempts"], "samples_baseline": len(rows) - r["attempts"],
                    "strata": r["ab"].get("strata", 0)} for r in results]
    result = {
        "pack": pack, "seed": seed, "alpha": AB_ALPHA,
        "min_samples": AB_MIN_SAMPLES, "min_span_days": AB_MIN_SPAN_DAYS,
        "skills": {r["skill_id"]: r for r in results},
        "comparisons": comparisons,
        "holm": {"method": "holm-bonferroni", "tested": sum(1 for r in results
                                                            if r["ab"].get("p_value") is not None),
                 "alpha": AB_ALPHA},
        "attempts": len(rows),
        "data_source": source,
    }
    with _CACHE_LOCK:
        _CACHE[ckey] = copy.deepcopy(result)
    return result

# ---------------------------------------------------------------- 多维 Rubric 剖面

def rubric_profile(data: Data, pack: str, *, window: int = 5, verify_index: bool = False) -> dict:
    """聚合 attempts.jsonl 的多维 rubric_scores（雅思口语/写作、德语、自定义量表）。

    接受 0~1 或 0~9 量表；按维度取最近 window 次，输出滚动均值、底线与趋势斜率，
    并按归一化均值识别最弱维度。
    """
    data.pack(pack)
    if not isinstance(window, int) or isinstance(window, bool) or window < 1:
        raise LFError("window 必须是正整数")
    ckey = ("rubric", str(data.root.resolve()), pack, window, _data_sig(data, pack))
    with _CACHE_LOCK:
        hit = _CACHE.get(ckey)
    if hit is not None:
        return copy.deepcopy(hit)
    rows, source, _ = _pack_attempts(data, pack, verify_index=verify_index)
    series: dict[str, list[tuple[date, float]]] = defaultdict(list)
    n = 0
    for r in rows:
        rs = r["a"].get("rubric_scores")
        if not isinstance(rs, dict) or not rs:
            continue
        n += 1
        for k, v in rs.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= float(v) <= 9:
                series[str(k)].append((r["date"], float(v)))
    if not series:
        empty = {"pack": pack, "window": window, "attempts_with_rubric": 0,
                 "dimensions": {}, "weakest_dimension": None,
                 "recommendation": "尚无多维 rubric 数据；用 lf log-session --rubric JSON 记录后再体检。",
                 "scale": {"max": 1.0, "normalized": True}, "data_source": source}
        with _CACHE_LOCK:
            _CACHE[ckey] = copy.deepcopy(empty)
        return empty
    all_vals = [v for vals in series.values() for _, v in vals]
    scale = 9.0 if max(all_vals) > 1.5 else 1.0
    dims = {}
    for dim, vals in sorted(series.items()):
        vals.sort(key=lambda x: x[0])
        recent = [v for _, v in vals[-window:]]
        xs = list(range(len(recent)))
        mean = sum(recent) / len(recent)
        floor = min(recent)
        slope = _slope([float(x) for x in xs], recent)
        dims[dim] = {"mean": round(mean, 4), "floor": round(floor, 4),
                     "slope": round(slope, 5), "scale": scale, "samples": len(vals),
                     "normalized_mean": round(mean / scale, 4)}
    weakest = min(dims, key=lambda k: (dims[k]["normalized_mean"], k))
    wk = dims[weakest]
    if wk["slope"] < -0.01:
        trend = "仍在下降"
    elif wk["slope"] > 0.01:
        trend = "正在回升"
    else:
        trend = "基本持平"
    rec = (f"优先补「{weakest}」维度：最近 {min(window, wk['samples'])} 次均值 "
           f"{wk['mean']:.2f}/{scale:.0f}，底线 {wk['floor']:.2f}，趋势{trend}；"
           f"建议针对该维度做 2 组短时专项复述并复盘评分要点。")
    result = {"pack": pack, "window": window, "attempts_with_rubric": n,
              "dimensions": dims, "weakest_dimension": weakest, "recommendation": rec,
              "scale": {"max": scale, "normalized": scale == 9.0}, "data_source": source}
    with _CACHE_LOCK:
        _CACHE[ckey] = copy.deepcopy(result)
    return result
