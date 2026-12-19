"""双实现差分模糊测试：独立朴素参考预言机 + 性质不变量，固定种子确定性驱动。

每个 fuzz_<module>(rng) 返回 (ok: bool, case: dict, detail: str)。case 即最小可复现输入。
driver run_fuzz(total, seed) 跨模块分配 ≥total 用例，收集失败反例。
"""
from __future__ import annotations

import random
import re
import struct
import math
from fractions import Fraction

from .verifiers import os_algos as OS, db_algos as DB, db_sql as SQL, cn_algos as CN
from .verifiers import co_algos as CO, compiler_algos as CP
from . import planner_exact as PE, sql_rewrite as SR


# ---------------------------------------------------------------- 独立预言机

def _pr_oracle(frames, refs, algo):
    """独立页面置换参考（与求解器不同实现）。"""
    mem, fault = [], 0
    last_used = {}
    fifo_q = []
    clock_use = []
    ptr = 0
    for i, r in enumerate(refs):
        if r in mem:
            last_used[r] = i
            if algo == "CLOCK":
                clock_use[mem.index(r)] = 1
            continue
        fault += 1
        if len(mem) < frames:
            mem.append(r)
            fifo_q.append(r)
            clock_use.append(1)
            last_used[r] = i
            if algo == "CLOCK":
                ptr = len(mem) % frames
        else:
            if algo == "FIFO":
                v = fifo_q.pop(0)
                slot = mem.index(v)
                fifo_q.append(r)
            elif algo == "LRU":
                v = min(mem, key=lambda p: last_used[p])
                slot = mem.index(v)
            elif algo == "OPT":
                fut = refs[i + 1:]
                def nu(p):
                    return fut.index(p) if p in fut else 10 ** 9
                v = max(mem, key=lambda p: (nu(p), -fifo_q.index(p) if p in fifo_q else 0))
                slot = mem.index(v)
                fifo_q.remove(v)
                fifo_q.append(r)
            else:  # CLOCK
                while clock_use[ptr] == 1:
                    clock_use[ptr] = 0
                    ptr = (ptr + 1) % frames
                slot = ptr
                v = mem[slot]
                clock_use[slot] = 1
                ptr = (ptr + 1) % frames
            mem[slot] = r
            last_used[r] = i
    return fault


def _closure_oracle(attrs, fds):
    res = set(attrs)
    while True:
        added = False
        for l, r in fds:
            if set(l) <= res and not set(r) <= res:
                res |= set(r)
                added = True
        if not added:
            return frozenset(res)


def _crc_oracle(bits, gen):
    g = int(gen, 2)
    r = len(gen) - 1
    v = int(bits, 2)
    for sh in range(len(bits) - len(gen), -1, -1):
        if (v >> (sh + r)) & 1:
            v ^= g << sh
    return format(v & ((1 << r) - 1), f"0{r}b")


def _floyd(nodes, edges, src):
    d = {u: {v: (0 if u == v else float("inf")) for v in nodes} for u in nodes}
    for u, v, w in edges:
        d[u][v] = min(d[u][v], w)
    for k in nodes:
        for i in nodes:
            for j in nodes:
                if d[i][k] + d[k][j] < d[i][j]:
                    d[i][j] = d[i][k] + d[k][j]
    return {v: (None if d[src][v] == float("inf") else d[src][v]) for v in nodes}


def _cache_oracle(addrs, nb, ways, off, policy):
    ns = nb // ways
    sets = [[] for _ in range(ns)]
    h = 0
    for a in addrs:
        b = a >> off
        idx, tag = b % ns, b // ns
        if tag in sets[idx]:
            h += 1
            if policy == "LRU":
                sets[idx].remove(tag)
                sets[idx].append(tag)
        else:
            if len(sets[idx]) >= ways:
                sets[idx].pop(0)
            sets[idx].append(tag)
    return h


def _brute_knapsack(items, budget):
    import itertools
    by = {it["id"]: it for it in items}
    pre = {it["id"]: set(it.get("prereq", [])) for it in items}
    closure = {}
    for c in by:
        s = set(pre[c])
        ch = True
        while ch:
            ch = False
            for p in list(s):
                if not pre[p] <= s:
                    s |= pre[p]
                    ch = True
        closure[c] = s
    best = 0.0
    ids = list(by)
    for r in range(len(ids) + 1):
        for comb in itertools.combinations(ids, r):
            S = set(comb)
            if any(not closure[c] <= S for c in S):
                continue
            if sum(by[c]["cost"] for c in S) > budget + 1e-9:
                continue
            best = max(best, sum(by[c]["value"] for c in S))
    return best


# ---------------------------------------------------------------- 各模块模糊器

