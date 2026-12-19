"""计算机网络计算题的确定性求解器。

每个函数返回 dict：关键答案字段 + trace（逐步过程，用于讲解）。
口径约定写在参数与文档里：
- cn.subnet：等长子网数允许任意正整数（向上取 2 的幂个子网，返回前 n 个）；
  VLSM 按主机需求从大到小顺序分配；/31、/32 的可用主机数按 max(2^h - 2, 0) 计。
- cn.crc：模 2 除法，FCS 宽度 = 生成多项式位数 - 1；生成串必须以 1 开头、长度 >= 2。
- cn.sliding_window：确认帧发送时延忽略不计；周期 = t_trans + RTT；
  有效窗口受 seq_bits 限制时自动截断到 max_window，利用率截断到 <= 1.0。
- cn.routing：edges 是有向边 [u, v, w]（无向链路请写两条）；
  dijkstra 平局按节点名字典序；dv 是同步 Bellman-Ford 迭代，第 |V| 轮仍能改进即判负环。
- cn.tcp_congestion：事件按“传输轮次”计；慢开始每轮 cwnd 加倍、增长到 ssthresh 即转拥塞避免；
  拥塞避免每轮 +1；timeout：ssthresh = max(cwnd//2, 1)、cwnd = 1；
  3dup：reno 快恢复 cwnd = 新 ssthresh，tahoe 与 timeout 相同（口径显式区分）。
"""
from __future__ import annotations

import heapq
from fractions import Fraction


def _pos_int(x, what: str, minimum: int = 1) -> int:
    if isinstance(x, bool) or not isinstance(x, int) or x < minimum:
        raise ValueError(f"{what} 必须是 >= {minimum} 的整数，收到 {x!r}")
    return x


def _frac(x, what: str) -> Fraction:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise ValueError(f"{what} 必须是数值，收到 {x!r}")
    return Fraction(str(x))


def _r6(x: Fraction) -> float:
    return round(float(x), 6)


# ---------------------------------------------------------------- 子网划分

def _ip_to_int(s: str) -> int:
    parts = s.split(".")
    if len(parts) != 4:
        raise ValueError(f"IPv4 地址必须是 4 段点分十进制：{s!r}")
    v = 0
    for p in parts:
        if not p.isdigit() or not 0 <= int(p) <= 255:
            raise ValueError(f"IPv4 地址段非法：{p!r}（在 {s!r} 中）")
        v = v * 256 + int(p)
    return v


def _int_to_ip(v: int) -> str:
    return ".".join(str((v >> shift) & 255) for shift in (24, 16, 8, 0))


def _parse_cidr(cidr: str) -> tuple:
    if not isinstance(cidr, str) or cidr.count("/") != 1:
        raise ValueError(f"CIDR 应形如 192.168.1.0/24，收到 {cidr!r}")
    ip_s, pfx_s = cidr.split("/")
    addr = _ip_to_int(ip_s.strip())
    if not pfx_s.strip().isdigit():
        raise ValueError(f"前缀长度必须是 0~32 的整数：{pfx_s!r}")
    prefix = int(pfx_s)
    if not 0 <= prefix <= 32:
        raise ValueError(f"前缀长度必须在 0~32 之间，收到 {prefix}")
    mask = ((1 << 32) - 1) ^ ((1 << (32 - prefix)) - 1)
    return addr & mask, prefix


def _subnet_entry(network: int, prefix: int, rfc3021: bool = False) -> dict:
    size = 1 << (32 - prefix)
    broadcast = network + size - 1
    mask = ((1 << 32) - 1) ^ ((1 << (32 - prefix)) - 1)
    if rfc3021 and prefix == 31:
        usable, first, last = 2, network, broadcast          # RFC 3021 点对点：两地址皆可用
    elif rfc3021 and prefix == 32:
        usable, first, last = 1, network, network            # /32 主机路由
    else:
        usable = max(size - 2, 0)
        first = network + 1 if usable else None
        last = broadcast - 1 if usable else None
    return {"network": _int_to_ip(network), "broadcast": _int_to_ip(broadcast),
            "prefix": prefix, "mask": _int_to_ip(mask),
            "first_host": _int_to_ip(first) if first is not None else None,
            "last_host": _int_to_ip(last) if last is not None else None,
            "usable_hosts": usable}


