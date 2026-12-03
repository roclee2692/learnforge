"""确定性合成大规模数据集（性能剖析用）。

固定种子生成：500 知识点先修 DAG、5000 道参数化/计算题、200 名学习者。
IRT 标定用稠密作答矩阵：200 学习者 × 200 题 = 40000 条记录，由已知 2PL 参数生成（供参数恢复验证）。
"""
from __future__ import annotations

import math
import random


def synth_concepts(n=500, seed=1):
    rng = random.Random(seed)
    concepts = []
    for j in range(n):
        pre = [f"K{i}" for i in range(j) if rng.random() < 0.02]
        concepts.append({"id": f"K{j}", "value": rng.randint(1, 100),
                         "cost": rng.randint(1, 30), "prereq": pre})
    return concepts


def synth_questions(n=5000, seed=2):
    """轻量题目记录（含词元文本，供 BM25/RRF 检索与去重）。"""
    rng = random.Random(seed)
    topics = ["调度", "银行家", "页面置换", "死锁", "子网", "路由", "拥塞", "闭包", "范式", "分解",
              "流水线", "缓存", "海明", "浮点", "文法", "语法", "寄存器", "优化", "索引", "事务"]
    qs = []
    for i in range(n):
        t = rng.choice(topics)
        t2 = rng.choice(topics)
        nums = " ".join(str(rng.randint(0, 999)) for _ in range(3))
        qs.append({"id": "q%05d" % i, "pack": "syn",
                   "stem": f"关于{t}与{t2}的计算题：参数 {nums}，求{t}的最优解。",
                   "concept": [f"K{rng.randint(0, 499)}"], "type": "calc",
                   "score": rng.randint(2, 10)})
    return qs


def synth_irt(n_learners=200, n_items=200, seed=3):
    """已知 2PL 参数生成稠密作答矩阵。返回 (responses, true_a, true_b, true_theta)。"""
    rng = random.Random(seed)
    true_a = [round(rng.uniform(0.6, 2.0), 4) for _ in range(n_items)]
    true_b = [round(rng.uniform(-2.0, 2.0), 4) for _ in range(n_items)]
    true_theta = [round(rng.gauss(0, 1), 4) for _ in range(n_learners)]
    responses = []
    for u in range(n_learners):
        row = []
        for i in range(n_items):
            p = 1.0 / (1.0 + math.exp(-true_a[i] * (true_theta[u] - true_b[i])))
            row.append(1 if rng.random() < p else 0)
        responses.append(row)
    return responses, true_a, true_b, true_theta


def synth_attempts(n_learners=200, per=200, seed=4):
    """200 学习者 × 200 条作答记录（共 40000），用于 mastery/统计链路。"""
    rng = random.Random(seed)
    recs = []
    for u in range(n_learners):
        for j in range(per):
            recs.append({"t": f"2026-01-{(j % 28) + 1:02d}T10:00", "q": "q%05d" % rng.randint(0, 4999),
                         "mode": "quiz", "correct": rng.random() < 0.6,
                         "score": round(rng.random(), 2), "hints_used": rng.randint(0, 2),
                         "learner": f"U{u}"})
    return recs