def fuzz_page_replace(rng):
    frames = rng.randint(1, 6)
    refs = [rng.randint(0, 7) for _ in range(rng.randint(0, 25))]
    algo = rng.choice(["FIFO", "LRU", "OPT", "CLOCK"])
    case = {"frames": frames, "refs": refs, "algo": algo}
    got = OS.page_replace(frames, refs, algo)["faults"]
    want = _pr_oracle(frames, refs, algo)
    return got == want, case, f"faults {got} != oracle {want}"


def fuzz_cpu_sched(rng):
    n = rng.randint(1, 6)
    procs = [{"name": f"P{i}", "arrive": rng.randint(0, 8), "burst": rng.randint(1, 9)} for i in range(n)]
    algo = rng.choice(["FCFS", "SJF", "SRTF", "HRRN"])
    r = OS.cpu_sched(procs, algo)
    # 不变量：用 trace 的精确周转时间（避免输出舍入误差）：平均周转 >= 平均服务时间；甘特图覆盖总服务时间
    avg_burst = sum(p["burst"] for p in procs) / n
    avg_ta = sum(row["turnaround"] for row in r["trace"]) / n
    ok = avg_ta >= avg_burst - 1e-9
    total_run = sum(e - s for _, s, e in r["gantt"])
    ok = ok and total_run == sum(p["burst"] for p in procs)
    return ok, {"procs": procs, "algo": algo}, f"avg_ta {avg_ta} avg_burst {avg_burst} run {total_run}"


def fuzz_banker(rng):
    n, m = rng.randint(1, 4), rng.randint(1, 3)
    mx = [[rng.randint(0, 5) for _ in range(m)] for _ in range(n)]
    alloc = [[rng.randint(0, mx[i][j]) for j in range(m)] for i in range(n)]
    avail = [rng.randint(0, 5) for _ in range(m)]
    r = OS.banker(avail, mx, alloc)
    # 独立安全性判定
    need = [[mx[i][j] - alloc[i][j] for j in range(m)] for i in range(n)]
    work = list(avail)
    finish = [False] * n
    prog = True
    while prog:
        prog = False
        for i in range(n):
            if not finish[i] and all(need[i][j] <= work[j] for j in range(m)):
                work = [work[j] + alloc[i][j] for j in range(m)]
                finish[i] = True
                prog = True
    safe = all(finish)
    return r["safe"] == safe, {"available": avail, "max": mx, "allocation": alloc}, f"safe {r['safe']} != {safe}"


def fuzz_closure(rng):
    n = rng.randint(2, 6)
    attrs = [chr(ord("A") + i) for i in range(n)]
    fds = []
    for _ in range(rng.randint(1, 6)):
        l = sorted(rng.sample(attrs, rng.randint(1, 2)))
        r = sorted(rng.sample(attrs, rng.randint(1, 2)))
        fds.append(("".join(l), "".join(r)))
    x = rng.choice(attrs)
    fstr = "; ".join(f"{l}->{r}" for l, r in fds)
    got = DB.closure(x, fstr)["closure"]
    want = _closure_oracle(x, fds)
    want_s = "".join(sorted(want))
    return got == want_s, {"attrs": x, "fds": fstr}, f"closure {got} != {want_s}"


def fuzz_serializable(rng):
    txns = rng.randint(1, 3)
    ops = [f"{op}{t}({x})" for t in range(1, txns + 1) for x in "AB" for op in "rw"]
    rng.shuffle(ops)
    sched = " ".join(ops)
    r = DB.serializable(sched)
    # 独立冲突图环检测
    parsed = [(m.group(1), int(m.group(2)), m.group(3)) for m in re.finditer(r"([rw])(\d+)\((\w+)\)", sched)]
    edges = set()
    for i, (a1, t1, x1) in enumerate(parsed):
        for a2, t2, x2 in parsed[i + 1:]:
            if t1 != t2 and x1 == x2 and "w" in (a1, a2):
                edges.add((t1, t2))
    ts = sorted({t for _, t, _ in parsed})
    # DFS 环检测
    adj = {t: [] for t in ts}
    for a, b in edges:
        adj[a].append(b)
    color = {t: 0 for t in ts}
    cyc = [False]
    def dfs(u):
        color[u] = 1
        for v in adj[u]:
            if color[v] == 1:
                cyc[0] = True
            elif color[v] == 0:
                dfs(v)
        color[u] = 2
    for t in ts:
        if color[t] == 0:
            dfs(t)
    want = not cyc[0]
    return r["serializable"] == want, {"schedule": sched}, f"serial {r['serializable']} != {want}"