def _host_bits(h: int, rfc3021: bool) -> int:
    if rfc3021 and h == 1:
        return 0
    if rfc3021 and h == 2:
        return 1
    return (h + 1).bit_length()


def subnet(cidr: str, subnets: int | list, rfc3021: bool = False) -> dict:
    """IPv4 子网划分 / CIDR / VLSM。

    subnets 为正整数 n：等长划分，借 ceil(log2(n)) 位，返回前 n 个子网；
    subnets 为主机需求列表 [h1, h2, ...]：VLSM，按需求从大到小顺序分配，
    每个子网容纳 h 台主机需要 2^k - 2 >= h。容量超限抛 ValueError。
    rfc3021=True：/31 点对点 2 可用地址、/32 单地址（VLSM 中 h=2→/31、h=1→/32）。
    给定地址的主机位若非零，先归零到网络地址（在 trace 里注明）。
    """
    base, prefix = _parse_cidr(cidr)
    block_size = 1 << (32 - prefix)
    trace = [{"step": 0, "note": f"地址块 {_int_to_ip(base)}/{prefix}，共 {block_size} 个地址"}]
    raw_ip = cidr.split("/")[0].strip()
    if _ip_to_int(raw_ip) != base:
        trace.append({"step": 1, "note": f"{raw_ip} 的主机位非零，按网络地址 {_int_to_ip(base)} 处理"})
    out = {"cidr": f"{_int_to_ip(base)}/{prefix}", "network": _int_to_ip(base), "prefix": prefix,
           "rfc3021": bool(rfc3021)}
    if isinstance(subnets, int) and not isinstance(subnets, bool):
        _pos_int(subnets, "subnets")
        bits = (subnets - 1).bit_length()
        new_prefix = prefix + bits
        if new_prefix > 32:
            raise ValueError(f"容量超限：/{prefix} 借 {bits} 位后超过 /32，放不下 {subnets} 个子网")
        size = 1 << (32 - new_prefix)
        entries = []
        for i in range(subnets):
            e = _subnet_entry(base + i * size, new_prefix, rfc3021)
            entries.append(e)
            trace.append({"step": len(trace), "subnet": i + 1, "network": e["network"],
                          "prefix": new_prefix, "usable_hosts": e["usable_hosts"]})
        out.update({"mode": "fixed", "borrowed_bits": bits, "subnets": entries, "trace": trace})
        return out
    if not isinstance(subnets, (list, tuple)) or not subnets:
        raise ValueError("subnets 必须是正整数（等长划分）或非空主机需求列表（VLSM）")
    needs = list(subnets)
    for h in needs:
        _pos_int(h, "VLSM 主机需求")
    order = sorted(range(len(needs)), key=lambda i: (-needs[i], i))
    cursor, entries = base, []
    for i in order:
        h = needs[i]
        host_bits = _host_bits(h, rfc3021)
        new_prefix = 32 - host_bits
        size = 1 << host_bits
        if new_prefix < prefix:
            raise ValueError(f"容量超限：需求 {h} 台主机需要 /{new_prefix}，超出地址块 /{prefix}")
        if cursor + size > base + block_size:
            raise ValueError(f"容量超限：分配到需求 {h} 时已超出地址块 {_int_to_ip(base)}/{prefix}")
        e = dict(_subnet_entry(cursor, new_prefix, rfc3021), need=h)
        entries.append(e)
        trace.append({"step": len(trace), "need": h, "network": e["network"],
                      "prefix": new_prefix, "usable_hosts": e["usable_hosts"]})
        cursor += size
    out.update({"mode": "vlsm", "subnets": entries, "trace": trace})
    return out


