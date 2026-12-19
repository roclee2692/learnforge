"""学习统计校准与蒙特卡洛仿真引擎（v1.0）。

- calibrate_irt：1PL Rasch / 2PL IRT 联合估计（MML 牛顿/IRLS + L2 正则），输出 θ/b/a 与标准误，
  冷启动（全对/全错/小样本）靠 L2 收缩不发散；附 Elo 基线对比。
- calibrate_holdout：盲测零读取误差分解（仅读 ledger 脱敏账本，绝不打开 holdout/*.jsonl 原文），
  MAE/RMSE/Brier/ECE + 分知识点/题型系统偏差 + 保守校准分。
- simulate_schedule：≥4 策略（随机/纯权重/启发式/精确）结合 FSRS-4.5 + DAG 先修 + 效用，
  固定种子蒙特卡洛，逐日期望得分 + 90% 置信区间 + 帕累托前沿。
"""
from __future__ import annotations

import math
import random
import zlib

from . import irt
from .irt import _nodes, _sigmoid


# ================================================================ IRT 校准

def calibrate_irt(responses, model="2pl", l2=0.1, n_iter=120, n_nodes=31, tol=1e-9):
    """联合 IRT 校准（L2 正则 MML-EM，M 步惩罚牛顿/IRLS）。

    model="1pl"(Rasch, a=1) / "2pl"。l2 为难度/判别度岭正则强度（冷启动收缩）。
    返回 a/b/theta、b 的标准误 se_b、ECE、iterations。全对/全错题目 b 被 L2 拉向有限值。
    """
    if model not in ("1pl", "2pl"):
        raise ValueError("model 只能是 1pl/2pl")
    U = len(responses)
    I = len(responses[0]) if U else 0
    if U == 0 or I == 0:
        return {"a": [], "b": [], "theta": [], "se_b": [], "ece": 0.0, "iterations": 0}
    xs, prior = _nodes(n_nodes)
    K = len(xs)
    fix_a = 1.0 if model == "1pl" else None
    a = [fix_a or 1.0] * I
    b = [0.0] * I
    for i in range(I):
        p = sum(responses[u][i] for u in range(U)) / U
        p = min(max(p, 0.02), 0.98)
        b[i] = -math.log(p / (1 - p))
    se_b = [0.0] * I
    prev_ll = None
    it = 0
    for it in range(n_iter):
        logP = [[0.0] * K for _ in range(I)]
        logQ = [[0.0] * K for _ in range(I)]
        for i in range(I):
            for k in range(K):
                p = min(max(_sigmoid(a[i] * (xs[k] - b[i])), 1e-9), 1 - 1e-9)
                logP[i][k] = math.log(p)
                logQ[i][k] = math.log(1 - p)
        base = [0.0] * K
        for i in range(I):
            for k in range(K):
                base[k] += logQ[i][k]
        delta = [[logP[i][k] - logQ[i][k] for k in range(K)] for i in range(I)]
        logprior = [math.log(p) for p in prior]
        post = [[0.0] * K for _ in range(U)]
        total_ll = 0.0
        for u in range(U):
            row = responses[u]
            ll = [base[k] + logprior[k] for k in range(K)]
            for i in range(I):
                if row[i]:
                    di = delta[i]
                    for k in range(K):
                        ll[k] += di[k]
            mx = max(ll)
            ex = [math.exp(v - mx) for v in ll]
            s = sum(ex)
            total_ll += mx + math.log(s)
            inv = 1.0 / s
            for k in range(K):
                post[u][k] = ex[k] * inv
        Nk = [sum(post[u][k] for u in range(U)) for k in range(K)]
        for i in range(I):
            rik = [sum(post[u][k] * responses[u][i] for u in range(U)) for k in range(K)]
            alpha = -a[i] * b[i]
            beta = a[i]
            info = 0.0
            for _ in range(15):
                g0 = g1 = h00 = h01 = h11 = 0.0
                for k in range(K):
                    p = _sigmoid(alpha + beta * xs[k])
                    w = Nk[k] * p * (1 - p)
                    res = rik[k] - Nk[k] * p
                    g0 += res
                    g1 += res * xs[k]
                    h00 += w
                    h01 += w * xs[k]
                    h11 += w * xs[k] * xs[k]
                # L2 正则（惩罚 alpha/beta，收缩冷启动）
                g0 -= l2 * alpha
                g1 -= l2 * beta
                h00 += l2
                h11 += l2
                if fix_a:
                    if h00 < 1e-12:
                        break
                    d0 = g0 / h00
                    alpha += d0
                    info = h00
                    if abs(d0) < 1e-8:
                        break
                else:
                    det = h00 * h11 - h01 * h01
                    if abs(det) < 1e-12:
                        break
                    d0 = (h11 * g0 - h01 * g1) / det
                    d1 = (h00 * g1 - h01 * g0) / det
                    alpha += d0
                    beta += d1
                    info = h00
                    if abs(d0) + abs(d1) < 1e-8:
                        break
            beta = fix_a if fix_a else max(beta, 0.05)
            a[i] = beta
            b[i] = -alpha / beta
            # b 的标准误：delta 方法，se_b ≈ sqrt(info_alpha)/beta
            se_b[i] = round(math.sqrt(info) / beta, 6) if beta > 0 and info > 0 else 0.0
        if prev_ll is not None and abs(total_ll - prev_ll) < tol * abs(prev_ll):
            break
        prev_ll = total_ll
    theta = [sum(post[u][k] * xs[k] for k in range(K)) for u in range(U)]
    ece = irt.calibration_ece(responses, a, b, theta)
    return {"model": model, "a": a, "b": b, "theta": theta, "se_b": se_b,
            "ece": ece, "iterations": it + 1}


