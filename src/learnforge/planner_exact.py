"""精确最优学习规划求解器：先修 DAG 依赖 + 时间预算约束的最大效用子集（Precedence-Constrained Knapsack）。

问题：每个知识点有效用 value≥0 与时间成本 cost>0，先修关系 prereq。选一个“先修闭包”子集
（选 X 必须选其全部传递先修），使总效用最大且总成本 ≤ budget。

求解：拓扑序上的分支定界（B&B），用剩余可选物品的分数背包松弛作上界剪枝；
小图启用 (index, 已选集合) 记忆化（状态压缩 DP）保证精确；大图支持 time_limit 的 anytime
求解并返回全局上界与最优差距。保留启发式 greedy_plan 供对比（不替代 human_skill 的规划器）。
"""
from __future__ import annotations

import time
from fractions import Fraction


def _validate(items, budget):
    if not isinstance(items, (list, tuple)):
        raise ValueError("items 必须是列表")
    if not isinstance(budget, (int, float)) or budget < 0:
        raise ValueError("budget 必须是非负数")
    ids = [it["id"] for it in items]
    if len(set(ids)) != len(ids):
        raise ValueError("知识点 id 不能重复")
    idset = set(ids)
    for it in items:
        if not isinstance(it.get("value"), (int, float)) or it["value"] < 0:
            raise ValueError(f"{it['id']} 的 value 必须非负")
        if not isinstance(it.get("cost"), (int, float)) or it["cost"] <= 0:
            raise ValueError(f"{it['id']} 的 cost 必须为正")
        for p in it.get("prereq", []):
            if p not in idset:
                raise ValueError(f"{it['id']} 的先修 {p} 不在 items 里")
            if p == it["id"]:
                raise ValueError(f"{it['id']} 不能以自身为先修")
    return idset


def _topo_and_closure(items):
    by_id = {it["id"]: it for it in items}
    prereq = {it["id"]: set(it.get("prereq", [])) for it in items}
    # 环检测 + Kahn 拓扑（平局按 id）
    indeg = {k: len(v) for k, v in prereq.items()}
    ready = sorted(k for k in indeg if indeg[k] == 0)
    order = []
    while ready:
        c = ready.pop(0)
        order.append(c)
        for other in sorted(prereq):
            if c in prereq[other]:
                indeg[other] -= 1
                if indeg[other] == 0:
                    ready.append(other)
                    ready.sort()
    if len(order) != len(items):
        raise ValueError("先修关系含环，无法拓扑排序")
    # 传递先修闭包
    closure = {}
    for c in order:
        s = set(prereq[c])
        for p in prereq[c]:
            s |= closure[p]
        closure[c] = s
    descendants = {c: set() for c in order}
    for c in order:
        for p in closure[c]:
            descendants[p].add(c)
    return order, by_id, closure, descendants


def _frac_bound(cand, budget_left):
    """分数背包上界：cand=[(value,cost)]，按性价比降序贪心填剩余预算（松弛先修约束→上界）。"""
    if budget_left <= 0:
        return 0.0
    ratio = sorted(cand, key=lambda vc: -(vc[0] / vc[1]))
    total = 0.0
    left = budget_left
    for v, c in ratio:
        if c <= left:
            total += v
            left -= c
        else:
            total += v * (left / c)
            break
    return total