def vlsm_validate(cidr: str, allocations: list) -> dict:
    """VLSM 最优无碎片子网划分校验器：重叠检测 + 对齐 + 块内包含 + 浪费证明。

    allocations: [{"network": "x.x.x.x", "prefix": p}, ...] 或 [(network, prefix), ...]。
    返回 valid、overlaps、misaligned、out_of_block、used/wasted 地址数与逐步证明 trace。
    浪费 = 块大小 − 各子网大小之和；无碎片当且仅当各子网对齐、互不重叠且总浪费为对齐间隙之和。
    """
    base, prefix = _parse_cidr(cidr)
    block_size = 1 << (32 - prefix)
    block_end = base + block_size
    spans = []
    for a in allocations:
        if isinstance(a, dict):
            net_s, pfx = a["network"], a["prefix"]
        else:
            net_s, pfx = a
        net = _ip_to_int(net_s)
        if isinstance(pfx, bool) or not isinstance(pfx, int) or not 0 <= pfx <= 32:
            raise ValueError(f"前缀非法：{pfx!r}")
        size = 1 << (32 - pfx)
        spans.append({"network": net_s, "prefix": pfx, "start": net, "end": net + size, "size": size})
    overlaps, misaligned, out_of_block = [], [], []
    for s in spans:
        if s["start"] % s["size"] != 0:
            misaligned.append(s["network"] + "/" + str(s["prefix"]))
        if s["start"] < base or s["end"] > block_end:
            out_of_block.append(s["network"] + "/" + str(s["prefix"]))
    ordered = sorted(spans, key=lambda s: (s["start"], s["end"]))
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            a, b = ordered[i], ordered[j]
            if a["start"] < b["end"] and b["start"] < a["end"]:
                overlaps.append([a["network"] + "/" + str(a["prefix"]),
                                 b["network"] + "/" + str(b["prefix"])])
    used = sum(s["size"] for s in spans)
    wasted = block_size - used
    valid = not overlaps and not misaligned and not out_of_block and wasted >= 0
    trace = [{"step": "block", "cidr": f"{_int_to_ip(base)}/{prefix}", "size": block_size},
             {"step": "spans", "count": len(spans), "used_addresses": used},
             {"step": "overlap_check", "overlaps": overlaps},
             {"step": "alignment_check", "misaligned": misaligned},
             {"step": "containment_check", "out_of_block": out_of_block},
             {"step": "waste_proof", "block_size": block_size, "used": used,
              "wasted": wasted, "note": "浪费 = 块大小 − Σ子网大小；非负且无重叠/越界/失对齐即合法划分"}]
    return {"valid": valid, "overlaps": overlaps, "misaligned": misaligned,
            "out_of_block": out_of_block, "used_addresses": used, "wasted_addresses": wasted,
            "block_size": block_size, "num_subnets": len(spans), "trace": trace}


# ---------------------------------------------------------------- CRC

def _check_bits(s, what: str) -> str:
    if not isinstance(s, str) or not s or any(c not in "01" for c in s):
        raise ValueError(f"{what} 必须是非空的 0/1 比特串，收到 {s!r}")
    return s


def _mod2div(dividend: str, gen: str) -> tuple:
    """模 2 除法：返回 (余数（宽度 len(gen)-1）, 分步 trace)。"""
    r = len(gen) - 1
    if len(dividend) < len(gen):
        return dividend.zfill(r), [{"step": 1, "note": "被除数位数不足，余数即被除数本身"}]
    acc = list(dividend)
    steps = []
    for i in range(len(dividend) - r):
        before = "".join(acc[i:i + len(gen)])
        xor = gen if acc[i] == "1" else "0" * len(gen)
        if acc[i] == "1":
            for j in range(len(gen)):
                acc[i + j] = "0" if acc[i + j] == gen[j] else "1"
        steps.append({"step": len(steps) + 1, "bit_pos": i, "window": before,
                      "xor": xor, "result": "".join(acc[i:i + len(gen)])})
    return "".join(acc[-r:]), steps


def crc(data_bits: str, generator: str, received_bits: str | None = None) -> dict:
    """CRC 循环冗余校验：模 2 除法编码与检错。

    返回 fcs（帧检验序列）、codeword（数据 + FCS）、remainder（编码除法余数，等于 FCS）。
    传入 received_bits 时另返回 received_remainder 与 error_detected（余数非零即检出错误）。
    """
    _check_bits(data_bits, "data_bits")
    _check_bits(generator, "generator")
    if len(generator) < 2 or generator[0] != "1":
        raise ValueError("generator 长度至少 2 且最高位必须为 1")
    r = len(generator) - 1
    fcs, steps = _mod2div(data_bits + "0" * r, generator)
    out = {"fcs": fcs, "codeword": data_bits + fcs, "remainder": fcs, "trace": steps}
    if received_bits is not None:
        _check_bits(received_bits, "received_bits")
        rem, rsteps = _mod2div(received_bits, generator)
        out.update({"received_remainder": rem, "error_detected": rem != "0" * r,
                    "received_trace": rsteps})
    return out