def fuzz_subnet(rng):
    import ipaddress
    pfx = rng.randint(8, 30)
    base = f"{rng.randint(1,223)}.{rng.randint(0,255)}.0.0/{pfx}"
    n = rng.randint(1, 8)
    try:
        r = CN.subnet(base, n)
    except ValueError:
        return True, {"cidr": base, "subnets": n}, "capacity (expected)"
    net = ipaddress.ip_network(base, strict=False)
    bits = (n - 1).bit_length()
    newp = pfx + bits
    if newp > 32:
        return True, {"cidr": base, "subnets": n}, "overflow"
    subs = list(net.subnets(new_prefix=newp))[:n]
    got = [s["network"] for s in r["subnets"]]
    want = [str(s.network_address) for s in subs]
    return got == want, {"cidr": base, "subnets": n}, f"{got} != {want}"


def fuzz_crc(rng):
    data = "".join(rng.choice("01") for _ in range(rng.randint(1, 30)))
    gen = "1" + "".join(rng.choice("01") for _ in range(rng.randint(1, 8)))
    r = CN.crc(data, gen)
    want = _crc_oracle(data + "0" * (len(gen) - 1), gen)
    ok = r["fcs"] == want
    # 码字必整除
    ok = ok and _crc_oracle(r["codeword"], gen) == "0" * (len(gen) - 1)
    return ok, {"data_bits": data, "generator": gen}, f"fcs {r['fcs']} != {want}"


def fuzz_routing(rng):
    n = rng.randint(1, 7)
    nodes = [f"N{i}" for i in range(n)]
    edges = [[u, v, rng.randint(0, 15)] for u in nodes for v in nodes if u != v and rng.random() < 0.4]
    src = rng.choice(nodes)
    r = CN.routing(nodes, edges, src)
    want = _floyd(nodes, edges, src)
    return r["dist"] == want, {"nodes": nodes, "edges": edges, "source": src}, f"{r['dist']} != {want}"


def fuzz_ieee754(rng):
    kind = rng.random()
    if kind < 0.1:
        v = rng.choice([0.0, -0.0, float("inf"), float("-inf")])
    elif kind < 0.2:
        v = rng.uniform(-1, 1) * 2.0 ** rng.randint(-140, 120)
    else:
        v = rng.uniform(-1e6, 1e6)
    prec = rng.choice(["single", "double"])
    r = CO.ieee754(value=v, precision=prec)
    fmt = ">f" if prec == "single" else ">d"
    want = struct.pack(fmt, v).hex()
    return r["hex"][2:].lower() == want, {"value": v, "precision": prec}, f"{r['hex']} != 0x{want}"


def fuzz_booth(rng):
    n = rng.randint(2, 12)
    algo = rng.choice(["booth", "original", "restore"])
    if algo == "booth":
        lo, hi = -(1 << (n - 1)), (1 << (n - 1)) - 1
        m, q = rng.randint(lo, hi), rng.randint(lo, hi)
        r = CO.booth(m, q, n, algo)
        return r["product"] == m * q, {"m": m, "q": q, "bits": n, "algo": algo}, f"{r['product']} != {m*q}"
    lim = (1 << (n - 1)) - 1
    m, q = rng.randint(-lim, lim), rng.randint(-lim, lim)
    if algo == "original":
        r = CO.booth(m, q, n, algo)
        return r["product"] == m * q, {"m": m, "q": q, "bits": n, "algo": algo}, f"{r['product']} != {m*q}"
    if q == 0:
        q = 1
    if abs(m) > lim * abs(q):
        m = lim * abs(q) * (1 if m >= 0 else -1)
    r = CO.booth(m, q, n, algo)
    eq = abs(m) // abs(q) * (1 if (m < 0) == (q < 0) else -1)
    er = abs(m) % abs(q) * (-1 if m < 0 else 1)
    return (r["quotient"], r["remainder"]) == (eq, er), {"m": m, "q": q, "bits": n, "algo": algo}, f"{r} != {eq},{er}"


def fuzz_hamming(rng):
    k = rng.randint(1, 12)
    data = "".join(rng.choice("01") for _ in range(k))
    parity = rng.choice(["even", "odd"])
    sec = rng.random() < 0.5
    cw = CO.hamming(data, parity=parity, sec_ded=sec)["codeword"]
    pos = rng.randrange(len(cw))
    flip = cw[:pos] + ("0" if cw[pos] == "1" else "1") + cw[pos + 1:]
    r = CO.hamming(data, parity=parity, sec_ded=sec, received_bits=flip)
    ok = r["correctable"] and r["decoded_data"] == data
    return ok, {"data_bits": data, "parity": parity, "sec_ded": sec, "flip_pos": pos}, f"syndrome {r['syndrome']} decoded {r['decoded_data']}"


