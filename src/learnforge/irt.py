"""2PL IRT 参数标定（MML-EM / Bock-Aitkin，零外部依赖）。

P(correct|θ,a,b) = 1/(1+exp(-a(θ-b)))。能力先验 θ~N(0,1)，数值求积离散化。
E 步：学习者能力后验；M 步：每题 logistic 回归（IRLS/Newton）更新 a,b。
返回题目参数、EAP 能力、校准 ECE；synth 已知参数下验证参数恢复 RMSE。
"""
from __future__ import annotations

import math


def _nodes(n=31, lo=-4.0, hi=4.0):
    xs = [lo + (hi - lo) * k / (n - 1) for k in range(n)]
    w = [math.exp(-x * x / 2) / math.sqrt(2 * math.pi) for x in xs]
    s = sum(w)
    return xs, [x / s for x in w]


def _sigmoid(x):
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def calibrate(responses, n_iter=80, n_nodes=31, tol=1e-5, fix_a=None):
    """responses: U×I 0/1 矩阵。返回 {a, b, theta, ece, iterations}。

    fix_a 给定时固定判别度为该值（Rasch/1PL 当 fix_a=1），仅估计难度 b。
    """
    U = len(responses)
    I = len(responses[0])
    xs, prior = _nodes(n_nodes)
    K = len(xs)
    a = [fix_a if fix_a else 1.0] * I
    b = [0.0] * I
    # 初始 b 用题目通过率 logits
    for i in range(I):
        p = sum(responses[u][i] for u in range(U)) / U
        p = min(max(p, 0.02), 0.98)
        b[i] = -math.log(p / (1 - p))
    # 预计算稀疏正响应索引（U×I 遍历只触碰 1 的位置，避免在 EM 内反复扫描 0 项）
    pos_items = [[i for i, v in enumerate(responses[u]) if v] for u in range(U)]
    pos_users = [[u for u in range(U) if responses[u][i]] for i in range(I)]
    logprior = [math.log(p) for p in prior]
    prev_ll = None
    it = 0
    for it in range(n_iter):
        # 预计算 logP / log1mP 与 base/delta
        base = [0.0] * K
        delta = []
        for i in range(I):
            ai, bi = a[i], b[i]
            di_row = [0.0] * K
            for k in range(K):
                p = _sigmoid(ai * (xs[k] - bi))
                if p < 1e-9:
                    p = 1e-9
                elif p > 1.0 - 1e-9:
                    p = 1.0 - 1e-9
                lq = math.log(1.0 - p)
                base[k] += lq
                di_row[k] = math.log(p) - lq
            delta.append(di_row)
        base_lp = [base[k] + logprior[k] for k in range(K)]
        post = []
        Nk = [0.0] * K
        total_ll = 0.0
        for u in range(U):
            ll = base_lp.copy()
            for i in pos_items[u]:
                di = delta[i]
                for k in range(K):
                    ll[k] += di[k]
            mx = max(ll)
            ex = [math.exp(v - mx) for v in ll]
            s = sum(ex)
            total_ll += mx + math.log(s)
            inv = 1.0 / s
            pu = [v * inv for v in ex]
            post.append(pu)
            for k in range(K):
                Nk[k] += pu[k]
        # M 步：每题 IRLS（仅累加答对用户后验）
        for i in range(I):
            rik = [0.0] * K
            for u in pos_users[i]:
                pu = post[u]
                for k in range(K):
                    rik[k] += pu[k]
            alpha = -a[i] * b[i]
            beta = a[i]
            for _ in range(12):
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
                if fix_a:
                    if h00 < 1e-12:
                        break
                    d0 = g0 / h00
                    alpha += d0
                    if abs(d0) < 1e-7:
                        break
                else:
                    det = h00 * h11 - h01 * h01
                    if abs(det) < 1e-12:
                        break
                    d0 = (h11 * g0 - h01 * g1) / det
                    d1 = (h00 * g1 - h01 * g0) / det
                    alpha += d0
                    beta += d1
                    if abs(d0) + abs(d1) < 1e-7:
                        break
            if fix_a:
                beta = fix_a
            else:
                beta = max(beta, 0.05)
            a[i] = beta
            b[i] = -alpha / beta
        if prev_ll is not None and abs(total_ll - prev_ll) < tol * abs(prev_ll):
            break
        prev_ll = total_ll
    # EAP 能力
    theta = [sum(post[u][k] * xs[k] for k in range(K)) for u in range(U)]
    ece = calibration_ece(responses, a, b, theta)
    return {"a": a, "b": b, "theta": theta, "ece": ece, "iterations": it + 1}


def calibration_ece(responses, a, b, theta, n_bins=10):
    U, I = len(responses), len(responses[0])
    bins = [[0, 0.0, 0.0] for _ in range(n_bins)]  # count, sum_pred, sum_correct
    for u in range(U):
        for i in range(I):
            p = _sigmoid(a[i] * (theta[u] - b[i]))
            idx = min(int(p * n_bins), n_bins - 1)
            bins[idx][0] += 1
            bins[idx][1] += p
            bins[idx][2] += responses[u][i]
    total = U * I
    ece = 0.0
    for cnt, sp, sc in bins:
        if cnt:
            ece += cnt / total * abs(sc / cnt - sp / cnt)
    return round(ece, 6)


def recovery_rmse(fitted, true):
    return round(math.sqrt(sum((f - t) ** 2 for f, t in zip(fitted, true)) / len(true)), 6)

def probability_rmse(responses, a, b, theta, true_a, true_b, true_theta):
    """模型输出尺度恢复误差：拟合 P 与真实生成 P 的 RMSE（概率尺度）。"""
    U, I = len(responses), len(responses[0])
    se = 0.0
    for u in range(U):
        for i in range(I):
            pf = _sigmoid(a[i] * (theta[u] - b[i]))
            pt = _sigmoid(true_a[i] * (true_theta[u] - true_b[i]))
            se += (pf - pt) ** 2
    return round(math.sqrt(se / (U * I)), 6)