# ---------------------------------------------------------------- 滑动窗口利用率

def sliding_window(frame_bits: int, bandwidth_bps: float, rtt_s: float, window_size: int = 1,
                   protocol: str = "GBN", seq_bits: int | None = None) -> dict:
    """停等 / GBN / SR 信道利用率。

    t_trans = 帧长 / 带宽；t_prop = RTT / 2；确认帧发送时延忽略。
    utilization = min(1, W_eff * t_trans / (t_trans + RTT))。
    seq_bits 给定时校验窗口上限：GBN <= 2^n - 1，SR <= 2^(n-1)，停等 = 1；
    超限时自动截断到 max_window 并在返回值里说明。
    """
    proto = str(protocol).upper().replace("-", "_")
    if proto in ("SW", "SAW", "STOP_WAIT", "STOP_AND_WAIT"):
        proto = "SW"
    if proto not in ("SW", "GBN", "SR"):
        raise ValueError(f"protocol 只能是 SW / GBN / SR，收到 {protocol!r}")
    _pos_int(frame_bits, "frame_bits")
    bw = _frac(bandwidth_bps, "bandwidth_bps")
    rtt = _frac(rtt_s, "rtt_s")
    if bw <= 0:
        raise ValueError("bandwidth_bps 必须为正")
    if rtt < 0:
        raise ValueError("rtt_s 不能为负")
    _pos_int(window_size, "window_size")
    if proto == "SW" and window_size != 1:
        raise ValueError("停等协议的窗口只能是 1")
    max_window = None
    if seq_bits is not None:
        _pos_int(seq_bits, "seq_bits")
        max_window = 1 if proto == "SW" else (2 ** seq_bits - 1 if proto == "GBN" else 2 ** (seq_bits - 1))
    effective = window_size if max_window is None else min(window_size, max_window)
    t_trans = Fraction(frame_bits) / bw
    cycle = t_trans + rtt
    util = min(Fraction(1), effective * t_trans / cycle)
    formula = (f"min(1, {effective}×{_r6(t_trans)} / ({_r6(t_trans)} + {_r6(rtt)})) = {round(float(util), 4)}")
    trace = [{"step": 1, "t_trans_s": _r6(t_trans), "t_prop_s": _r6(rtt / 2)},
             {"step": 2, "cycle_s": _r6(cycle), "effective_window": effective},
             {"step": 3, "utilization": round(float(util), 4)}]
    out = {"protocol": proto, "t_trans": _r6(t_trans), "t_prop": _r6(rtt / 2),
           "window_size": window_size, "effective_window": effective, "max_window": max_window,
           "utilization": round(float(util), 4), "formula": formula, "trace": trace}
    if max_window is not None and window_size > max_window:
        out["note"] = f"窗口 {window_size} 超过 {proto} 在 seq_bits={seq_bits} 下的上限 {max_window}，已按上限计算"
    return out


# ---------------------------------------------------------------- 路由算法

def _routing_args(nodes, edges, source, algo):
    if not isinstance(nodes, (list, tuple)) or not nodes:
        raise ValueError("nodes 不能为空")
    if any(not isinstance(n, str) or not n for n in nodes):
        raise ValueError("节点名必须是非空字符串")
    if len(set(nodes)) != len(nodes):
        raise ValueError("节点名不能重复")
    if source not in nodes:
        raise ValueError(f"source {source!r} 不在节点列表里")
    if algo not in ("dijkstra", "dv"):
        raise ValueError(f"algo 只能是 dijkstra / dv，收到 {algo!r}")
    es = []
    for e in edges:
        if not isinstance(e, (list, tuple)) or len(e) != 3:
            raise ValueError(f"边应形如 [u, v, w]，收到 {e!r}")
        u, v, w = e
        if u not in nodes or v not in nodes:
            raise ValueError(f"边 {e!r} 的端点不在节点列表里")
        if isinstance(w, bool) or not isinstance(w, (int, float)):
            raise ValueError(f"边 {e!r} 的权值必须是数值")
        es.append((u, v, w))
    return es