def elo_baseline(responses, k=32, init=1500.0):
    """Elo 基线：学习者与题目对战评分，返回学习者能力分（与 IRT θ 对比用）。"""
    U = len(responses)
    I = len(responses[0]) if U else 0
    learner = [init] * U
    item = [init] * I
    for u in range(U):
        for i in range(I):
            exp = 1.0 / (1.0 + 10 ** ((item[i] - learner[u]) / 400))
            actual = responses[u][i]
            learner[u] += k * (actual - exp)
            item[i] += k * (exp - actual)
    return {"learner_elo": learner, "item_elo": item}


# ================================================================ 盲测误差分解（零读取）

def _brier(pred, actual):
    return sum((p - a) ** 2 for p, a in zip(pred, actual)) / len(pred) if pred else 0.0


def _ece(pred, actual, n_bins=10):
    bins = [[0, 0.0, 0.0] for _ in range(n_bins)]
    for p, a in zip(pred, actual):
        idx = min(int(p * n_bins), n_bins - 1)
        bins[idx][0] += 1
        bins[idx][1] += p
        bins[idx][2] += a
    total = len(pred)
    return sum(c / total * abs(sc / c - sp / c) for c, sp, sc in bins if c) if total else 0.0


def calibrate_holdout(data, pack):
    """盲测零读取误差分解：仅读 ledger/holdout.jsonl 脱敏账本（q/score/pred/concept/type），
    绝不打开 holdout/*.jsonl 原文。输出 MAE/RMSE/Brier/ECE + 分知识点/题型偏差 + 保守校准分。
    """
    from .store import read_jsonl
    recs = read_jsonl(data.p("ledger", "holdout.jsonl"))  # ledger 路径，非 holdout/
    recs = [r for r in recs if r.get("pack", pack) == pack or "pack" not in r]
    pred, actual = [], []
    by_concept, by_type = {}, {}
    for r in recs:
        if "pred" not in r or "score" not in r:
            continue
        p = float(r["pred"])
        a = float(r["score"])
        a = 1.0 if a >= 0.999 else (0.0 if a <= 0.001 else a)
        pred.append(p)
        actual.append(a)
        c = r.get("concept", "?")
        c = c[0] if isinstance(c, list) and c else c
        by_concept.setdefault(c, []).append((p, a))
        by_type.setdefault(r.get("type", "?"), []).append((p, a))
    if not pred:
        return {"pack": pack, "n": 0, "mae": 0.0, "rmse": 0.0, "brier": 0.0, "ece": 0.0,
                "by_concept": {}, "by_type": {}, "conservative_score": 0.0, "zero_read": True}
    mae = sum(abs(p - a) for p, a in zip(pred, actual)) / len(pred)
    rmse = math.sqrt(_brier(pred, actual))
    brier = _brier(pred, actual)
    ece = _ece(pred, actual)

    def group_bias(g):
        return {k: {"n": len(v), "bias": round(sum(p - a for p, a in v) / len(v), 6),
                    "mae": round(sum(abs(p - a) for p, a in v) / len(v), 6)} for k, v in g.items()}
    # 保守校准分：预测均值减去一个标准误（下置信界），避免乐观高估
    mean_pred = sum(pred) / len(pred)
    se = math.sqrt(brier / len(pred))
    conservative = max(0.0, mean_pred - 1.64 * se)
    return {"pack": pack, "n": len(pred), "mae": round(mae, 6), "rmse": round(rmse, 6),
            "brier": round(brier, 6), "ece": round(ece, 6),
            "by_concept": group_bias(by_concept), "by_type": group_bias(by_type),
            "conservative_score": round(conservative, 6), "zero_read": True}