def exact_plan(items, budget, *, time_limit=None, node_limit=None, use_memo=True):
    """精确（或 anytime）求解先修约束背包。

    返回 selected/value/cost/optimal/upper_bound/nodes_explored/time_s/gap。
    time_limit/node_limit 触发时 optimal=False，upper_bound 为全局上界（根松弛与搜索前沿最大值）。
    """
    _validate(items, budget)
    if not items:
        return {"selected": [], "value": 0.0, "cost": 0.0, "optimal": True,
                "upper_bound": 0.0, "nodes_explored": 0, "time_s": 0.0, "gap": 0.0}
    order, by_id, closure, descendants = _topo_and_closure(items)
    n = len(order)
    idx = {c: i for i, c in enumerate(order)}
    val = [by_id[c]["value"] for c in order]
    cost = [by_id[c]["cost"] for c in order]
    pre_mask = [frozenset(idx[p] for p in closure[c]) for c in order]
    desc_mask = [frozenset(idx[d] for d in descendants[c]) for c in order]

    t0 = time.perf_counter()
    deadline = t0 + time_limit if time_limit else None
    best_val = 0.0
    best_sel = frozenset()
    nodes = 0
    aborted = False
    memo = {}
    global_ub = _frac_bound([(val[i], cost[i]) for i in range(n)], budget)

    def available(i, sel):
        return pre_mask[i] <= sel

    def bound(i, sel, v, c):
        # 上界松弛掉先修约束：所有未选剩余物品都可能入选（含需先选先修的物品），
        # 分数背包给出 ≥ 真实最优完成值的上界；若只算当前可用物品会低估而误剪。
        cand = [(val[j], cost[j]) for j in range(i, n) if j not in sel]
        return v + _frac_bound(cand, budget - c)

    import sys
    sys.setrecursionlimit(max(10000, n * 4 + 1000))

    def dfs(i, sel, v, c):
        nonlocal best_val, best_sel, nodes, aborted, global_ub
        if aborted:
            return
        nodes += 1
        if deadline and nodes % 256 == 0 and time.perf_counter() > deadline:
            aborted = True
            return
        if node_limit and nodes > node_limit:
            aborted = True
            return
        if v > best_val:
            best_val, best_sel = v, sel
        if i == n:
            return
        ub = bound(i, sel, v, c)
        if ub > global_ub:
            global_ub = ub
        if ub <= best_val + 1e-12:
            return
        key = (i, sel)
        if use_memo and not deadline and not node_limit:
            prev = memo.get(key)
            if prev is not None and prev >= ub - 1e-12:
                return
        # 分支 1：选 i（若先修满足且预算够）
        if available(i, sel) and c + cost[i] <= budget + 1e-12:
            dfs(i + 1, sel | {i}, v + val[i], c + cost[i])
        # 分支 2：不选 i（其后代因先修缺失自动不可选，由 available 判定）
        if not aborted:
            dfs(i + 1, sel, v, c)
        if use_memo and not deadline and not node_limit and not aborted:
            memo[key] = ub

    dfs(0, frozenset(), 0.0, 0.0)
    elapsed = time.perf_counter() - t0
    selected = sorted(order[i] for i in best_sel)
    total_cost = sum(by_id[s]["cost"] for s in selected)
    optimal = not aborted
    ub = best_val if optimal else global_ub
    gap = (ub - best_val) / ub if ub > 0 else 0.0
    return {"selected": selected, "value": round(best_val, 6), "cost": round(total_cost, 6),
            "optimal": optimal, "upper_bound": round(ub, 6), "nodes_explored": nodes,
            "time_s": round(elapsed, 6), "gap": round(gap, 6)}


def greedy_plan(items, budget):
    """启发式：迭代挑选先修已满足、性价比最高且预算可容的物品（可行但未必最优）。"""
    _validate(items, budget)
    by_id = {it["id"]: it for it in items}
    _, _, closure, _ = _topo_and_closure(items)
    selected = set()
    cost_used = 0.0
    while True:
        cand = [it for it in items if it["id"] not in selected
                and closure[it["id"]] <= selected
                and cost_used + it["cost"] <= budget + 1e-12]
        if not cand:
            break
        pick = max(cand, key=lambda it: (it["value"] / it["cost"], -it["cost"], it["id"]))
        selected.add(pick["id"])
        cost_used += pick["cost"]
    return {"selected": sorted(selected), "value": round(sum(by_id[s]["value"] for s in selected), 6),
            "cost": round(cost_used, 6)}


def random_dag(n, density, seed):
    """生成随机先修 DAG：节点 0..n-1，先修只指向更早节点（保证无环），密度 density。"""
    import random
    rng = random.Random(seed)
    items = []
    for j in range(n):
        pre = [i for i in range(j) if rng.random() < density]
        items.append({"id": f"C{j}", "value": rng.randint(1, 100),
                      "cost": rng.randint(1, 30), "prereq": [f"C{i}" for i in pre]})
    return items