def _clean_dist(dist: dict) -> dict:
    return {k: (None if v == float("inf") else v) for k, v in dist.items()}


def routing(nodes: list, edges: list, source: str, algo: str = "dijkstra") -> dict:
    """链路状态（dijkstra）与距离向量（dv，同步 Bellman-Ford）路由计算。

    edges 为有向边 [u, v, w]；无向链路请写 [u,v,w] 与 [v,u,w] 两条。
    dijkstra：负权边抛 ValueError；返回 dist / prev / trace（不可达为 null）。
    dv：返回逐轮距离表 rounds（即 trace），第 |V| 轮仍能改进则 negative_cycle=True。
    """
    algo = str(algo).lower()
    es = _routing_args(nodes, edges, source, algo)
    if algo == "dijkstra":
        if any(w < 0 for _, _, w in es):
            raise ValueError("dijkstra 不允许负权边（请改用 dv）")
        adj: dict = {n: [] for n in nodes}
        for u, v, w in es:
            adj[u].append((v, w))
        dist = {n: float("inf") for n in nodes}
        prev: dict = {n: None for n in nodes}
        dist[source] = 0
        done, trace = set(), []
        heap = [(0, source)]
        while heap:
            d, u = heapq.heappop(heap)
            if u in done or d > dist[u]:
                continue
            done.add(u)
            relaxed = []
            for v, w in sorted(adj[u]):
                if dist[u] + w < dist[v]:
                    dist[v] = dist[u] + w
                    prev[v] = u
                    heapq.heappush(heap, (dist[v], v))
                    relaxed.append({"to": v, "new_dist": dist[v]})
            trace.append({"step": len(trace) + 1, "visit": u, "dist": dist[u], "relaxed": relaxed})
        return {"algo": "dijkstra", "source": source, "dist": _clean_dist(dist), "prev": prev, "trace": trace}
    # dv：同步迭代，每轮只用上一轮的距离表（距离向量的“逐轮交换”口径）
    dist = {n: float("inf") for n in nodes}
    prev = {n: None for n in nodes}
    dist[source] = 0
    ordered = sorted(es)
    rounds = [{"round": 0, "dist": _clean_dist(dist)}]
    converged = False
    for k in range(1, len(nodes)):
        new = dict(dist)
        changed = False
        for u, v, w in ordered:
            if dist[u] != float("inf") and dist[u] + w < new[v]:
                new[v] = dist[u] + w
                prev[v] = u
                changed = True
        dist = new
        rounds.append({"round": k, "dist": _clean_dist(dist), "changed": changed})
        if not changed:
            converged = True
            break
    negative_cycle = any(dist[u] != float("inf") and dist[u] + w < dist[v] for u, v, w in ordered)
    # 无负环时 |V|-1 轮同步迭代后距离表必已收敛（最短路径至多 |V|-1 条边）
    converged = not negative_cycle
    return {"algo": "dv", "source": source, "dist": _clean_dist(dist), "prev": prev,
            "converged": converged, "negative_cycle": negative_cycle,
            "rounds": rounds, "trace": rounds}


# ---------------------------------------------------------------- TCP 拥塞控制