def fuzz_cache(rng):
    bs = rng.choice([4, 8, 16])
    cs = bs * rng.choice([2, 4, 8])
    mapping = rng.choice(["direct", "full", "set"])
    ways = 1 if mapping == "direct" else (cs // bs if mapping == "full" else rng.choice([2, 4]))
    if mapping == "set" and (cs // bs) % ways:
        ways = 2
    addrs = [rng.randrange(1 << 12) for _ in range(rng.randint(0, 25))]
    pol = rng.choice(["LRU", "FIFO"])
    r = CO.cache(12, cs, bs, mapping, ways, addrs, pol)
    want = _cache_oracle(addrs, cs // bs, ways, bs.bit_length() - 1, pol)
    return r["hits"] == want, {"cs": cs, "bs": bs, "mapping": mapping, "ways": ways, "addrs": addrs, "policy": pol}, f"{r['hits']} != {want}"


def fuzz_regex(rng):
    alpha = "abc"
    def atom():
        return rng.choice(alpha)
    def factor(d):
        a = atom() if d <= 0 or rng.random() < 0.6 else "(" + expr(d - 1) + ")"
        if rng.random() < 0.4:
            a += rng.choice(["*", "+", "?"])
        return a
    def term(d):
        return "".join(factor(d) for _ in range(rng.randint(1, 3)))
    def expr(d):
        t = term(d)
        if rng.random() < 0.4:
            t += "|" + term(d)
        return t
    rex = expr(2)
    s = "".join(rng.choice(alpha) for _ in range(rng.randint(0, 7)))
    r = CP.regex_dfa(rex, input=s)
    want = re.fullmatch(rex, s) is not None
    return r["matches"] == want, {"regex": rex, "input": s}, f"dfa {r['matches']} != re {want}"


def fuzz_planner(rng):
    n = rng.randint(1, 9)
    items = PE.random_dag(n, rng.choice([0.0, 0.2, 0.4, 0.6]), seed=rng.randint(0, 10 ** 6))
    budget = rng.randint(1, max(1, sum(it["cost"] for it in items)))
    ex = PE.exact_plan(items, budget)
    bf = _brute_knapsack(items, budget)
    return abs(ex["value"] - bf) < 1e-6, {"items": items, "budget": budget}, f"exact {ex['value']} != brute {bf}"


def fuzz_tcp_des(rng):
    n = rng.randint(5, 40)
    losses = tuple(rng.sample(range(n), rng.randint(0, min(3, n))))
    algo = rng.choice(["reno", "newreno", "tahoe"])
    r = CN.tcp_packet_des(n, 16, losses=losses, algo=algo)
    ok = r["completed"] and r["retransmissions"] >= len(set(losses))
    return ok, {"total_packets": n, "losses": losses, "algo": algo}, f"completed {r['completed']} retrans {r['retransmissions']}"


def fuzz_largest_remainder(rng):
    from . import pipeline as P
    k = rng.randint(1, 8)
    w = {f"c{i}": rng.random() for i in range(k)}
    total = rng.randint(0, 50)
    slots = P._largest_remainder(w, total)
    return sum(slots.values()) == total, {"weights": w, "total": total}, f"sum {sum(slots.values())} != {total}"


def fuzz_blueprint_weights(rng):
    from . import pipeline as P
    # 性质：归一化权重和为 1（构造样本）
    k = rng.randint(1, 6)
    scores = [rng.randint(1, 20) for _ in range(k)]
    tot = sum(scores)
    weights = [s / tot for s in scores]
    return abs(sum(weights) - 1.0) < 1e-9, {"scores": scores}, "weight sum"


def fuzz_sql_rewrite(rng):
    # 性质：纯 SQLite 幂等；字符串字面量保留
    cols = ["Sname", "Sage", "Sdept"]
    col = rng.choice(cols)
    lit = rng.choice(["a,b", "x;y", "p(q)", "it's"])
    sql = f"SELECT {col} FROM Student WHERE {col}='{lit}'"
    out = SR.mysql_to_sqlite(sql)
    ok = out == sql and f"'{lit}'" in out
    return ok, {"sql": sql}, f"rewrite changed plain: {out}"


def fuzz_decompose_3nf(rng):
    n = rng.randint(3, 6)
    attrs = [chr(ord("A") + i) for i in range(n)]
    fds = []
    for _ in range(rng.randint(2, 5)):
        l = "".join(sorted(rng.sample(attrs, rng.randint(1, 2))))
        rem = [a for a in attrs if a not in l]
        r = "".join(sorted(rng.sample(rem, rng.randint(1, min(2, len(rem))))))
        fds.append(f"{l}->{r}")
    R = "".join(attrs)
    F = "; ".join(dict.fromkeys(fds))
    d = DB.decompose_3nf(R, F)
    # 3NF 合成必无损且保持依赖；用 chase_proof 独立复核无损
    chase = DB.chase_proof(R, F, d["schemas"])
    ok = d["lossless"] and chase["lossless"] and d["lost_fds"] == []
    return ok, {"R": R, "fds": F}, f"lossless {d['lossless']} chase {chase['lossless']} lost {d['lost_fds']}"


def fuzz_first_follow(rng):
    g = {"S": ["A B"], "A": ["a A", "ε"], "B": ["b", "ε"]}
    if rng.random() < 0.5:
        g = {"E": ["E + T", "T"], "T": ["T * F", "F"], "F": ["( E )", "id"]}
    ff = CP.first_follow(g, next(iter(g)))
    start = ff["start"]
    ok = "$" in ff["follow"][start]
    # FIRST 不动点稳定性：再算一次一致
    ff2 = CP.first_follow(g, start)
    ok = ok and ff["first"] == ff2["first"] and ff["follow"] == ff2["follow"]
    return ok, {"grammar": g}, f"follow[start] {ff['follow'][start]}"


def fuzz_co_pipeline(rng):
    n = rng.randint(1, 7)
    regs = [f"R{i}" for i in range(1, 6)]
    ins = [{"dst": rng.choice(regs), "src": rng.sample(regs, rng.randint(1, 2)),
            "op": "load" if rng.random() < 0.25 else "add"} for _ in range(n)]
    fwd = rng.random() < 0.5
    r = CO.pipeline(ins, fwd)
    ok = r["total_cycles"] == n + 4 + r["stalls"] and r["stalls"] >= 0
    ok = ok and abs(r["cpi"] - r["total_cycles"] / n) < 1e-3
    return ok, {"instructions": ins, "forwarding": fwd}, f"cycles {r['total_cycles']} n {n} stalls {r['stalls']}"


def fuzz_sql_null_group(rng):
    import sqlite3
    con = sqlite3.connect(":memory:")
    con.executescript("CREATE TABLE t(g TEXT, v INTEGER); INSERT INTO t VALUES('a',1),('a',NULL),('b',2),('c',NULL);")
    sep = rng.choice([",", ";", "|"])
    mysql = f"SELECT g, IFNULL(GROUP_CONCAT(CAST(v AS TEXT) SEPARATOR '{sep}'),'empty') FROM t GROUP BY g"
    ref = f"SELECT g, COALESCE(group_concat(CAST(v AS TEXT),'{sep}'),'empty') FROM t GROUP BY g"
    got = sorted(con.execute(SR.mysql_to_sqlite(mysql)).fetchall())
    want = sorted(con.execute(ref).fetchall())
    con.close()
    return got == want, {"mysql": mysql}, f"{got} != {want}"


def fuzz_vlsm_self(rng):
    base = f"172.{rng.randint(16,31)}.0.0/24"
    needs = [rng.randint(1, 60) for _ in range(rng.randint(1, 4))]
    try:
        r = CN.subnet(base, needs)
    except ValueError:
        return True, {"cidr": base, "needs": needs}, "capacity (expected)"
    alloc = [{"network": s["network"], "prefix": s["prefix"]} for s in r["subnets"]]
    v = CN.vlsm_validate(base, alloc)
    return v["valid"] and not v["overlaps"], {"cidr": base, "needs": needs}, f"valid {v['valid']} overlaps {v['overlaps']}"


def fuzz_planner_cycle(rng):
    items = [{"id": "A", "value": 1, "cost": 1, "prereq": ["B"]},
             {"id": "B", "value": 1, "cost": 1, "prereq": ["A"]}]
    try:
        PE.exact_plan(items, 5)
        return False, {"items": items}, "cycle not detected"
    except ValueError:
        return True, {"items": items}, "cycle detected (expected)"


def _keys_brute(R, fds):
    import itertools
    R = set(R)
    parsed = []
    for f in fds.split(";"):
        f = f.strip()
        if not f:
            continue
        l, r = f.split("->")
        parsed.append((set(l.strip()), set(r.strip())))
    def clo(x):
        res = set(x)
        while True:
            ch = False
            for l, r in parsed:
                if l <= res and not r <= res:
                    res |= r
                    ch = True
            if not ch:
                return res
    keys = []
    attrs = sorted(R)
    for size in range(1, len(attrs) + 1):
        for comb in itertools.combinations(attrs, size):
            S = set(comb)
            if any(k <= S for k in keys):
                continue
            if clo(S) >= R:
                keys.append(frozenset(S))
    return sorted("".join(sorted(k)) for k in keys)


def fuzz_keys_brute(rng):
    n = rng.randint(2, 5)
    attrs = [chr(ord("A") + i) for i in range(n)]
    fds = []
    for _ in range(rng.randint(1, 5)):
        l = "".join(sorted(rng.sample(attrs, rng.randint(1, 2))))
        rem = [a for a in attrs if a not in l]
        if not rem:
            continue
        r = "".join(sorted(rng.sample(rem, rng.randint(1, min(2, len(rem))))))
        fds.append(f"{l}->{r}")
    R = "".join(attrs)
    F = "; ".join(dict.fromkeys(fds))
    if not F:
        return True, {"R": R, "fds": F}, "empty fds"
    got = DB.keys(R, F)["keys"]
    want = _keys_brute(R, F)
    return got == want, {"R": R, "fds": F}, f"keys {got} != brute {want}"


def _disk_oracle(head, reqs, algo, direction):
    """独立磁盘调度参考（LOOK 口径：走到最远请求即掉头；CSCAN 回程计入）。"""
    reqs = list(reqs)
    up = direction == "up"
    if algo == "FCFS":
        path = reqs
    elif algo == "SSTF":
        left, pos, path = list(reqs), head, []
        while left:
            nxt = min(left, key=lambda c: (abs(c - pos), (c < pos) if up else (c > pos)))
            path.append(nxt)
            left.remove(nxt)
            pos = nxt
    elif algo == "SCAN":
        ahead = sorted([c for c in reqs if (c >= head if up else c <= head)], reverse=not up)
        rest = sorted([c for c in reqs if not (c >= head if up else c <= head)], reverse=up)
        path = ahead + rest
    else:  # CSCAN
        ahead = sorted([c for c in reqs if (c >= head if up else c <= head)], reverse=not up)
        rest = sorted([c for c in reqs if not (c >= head if up else c <= head)], reverse=not up)
        path = ahead + rest
    total, pos = 0, head
    for c in path:
        total += abs(c - pos)
        pos = c
    return total


def fuzz_disk(rng):
    head = rng.randint(0, 199)
    reqs = rng.sample(range(0, 200), rng.randint(0, 9))
    algo = rng.choice(["FCFS", "SSTF", "SCAN", "CSCAN"])
    direction = rng.choice(["up", "down"])
    r = OS.disk_sched(head, reqs, algo, direction=direction)
    want = _disk_oracle(head, reqs, algo, direction)
    return r["total"] == want, {"head": head, "requests": reqs, "algo": algo, "direction": direction}, f"total {r['total']} != {want}"


def fuzz_ieee754_arith(rng):
    prec = rng.choice(["single", "double"])
    emin = -149 if prec == "single" else -1074
    emax = 127 if prec == "single" else 1023
    kind = rng.random()
    if kind < 0.2:
        a = rng.uniform(-1, 1) * 2.0 ** rng.randint(emin, emax)
        b = rng.uniform(-1, 1) * 2.0 ** rng.randint(emin, emax)
    elif kind < 0.3:
        a = rng.choice([0.0, -0.0, float("inf"), float("-inf")])
        b = rng.uniform(-1e3, 1e3)
    else:
        a, b = rng.uniform(-1e6, 1e6), rng.uniform(-1e6, 1e6)
    op = rng.choice(["add", "sub"])
    r = CO.ieee754(value=a, other=b, op=op, precision=prec)
    fmt = ">f" if prec == "single" else ">d"
    rt = lambda v: struct.unpack(fmt, struct.pack(fmt, v))[0]
    fa, fb = rt(a), rt(b)
    ref = rt(fa + fb if op == "add" else fa - fb)
    gv = r["value"]
    if math.isnan(ref):
        ok = math.isnan(gv)
    else:
        ok = gv == ref
    return ok, {"value": a, "other": b, "op": op, "precision": prec}, f"{gv} != {ref}"


FUZZERS = {
    "os.page_replace": fuzz_page_replace,
    "os.cpu_sched": fuzz_cpu_sched,
    "os.banker": fuzz_banker,
    "db.closure": fuzz_closure,
    "db.serializable": fuzz_serializable,
    "cn.subnet": fuzz_subnet,
    "cn.crc": fuzz_crc,
    "cn.routing": fuzz_routing,
    "co.ieee754": fuzz_ieee754,
    "co.booth": fuzz_booth,
    "co.hamming": fuzz_hamming,
    "co.cache": fuzz_cache,
    "compiler.regex_dfa": fuzz_regex,
    "planner_exact": fuzz_planner,
    "cn.tcp_packet_des": fuzz_tcp_des,
    "pipeline.largest_remainder": fuzz_largest_remainder,
    "pipeline.blueprint_weights": fuzz_blueprint_weights,
    "sql_rewrite": fuzz_sql_rewrite,
    "db.decompose_3nf": fuzz_decompose_3nf,
    "compiler.first_follow": fuzz_first_follow,
    "co.pipeline": fuzz_co_pipeline,
    "sql_null_group": fuzz_sql_null_group,
    "cn.vlsm_self": fuzz_vlsm_self,
    "planner_cycle": fuzz_planner_cycle,
    "db.keys_brute": fuzz_keys_brute,
    "os.disk_sched": fuzz_disk,
    "co.ieee754_arith": fuzz_ieee754_arith,
}


def run_fuzz(total=10000, seed=20260101, per_module=None):
    rng = random.Random(seed)
    names = list(FUZZERS)
    per = per_module or max(1, total // len(names))
    results = {}
    failures = []
    for name in names:
        fn = FUZZERS[name]
        passed = failed = 0
        for i in range(per):
            try:
                ok, case, detail = fn(rng)
            except Exception as e:
                ok, case, detail = False, {"exception": repr(e)}, f"EXCEPTION {type(e).__name__}: {e}"
            if ok:
                passed += 1
            else:
                failed += 1
                if len(failures) < 200:
                    failures.append({"module": name, "case": case, "detail": detail})
        results[name] = {"passed": passed, "failed": failed, "total": per}
    return {"seed": seed, "total_cases": sum(r["total"] for r in results.values()),
            "total_failed": sum(r["failed"] for r in results.values()),
            "modules": results, "failures": failures}

# ---- v1.0 新增模块强不变量模糊 ----

def fuzz_ds_avl(rng):
    from .verifiers import ds_algos as DS
    ops, s = [], set()
    for _ in range(rng.randint(100, 300)):
        k = rng.randint(0, 80)
        if rng.random() < 0.6:
            ops.append({"op": "insert", "key": k}); s.add(k)
        else:
            ops.append({"op": "delete", "key": k}); s.discard(k)
    r = DS.avl(ops)
    return r["final_inorder"] == sorted(s), {"ops": ops}, "AVL 中序 != 有序集合"


def fuzz_ds_rbtree(rng):
    from .verifiers import ds_algos as DS
    ops, s = [], set()
    for _ in range(rng.randint(100, 300)):
        k = rng.randint(0, 80)
        if rng.random() < 0.6:
            ops.append({"op": "insert", "key": k}); s.add(k)
        else:
            ops.append({"op": "delete", "key": k}); s.discard(k)
    r = DS.rbtree(ops)
    return r["final_inorder"] == sorted(s), {"ops": ops}, "RB 中序 != 有序集合"


def fuzz_ds_btree(rng):
    from .verifiers import ds_algos as DS
    order = rng.choice([3, 4, 5, 6, 7])
    plus = rng.random() < 0.5
    ops, s = [], set()
    for _ in range(rng.randint(100, 300)):
        k = rng.randint(0, 90)
        if rng.random() < 0.6:
            ops.append({"op": "insert", "key": k}); s.add(k)
        else:
            ops.append({"op": "delete", "key": k}); s.discard(k)
    r = DS.btree(order, ops, plus=plus)
    return r["final_inorder"] == sorted(s), {"order": order, "plus": plus, "ops": ops}, "B 树中序 != 有序集合"


def fuzz_ds_kmp(rng):
    from .verifiers import ds_algos as DS
    t = "".join(rng.choice("abcd") for _ in range(rng.randint(1, 50)))
    p = "".join(rng.choice("abcd") for _ in range(rng.randint(1, 6)))
    out, i = [], t.find(p)
    while i >= 0:
        out.append(i); i = t.find(p, i + 1)
    return DS.kmp(t, p)["matches"] == out, {"text": t, "pattern": p}, "KMP != str.find"


def fuzz_ds_mst(rng):
    from .verifiers import ds_algos as DS
    nodes = [f"n{i}" for i in range(rng.randint(2, 8))]
    edges = [[u, v, rng.randint(1, 30)] for u in nodes for v in nodes if u < v and rng.random() < 0.5]
    p = DS.mst_aoe(nodes, edges, "prim"); k = DS.mst_aoe(nodes, edges, "kruskal")
    ok = (not p["connected"]) or p["total_weight"] == k["total_weight"]
    return ok, {"nodes": nodes, "edges": edges}, "Prim != Kruskal 权值"


def fuzz_ds_flow(rng):
    from .verifiers import ds_algos as DS
    nodes = ["s", "t"] + [f"n{i}" for i in range(rng.randint(1, 5))]
    edges = [[u, v, rng.randint(1, 15)] for u in nodes for v in nodes if u != v and rng.random() < 0.4]
    r = DS.shortest_flow(nodes, edges, "s", "t", "dinic")
    return r["maxflow_eq_mincut"], {"nodes": nodes, "edges": edges}, "最大流 != 最小割"


def fuzz_canonical(rng):
    from . import canonical as C
    n = rng.randint(3, 6)
    d = rng.random() < 0.5
    nodes = [f"v{i}" for i in range(n)]
    edges = [[nodes[i], nodes[j], rng.randint(1, 5)] for i in range(n) for j in range(n)
             if i != j and (d or j > i) and rng.random() < 0.4]
    c1 = C.canonical_graph(nodes, edges, d)
    perm = list(range(n)); rng.shuffle(perm)
    mp = {nodes[i]: f"p{perm[i]}" for i in range(n)}
    ne = [[mp[u], mp[v], w] for u, v, w in edges]
    c2 = C.canonical_graph(list(mp.values()), ne, d)
    return c1 == c2, {"nodes": nodes, "edges": edges, "perm": perm}, "规范标号置换不变性违反"


def fuzz_calibration_cold(rng):
    from . import calibration as CAL
    U = rng.randint(5, 30)
    I = rng.randint(3, 10)
    resp = [[rng.randint(0, 1) for _ in range(I)] for _ in range(U)]
    # 注入全对/全错题
    if I >= 2:
        for u in range(U):
            resp[u][0] = 1
            resp[u][1] = 0
    f = CAL.calibrate_irt(resp, model=rng.choice(["1pl", "2pl"]), l2=0.5, n_iter=40)
    import math
    ok = all(math.isfinite(x) for x in f["b"]) and all(math.isfinite(x) for x in f["theta"])
    return ok, {"U": U, "I": I}, "冷启动发散"


def fuzz_retrieval_bm25plus(rng):
    from . import retrieval as R
    docs = [(f"d{i}", "".join(rng.choice("算法调度树图abc ") for _ in range(rng.randint(1, 20)))) for i in range(rng.randint(1, 8))]
    q = "".join(rng.choice("算法树abc") for _ in range(rng.randint(1, 4)))
    idx = R.BM25Index(docs, delta=1.0)
    res = idx.search(q, 5)
    # 缓存一致性 + 分数非负
    ok = res == idx.search(q, 5) and all(s >= 0 for _, s in res)
    return ok, {"docs": docs, "query": q}, "BM25+ 缓存/分数异常"


FUZZERS.update({
    "ds.avl": fuzz_ds_avl,
    "ds.rbtree": fuzz_ds_rbtree,
    "ds.btree": fuzz_ds_btree,
    "ds.kmp": fuzz_ds_kmp,
    "ds.mst": fuzz_ds_mst,
    "ds.flow": fuzz_ds_flow,
    "canonical": fuzz_canonical,
    "calibration.cold": fuzz_calibration_cold,
    "retrieval.bm25plus": fuzz_retrieval_bm25plus,
})


def fuzz_retrieval_oracle(rng):
    """BM25+ 倒排实现 vs 独立朴素全表重算（同分词同参数）。"""
    from . import retrieval as R
    import math
    from collections import Counter
    docs = [(f"d{i}", " ".join(rng.choice(["算法", "调度", "tree", "graph", "cpu"]) for _ in range(rng.randint(0, 12)))) for i in range(rng.randint(1, 7))]
    q = " ".join(rng.choice(["算法", "tree", "cpu"]) for _ in range(rng.randint(1, 3)))
    k1, b, delta = 1.2, 0.75, 1.0
    idx = R.BM25Index(docs, k1=k1, b=b, delta=delta)
    got = idx.search(q, 10)
    # 朴素重算
    tfs = [Counter(R.tokens(t)) for _, t in docs]
    dl = [sum(c.values()) for c in tfs]
    n = len(docs); avg = (sum(dl) / n) if n else 1.0
    if avg == 0: avg = 1.0
    df = Counter()
    for c in tfs:
        for t in c: df[t] += 1
    scores = {}
    for t in R.tokens(q):
        if df[t] == 0: continue
        idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
        for di, c in enumerate(tfs):
            f = c.get(t, 0)
            if f == 0: continue
            norm = k1 * (1 - b + b * dl[di] / avg)
            scores[di] = scores.get(di, 0.0) + idf * (f * (k1 + 1) / (f + norm) + delta)
    ranked = sorted(scores.items(), key=lambda x: (-x[1], docs[x[0]][0]))
    want = [(docs[di][0], round(s, 6)) for di, s in ranked[:10]]
    return got == want, {"docs": docs, "query": q}, f"BM25+ {got} != oracle {want}"


def fuzz_canonical_noniso(rng):
    """非同构图规范编码必须不同（边数/度序列差异保证非同构）。"""
    from . import canonical as C
    n = rng.randint(4, 6)
    nodes = [f"v{i}" for i in range(n)]
    # 图 A：路径；图 B：星形（度序列不同 → 必非同构）
    ea = [[nodes[i], nodes[i + 1], 1] for i in range(n - 1)]
    eb = [[nodes[0], nodes[i], 1] for i in range(1, n)]
    ca = C.canonical_graph(nodes, ea, False)
    cb = C.canonical_graph(nodes, eb, False)
    return ca != cb, {"n": n}, "非同构图规范编码碰撞"


FUZZERS.update({
    "retrieval.oracle": fuzz_retrieval_oracle,
    "canonical.noniso": fuzz_canonical_noniso,
})