# ================================================================ 多策略蒙特卡洛仿真

def _fsrs_r(days, stability):
    return (1 + 19 / 81 * max(days, 0) / stability) ** -0.5


def simulate_schedule(concepts, days=14, budget=60, seed=1, n_sim=200, strategies=None):
    """对比 ≥4 策略（random/weight/heuristic/exact）的逐日期望得分 + 90% CI + 帕累托前沿。

    concepts: [{id, weight, cost, prereq, stability}]。FSRS 保持率 × 权重 × 先修可行性。
    固定种子蒙特卡洛 n_sim 次，返回各策略逐日均值/CI 与帕累托（得分, 成本）。
    """
    strategies = strategies or ["random", "weight", "heuristic", "exact"]
    by = {c["id"]: c for c in concepts}
    pre = {c["id"]: set(c.get("prereq", [])) for c in concepts}
    results = {}
    for strat in strategies:
        rng = random.Random(seed + zlib.crc32(strat.encode()) % 10000)
        daily_scores = [[] for _ in range(days)]
        total_costs = []
        for sim in range(n_sim):
            mastered = set()
            stability = {c["id"]: c.get("stability", 5.0) for c in concepts}
            last_seen = {c["id"]: -10 for c in concepts}
            total_cost = 0.0
            for day in range(days):
                # 候选：先修可行
                avail = [c for c in concepts if pre[c["id"]] <= mastered or c["id"] in mastered]
                if strat == "random":
                    rng.shuffle(avail)
                    order = avail
                elif strat == "weight":
                    order = sorted(avail, key=lambda c: -c["weight"])
                elif strat == "heuristic":
                    def pri(c):
                        r = _fsrs_r(day - last_seen[c["id"]], stability[c["id"]])
                        return c["weight"] * (1 - r) + (0.3 if c["id"] not in mastered else 0)
                    order = sorted(avail, key=lambda c: -pri(c))
                else:  # exact：贪心背包近似（价值/成本）
                    order = sorted(avail, key=lambda c: -(c["weight"] / max(c["cost"], 1)))
                used = 0.0
                day_score = 0.0
                for c in order:
                    if used + c["cost"] > budget:
                        continue
                    used += c["cost"]
                    total_cost += c["cost"]
                    r = _fsrs_r(day - last_seen[c["id"]], stability[c["id"]])
                    # 作答成功概率随保持率；蒙特卡洛
                    p_success = min(0.95, 0.4 + 0.6 * r)
                    success = rng.random() < p_success
                    if success:
                        mastered.add(c["id"])
                        stability[c["id"]] = stability[c["id"]] * 1.5 + 1
                        day_score += c["weight"]
                    else:
                        stability[c["id"]] = max(1.0, stability[c["id"]] * 0.7)
                    last_seen[c["id"]] = day
                daily_scores[day].append(day_score)
        means, cis = [], []
        for ds in daily_scores:
            m = sum(ds) / len(ds)
            sd = math.sqrt(sum((x - m) ** 2 for x in ds) / len(ds))
            means.append(round(m, 4))
            cis.append([round(m - 1.645 * sd / math.sqrt(len(ds)), 4),
                        round(m + 1.645 * sd / math.sqrt(len(ds)), 4)])
        results[strat] = {"daily_mean": means, "ci90": cis,
                          "total_expected": round(sum(means), 4),
                          "mean_cost": round(total_cost / n_sim, 2)}
    # 帕累托前沿（得分越高、成本越低越优）
    points = [(s, results[s]["total_expected"], results[s]["mean_cost"]) for s in strategies]
    pareto = []
    for s, sc, co in points:
        dominated = any(sc2 >= sc and co2 <= co and (sc2 > sc or co2 < co) for _, sc2, co2 in points)
        if not dominated:
            pareto.append(s)
    return {"days": days, "budget": budget, "seed": seed, "n_sim": n_sim,
            "strategies": results, "pareto_front": pareto}