def tcp_congestion(init_ssthresh: int, events: list | None = None, algo: str = "reno",
                   init_cwnd: int = 1, mode: str = "teaching_rtt", **des_kwargs) -> dict:
    """TCP 拥塞控制模拟（cwnd / ssthresh 以 MSS 为单位）。

    mode="teaching_rtt"（默认）：事件按传输轮次计的教学口径。
    mode="packet_des"：离散事件报文级仿真，委托 tcp_packet_des（需 total_packets 等参数）。
    events 支持 "ack"（本轮全部确认）/ "3dup"（收到 3 个重复确认）/ "timeout"（重传定时器超时）。
    ack：cwnd < ssthresh 时慢开始加倍（增长到 ssthresh 即止），否则拥塞避免 +1。
    timeout：ssthresh = max(cwnd//2, 1)，cwnd = 1，回到慢开始。
    3dup：ssthresh = max(cwnd//2, 1)；reno 快恢复 cwnd = 新 ssthresh；tahoe 与 timeout 相同。
    """
    if mode == "packet_des":
        return tcp_packet_des(init_ssthresh=init_ssthresh, init_cwnd=init_cwnd, algo=algo, **des_kwargs)
    if mode != "teaching_rtt":
        raise ValueError(f"mode 只能是 teaching_rtt / packet_des，收到 {mode!r}")
    algo = str(algo).lower()
    if algo not in ("reno", "tahoe"):
        raise ValueError(f"algo 只能是 reno / tahoe，收到 {algo!r}")
    _pos_int(init_ssthresh, "init_ssthresh")
    _pos_int(init_cwnd, "init_cwnd")
    if not isinstance(events, (list, tuple)):
        raise ValueError("events 必须是事件列表")
    ssthresh, cwnd = init_ssthresh, init_cwnd
    trace = []
    for i, raw in enumerate(events):
        e = str(raw).lower()
        if e not in ("ack", "3dup", "timeout"):
            raise ValueError(f"未知事件 {raw!r}（支持 ack / 3dup / timeout）")
        if e == "ack":
            if cwnd < ssthresh:
                cwnd = min(cwnd * 2, ssthresh)
                action = "慢开始：cwnd 加倍（到 ssthresh 即止）"
            else:
                cwnd += 1
                action = "拥塞避免：cwnd + 1"
        else:
            ssthresh = max(cwnd // 2, 1)
            if e == "timeout" or algo == "tahoe":
                cwnd = 1
                action = "ssthresh 减半、cwnd = 1，回到慢开始"
            else:
                cwnd = ssthresh
                action = "快恢复：ssthresh 减半、cwnd = 新 ssthresh，进入拥塞避免"
        trace.append({"round": i + 1, "event": e, "cwnd": cwnd, "ssthresh": ssthresh,
                      "phase": "slow_start" if cwnd < ssthresh else "congestion_avoidance",
                      "action": action})
    return {"algo": algo, "cwnd": cwnd, "ssthresh": ssthresh, "trace": trace}



# ---------------------------------------------------------------- 报文级 TCP 离散事件仿真

def tcp_packet_des(total_packets: int, init_ssthresh: int, init_cwnd: int = 1, algo: str = "reno",
                   losses=(), rtt_s: float = 0.1, jitter_s: float = 0.0, reorder=(),
                   dup_threshold: int = 3, max_events: int = 400000) -> dict:
    """离散事件报文级 TCP 仿真（mode=packet_des 的引擎）。

    完整模拟：分组序号、累积 ACK、乱序/重复 ACK、Reno 快速恢复（+3 MSS 膨胀与退出压缩）、
    NewReno 部分确认、Karn 算法（重传段不采样 RTT）+ Jacobson/Karels RTO 估计（SRTT/RTTVAR）。
    losses：首次传输被丢弃的分组序号集合；reorder：额外延迟一个 RTT 的序号集合（制造乱序）。
    返回完成状态、重传/超时/快恢复计数、吞吐率、最终 cwnd/ssthresh、RTT 估计与逐事件 trace。
    """
    _pos_int(total_packets, "total_packets")
    _pos_int(init_ssthresh, "init_ssthresh")
    _pos_int(init_cwnd, "init_cwnd")
    algo = str(algo).lower()
    if algo not in ("reno", "newreno", "tahoe"):
        raise ValueError(f"algo 只能是 reno / newreno / tahoe，收到 {algo!r}")
    if rtt_s <= 0 or jitter_s < 0:
        raise ValueError("rtt_s 必须为正、jitter_s 不能为负")
    _pos_int(dup_threshold, "dup_threshold", 1)
    loss_set = set(losses)
    reorder_set = set(reorder)
    for s in list(loss_set) + list(reorder_set):
        if isinstance(s, bool) or not isinstance(s, int) or not 0 <= s < total_packets:
            raise ValueError(f"loss/reorder 序号 {s!r} 超出 [0,{total_packets})")
    ow = rtt_s / 2.0
    alpha, beta = 1 / 8, 1 / 4

    cwnd = float(init_cwnd)
    ssthresh = float(init_ssthresh)
    snd_una = 0
    snd_next = 0
    flight = 0
    dup_count = 0
    in_fr = False
    recover_seq = 0
    rt_queue = []
    sent_time = {}
    retransmitted = set()
    dropped_once = set()
    recv_expected = 0
    recv_buf = set()
    srtt = rttvar = None
    rto = 1.0
    timer = None
    retransmissions = timeouts = fast_recovers = 0
    completed = False
    trace = []
    ev = []
    ctr = [0]

    def push(t, kind, payload=None):
        ctr[0] += 1
        heapq.heappush(ev, (t, ctr[0], kind, payload))

    def rec(t, note, **kw):
        row = {"t": round(t, 6), "event": note, "cwnd": round(cwnd, 3),
               "ssthresh": round(ssthresh, 3), "flight": flight, "snd_una": snd_una}
        if srtt is not None:
            row.update({"srtt": round(srtt, 6), "rttvar": round(rttvar, 6), "rto": round(rto, 6)})
        row.update(kw)
        trace.append(row)

    def set_timer(now):
        nonlocal timer
        if flight > 0:
            timer = now + rto
            push(timer, "timeout")
        else:
            timer = None

    def try_send(now):
        nonlocal snd_next, flight, retransmissions
        flight = snd_next - snd_una
        while (snd_next - snd_una) < cwnd and (rt_queue or snd_next < total_packets):
            if rt_queue:
                seq = rt_queue.pop(0)
            else:
                seq = snd_next
                snd_next += 1
            if seq in sent_time:
                retransmissions += 1
                retransmitted.add(seq)
            sent_time[seq] = now
            delay = ow + (jitter_s if seq % 2 else 0.0)
            if seq in reorder_set:
                delay += rtt_s
            if seq in loss_set and seq not in dropped_once:
                dropped_once.add(seq)
                rec(now, "drop", seq=seq)
                continue  # 丢弃，不到达接收端
            push(now + delay, "packet", seq)
            rec(now, "send", seq=seq, retransmit=seq in retransmitted)
        flight = snd_next - snd_una
        set_timer(now)

    def update_rtt(sample):
        nonlocal srtt, rttvar, rto
        if srtt is None:
            srtt = sample
            rttvar = sample / 2
        else:
            rttvar = (1 - beta) * rttvar + beta * abs(srtt - sample)
            srtt = (1 - alpha) * srtt + alpha * sample
        rto = max(srtt + 4 * rttvar, 0.05)

    def on_packet(seq, now):
        nonlocal recv_expected
        if seq == recv_expected:
            recv_expected += 1
            while recv_expected in recv_buf:
                recv_buf.discard(recv_expected)
                recv_expected += 1
        elif seq > recv_expected:
            recv_buf.add(seq)
        push(now + ow, "ack", recv_expected)

    def on_ack(ack, now):
        nonlocal snd_una, flight, dup_count, cwnd, ssthresh, in_fr, recover_seq, retransmissions, fast_recovers
        if ack > snd_una:
            acked = ack - snd_una
            # Karn：仅对非重传段采样 RTT
            sample_seq = ack - 1
            if sample_seq in sent_time and sample_seq not in retransmitted:
                update_rtt(now - sent_time[sample_seq])
            snd_una = ack
            flight = snd_next - snd_una
            dup_count = 0
            if in_fr:
                if algo == "newreno" and ack < recover_seq:
                    # 部分确认：重传下一个空洞，留在快恢复
                    rt_queue.append(snd_una)
                    cwnd = max(cwnd - acked + 1, 1)
                    rec(now, "newreno_partial_ack", ack=ack)
                else:
                    in_fr = False
                    cwnd = ssthresh  # 退出压缩
                    rec(now, "fr_exit", ack=ack)
            else:
                if cwnd < ssthresh:
                    cwnd += acked  # 慢开始：每确认 +1
                else:
                    cwnd += acked / cwnd  # 拥塞避免：每 RTT 约 +1
            if snd_una >= total_packets:
                pass
            set_timer(now)
            try_send(now)
        elif ack == snd_una:
            dup_count += 1
            if in_fr:
                cwnd += 1  # 膨胀
                rec(now, "fr_inflate", dup=dup_count)
                try_send(now)
            elif dup_count >= dup_threshold:
                ssthresh = max(flight // 2, 2)
                if algo == "tahoe":
                    cwnd = 1.0
                    in_fr = False
                    rt_queue.append(snd_una)
                    rec(now, "tahoe_fast_retransmit", ack=ack)
                else:
                    cwnd = ssthresh + 3  # +3 MSS 膨胀
                    in_fr = True
                    recover_seq = snd_next
                    fast_recovers += 1
                    rt_queue.append(snd_una)
                    rec(now, "fr_enter", ack=ack)
                dup_count = 0
                set_timer(now)
                try_send(now)

    def on_timeout(now):
        nonlocal cwnd, ssthresh, in_fr, dup_count, flight, snd_next, rto, timeouts, retransmissions, timer, rt_queue
        if timer is None or now < timer - 1e-9:
            return  # 已被新 ACK 重置的旧定时器
        timeouts += 1
        ssthresh = max(flight // 2, 2)
        cwnd = 1.0
        in_fr = False
        dup_count = 0
        rto = min(rto * 2, 64.0)  # Karn 退避
        snd_next = snd_una         # go-back-N：回到首个未确认，重传其后继
        flight = 0
        rt_queue = []
        rec(now, "timeout", rto=rto)
        try_send(now)

    push(0.0, "start")
    events_processed = 0
    while ev and events_processed < max_events:
        t, _, kind, payload = heapq.heappop(ev)
        events_processed += 1
        if kind == "start":
            try_send(t)
        elif kind == "packet":
            on_packet(payload, t)
        elif kind == "ack":
            on_ack(payload, t)
            if snd_una >= total_packets and flight == 0:
                completed = True
                rec(t, "complete")
                break
        elif kind == "timeout":
            on_timeout(t)
        if snd_una >= total_packets and flight == 0 and not rt_queue:
            completed = True
            rec(t, "complete")
            break
    final_t = trace[-1]["t"] if trace else 0.0
    return {"mode": "packet_des", "algo": algo, "total_packets": total_packets,
            "completed": completed, "cwnd_final": round(cwnd, 3), "ssthresh_final": round(ssthresh, 3),
            "retransmissions": retransmissions, "timeouts": timeouts, "fast_recovers": fast_recovers,
            "events_processed": events_processed, "sim_time_s": round(final_t, 6),
            "throughput_mss_per_s": round(total_packets / final_t, 4) if completed and final_t > 0 else None,
            "rtt_estimate": {"srtt": round(srtt, 6) if srtt is not None else None,
                             "rttvar": round(rttvar, 6) if rttvar is not None else None,
                             "rto": round(rto, 6)},
            "trace": trace}


def tcp_rtt_estimate(samples: list, alpha: float = 0.125, beta: float = 0.25,
                     granularity: float = 0.0, min_rto: float = 1.0) -> dict:
    """RFC 6298 TCP SRTT / RTTVAR / RTO 逐步估计。"""
    if not isinstance(samples, (list, tuple)) or not samples:
        raise ValueError("samples 必须是非空正数列表")
    if not (0 < alpha < 1) or not (0 < beta < 1):
        raise ValueError("alpha 与 beta 必须在 (0, 1) 之间")
    if granularity < 0 or min_rto <= 0:
        raise ValueError("granularity 必须非负且 min_rto 必须为正")
    srtt = rttvar = rto = None
    trace = []
    for idx, raw in enumerate(samples, 1):
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
            raise ValueError(f"第 {idx} 个 RTT 样本必须是正数，收到 {raw!r}")
        r = float(raw)
        if srtt is None:
            srtt = r
            rttvar = r / 2.0
        else:
            rttvar = (1.0 - beta) * rttvar + beta * abs(srtt - r)
            srtt = (1.0 - alpha) * srtt + alpha * r
        rto = max(min_rto, srtt + max(granularity, 4.0 * rttvar))
        trace.append({"sample_index": idx, "sample": round(r, 6),
                      "srtt": round(srtt, 6), "rttvar": round(rttvar, 6), "rto": round(rto, 6)})
    return {"srtt": round(srtt, 6), "rttvar": round(rttvar, 6), "rto": round(rto, 6), "trace": trace}


REGISTRY = {
    "cn.subnet": subnet,
    "cn.vlsm_optimal": subnet,
    "cn.vlsm_validate": vlsm_validate,
    "cn.crc": crc,
    "cn.sliding_window": sliding_window,
    "cn.routing": routing,
    "cn.tcp_congestion": tcp_congestion,
    "cn.tcp_packet_des": tcp_packet_des,
    "cn.tcp_rtt_estimate": tcp_rtt_estimate,
}
