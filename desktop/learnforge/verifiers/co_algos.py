"""计算机组成原理计算题的确定性求解器。

每个函数返回 dict：精确答案字段 + trace（分步过程）；非法输入抛 ValueError。
口径约定：
- co.ieee754：single=binary32 / double=binary64；舍入一律 Round-to-Nearest-Even；
  加减模拟用精确有理数做对阶/求和/规格化，G/R/S 由精确余数导出（无累积误差）。
- co.booth：booth=补码一位乘（n 位含符号）；original=原码一位乘（1 符号 + n-1 数值）；
  restore=原码恢复余数除法（数值位 n-1，被除数数值至多 2(n-1) 位）。
- co.hamming：海明校验位放在 1,2,4,… 号位（1 起编号）；SEC-DED 的总体校验位放在码字最前（0 号位）。
- co.cache：字节地址；ways=1 直接映射，mapping="full" 全相联，mapping="set" N 路组相联；
  AMAT = 命中时间 + 失效率 × 缺失开销。
- co.pipeline：经典 5 级 IF/ID/EX/MEM/WB，单发射顺序流水；WB 前半写、ID 后半读；
  无转发时 RAW 需等到 WB（同拍可读写）；有转发时 ALU 结果 EX 末可用、load 结果 MEM 末可用
  （load-use 相邻需 1 停顿）；WAR/WAW 在顺序单发射下检测但不产生停顿。
- co.storage：expand=主存字位扩展与译码器；interleave=多体交叉（low 低位交叉流水 / high 高位顺序）。
"""
from __future__ import annotations

import math
import re
from fractions import Fraction


def _pos_int(x, what, minimum=1):
    if isinstance(x, bool) or not isinstance(x, int) or x < minimum:
        raise ValueError(f"{what} 必须是 >= {minimum} 的整数，收到 {x!r}")
    return x


def _pow2(x, what):
    _pos_int(x, what)
    if x & (x - 1):
        raise ValueError(f"{what} 必须是 2 的幂，收到 {x}")
    return x


def _bits_str(s, what):
    if not isinstance(s, str) or not s or any(c not in "01" for c in s):
        raise ValueError(f"{what} 必须是非空 0/1 比特串，收到 {s!r}")
    return s


def _rne(x: Fraction) -> int:
    """向偶数舍入（Round-to-Nearest-Even）：精确有理数 → 最近整数，平局取偶。"""
    fl = x.numerator // x.denominator
    rem = x - fl
    if rem > Fraction(1, 2):
        return fl + 1
    if rem < Fraction(1, 2):
        return fl
    return fl if fl % 2 == 0 else fl + 1


# ---------------------------------------------------------------- IEEE 754

_PREC = {"single": (8, 23, 127), "double": (11, 52, 1023),
         "binary32": (8, 23, 127), "binary64": (11, 52, 1023),
         "float32": (8, 23, 127), "float64": (11, 52, 1023)}


def _parse_value(v):
    """数值或特殊串（inf/-inf/nan/-0）→ (sign, Fraction 幅值, 类别)。"""
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("inf", "+inf", "infinity", "+infinity"):
            return 0, None, "inf"
        if t in ("-inf", "-infinity"):
            return 1, None, "inf"
        if t in ("nan", "+nan", "-nan"):
            return 0 if not t.startswith("-") else 1, None, "nan"
        try:
            v = float(t)
        except ValueError:
            raise ValueError(f"无法解析浮点值 {v!r}") from None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"浮点值必须是数值或 inf/nan 串，收到 {v!r}")
    if math.isnan(v):
        return 0, None, "nan"
    sign = 1 if math.copysign(1.0, float(v)) < 0 else 0
    if math.isinf(v):
        return sign, None, "inf"
    return sign, Fraction(abs(v)), "zero" if v == 0 else "finite"


def _encode_frac(sign: int, av: Fraction | None, cls: str, ebits: int, mbits: int) -> dict:
    bias = (1 << (ebits - 1)) - 1
    emin, emax = 1 - bias, bias
    trace = []
    if cls == "nan":
        exp_f, mant, kind = (1 << ebits) - 1, 1 << (mbits - 1), "nan"
    elif cls == "inf":
        exp_f, mant, kind = (1 << ebits) - 1, 0, "inf"
    elif av == 0:
        exp_f, mant, kind = 0, 0, "zero"
    else:
        e = av.numerator.bit_length() - av.denominator.bit_length()
        while Fraction(2) ** e > av:
            e -= 1
        while Fraction(2) ** (e + 1) <= av:
            e += 1
        if e >= emin:
            scaled = (av / Fraction(2) ** e - 1) * (1 << mbits)
            mant = _rne(scaled)
            trace.append({"step": "quantize", "exponent": e, "mantissa_scaled": str(scaled),
                          "rounded": mant, "mode": "RNE"})
            if mant == 1 << mbits:
                mant, e = 0, e + 1
                trace.append({"step": "carry", "note": "尾数舍入进位，指数 +1"})
            if e > emax:
                exp_f, mant, kind = (1 << ebits) - 1, 0, "inf"
                trace.append({"step": "overflow", "note": "指数上溢 → Inf"})
            else:
                exp_f, kind = e + bias, "normalized"
        else:
            scaled = av / Fraction(2) ** emin * (1 << mbits)
            mant = _rne(scaled)
            trace.append({"step": "subnormal_quantize", "exponent": emin,
                          "mantissa_scaled": str(scaled), "rounded": mant, "mode": "RNE"})
            if mant == 1 << mbits:
                exp_f, mant, kind = 1, 0, "normalized"
            elif mant == 0:
                exp_f, mant, kind = 0, 0, "zero"
            else:
                exp_f, kind = 0, "subnormal"
    bits = f"{sign}{exp_f:0{ebits}b}{mant:0{mbits}b}"
    width = 1 + ebits + mbits
    return {"sign": sign, "exponent_field": exp_f, "mantissa_field": mant,
            "class": kind, "bits": bits, "hex": f"0x{int(bits, 2):0{width // 4}X}", "trace": trace}


def _decode_bits(bits: str, ebits: int, mbits: int) -> dict:
    sign = int(bits[0])
    exp_f = int(bits[1:1 + ebits], 2)
    mant = int(bits[1 + ebits:], 2)
    bias = (1 << (ebits - 1)) - 1
    emin = 1 - bias
    if exp_f == (1 << ebits) - 1:
        kind, val = ("nan", float("nan")) if mant else ("inf", math.copysign(float("inf"), -1.0 if sign else 1.0))
        exact = None
    elif exp_f == 0:
        if mant == 0:
            kind, exact = "zero", Fraction(0)
        else:
            kind, exact = "subnormal", Fraction(mant, 1 << mbits) * Fraction(2) ** emin
        val = float(exact) * (-1 if sign else 1)
    else:
        kind = "normalized"
        exact = (1 + Fraction(mant, 1 << mbits)) * Fraction(2) ** (exp_f - bias)
        val = float(exact) * (-1 if sign else 1)
    return {"sign": sign, "exponent_field": exp_f, "mantissa_field": mant, "class": kind,
            "value": val, "exact": exact,
            "unbiased_exponent": (emin if exp_f == 0 else exp_f - bias) if kind in ("normalized", "subnormal") else None}


def ieee754(value=None, bits: str | None = None, precision: str = "single",
            op: str | None = None, other=None) -> dict:
    """IEEE 754 单/双精度编解码与加减法分步模拟。

    编码：给 value（数值或 "inf"/"-inf"/"nan"/"-0"）；解码：给 bits（32/64 位 0/1 串或 0x 十六进制）。
    运算：op="add"/"sub"，value（或 bits）与 other 两个操作数，返回精确结果与
    对阶 → 尾数加减 → 规格化 → RNE 舍入 → 编码的分步 trace。
    """
    if precision not in _PREC:
        raise ValueError(f"precision 只能是 single / double，收到 {precision!r}")
    ebits, mbits, bias = _PREC[precision]
    width = 1 + ebits + mbits
    if bits is not None:
        b = bits.strip().replace(" ", "")
        if b.lower().startswith("0x"):
            h = b[2:]
            if len(h) != width // 4 or any(c not in "0123456789abcdefABCDEF" for c in h):
                raise ValueError(f"十六进制位串必须是 {width // 4} 位：{bits!r}")
            b = f"{int(h, 16):0{width}b}"
        _bits_str(b, "bits")
        if len(b) != width:
            raise ValueError(f"{precision} 需要 {width} 位，收到 {len(b)} 位")
        dec = _decode_bits(b, ebits, mbits)
        out = {"mode": "decode", "precision": precision, "bits": b,
               "hex": f"0x{int(b, 2):0{width // 4}X}",
               "sign": dec["sign"], "exponent_field": dec["exponent_field"],
               "mantissa_field": dec["mantissa_field"], "class": dec["class"],
               "value": dec["value"], "trace": [{"step": "split", "sign": dec["sign"],
               "exponent_field": dec["exponent_field"], "mantissa_field": dec["mantissa_field"]},
               {"step": "interpret", "class": dec["class"], "value": dec["value"]}]}
        if op is None:
            return out
        a_sign, a_exact, a_cls = dec["sign"], dec["exact"], dec["class"]
    else:
        if value is None:
            raise ValueError("需要 value（编码/运算）或 bits（解码）")
        a_sign, a_exact, a_cls = _parse_value(value)
        enc = _encode_frac(a_sign, a_exact, a_cls, ebits, mbits)
        out = {"mode": "encode", "precision": precision, **{k: enc[k] for k in
               ("sign", "exponent_field", "mantissa_field", "class", "bits", "hex")},
               "trace": enc["trace"]}
        if op is None:
            dec = _decode_bits(enc["bits"], ebits, mbits)
            out["value"] = dec["value"]
            return out
        # 运算以编码后的实际值为准（先舍入到目标精度）
        dec = _decode_bits(enc["bits"], ebits, mbits)
        a_sign, a_exact, a_cls = dec["sign"], dec["exact"], dec["class"]
    if op not in ("add", "sub"):
        raise ValueError(f"op 只能是 add / sub，收到 {op!r}")
    if other is None:
        raise ValueError("运算需要 other 操作数")
    b_sign, b_exact, b_cls = _parse_value(other)
    b_enc = _encode_frac(b_sign, b_exact, b_cls, ebits, mbits)
    b_dec = _decode_bits(b_enc["bits"], ebits, mbits)
    b_sign, b_exact, b_cls = b_dec["sign"], b_dec["exact"], b_dec["class"]
    if op == "sub":
        b_sign = 1 - b_sign
    trace = [{"step": "decode_operands", "a": {"sign": a_sign, "class": a_cls, "exact": str(a_exact)},
              "b": {"sign": b_sign, "class": b_cls, "exact": str(b_exact)}, "op": op}]
    # 特殊值
    if a_cls == "nan" or b_cls == "nan" or (a_cls == "inf" and b_cls == "inf" and a_sign != b_sign):
        res_sign, res_exact, res_cls = 0, None, "nan"
        trace.append({"step": "special", "note": "NaN 传播或 Inf−Inf → NaN"})
    elif a_cls == "inf" or b_cls == "inf":
        res_sign = a_sign if a_cls == "inf" else b_sign
        res_exact, res_cls = None, "inf"
        trace.append({"step": "special", "note": "Inf 吸收有限操作数"})
    else:
        sa = a_exact if a_sign == 0 else -a_exact
        sb = b_exact if b_sign == 0 else -b_exact
        ea = dec["unbiased_exponent"] if a_cls in ("normalized", "subnormal") else None
        eb = b_dec["unbiased_exponent"] if b_cls in ("normalized", "subnormal") else None
        if ea is not None and eb is not None and a_exact != 0 and b_exact != 0:
            d = abs(ea - eb)
            smaller = "a" if ea < eb else "b"
            small_av = a_exact if smaller == "a" else b_exact
            small_e = ea if smaller == "a" else eb
            sig_int = small_av / Fraction(2) ** small_e * (1 << mbits)
            shifted = small_av / Fraction(2) ** d
            sticky = d > 0 and sig_int.denominator == 1 and int(sig_int) % (1 << d) != 0
            trace.append({"step": "align", "exponent_diff": d, "shifted_operand": smaller,
                          "shifted_significand": str(shifted), "sticky_nonzero": sticky})
        exact_sum = sa + sb
        trace.append({"step": "add_significands", "exact_sum": str(exact_sum)})
        if exact_sum == 0:
            res_sign = 1 if (a_sign == 1 and b_sign == 1) else 0
            res_exact, res_cls = Fraction(0), "zero"
            trace.append({"step": "zero_sign", "note": "RNE 下异号相消得 +0（−0+−0 得 −0）"})
        else:
            res_sign = 1 if exact_sum < 0 else 0
            res_exact, res_cls = abs(exact_sum), "finite"
            av = res_exact
            e = av.numerator.bit_length() - av.denominator.bit_length()
            while Fraction(2) ** e > av:
                e -= 1
            while Fraction(2) ** (e + 1) <= av:
                e += 1
            trace.append({"step": "normalize", "target_exponent": e,
                          "significand": str(av / Fraction(2) ** e)})
    enc = _encode_frac(res_sign, res_exact, res_cls, ebits, mbits)
    trace.extend(enc["trace"])
    rdec = _decode_bits(enc["bits"], ebits, mbits)
    trace.append({"step": "encode_result", "bits": enc["bits"], "class": enc["class"]})
    return {"mode": "arith", "precision": precision, "op": op,
            "value": rdec["value"], "bits": enc["bits"], "hex": enc["hex"],
            "sign": enc["sign"], "exponent_field": enc["exponent_field"],
            "mantissa_field": enc["mantissa_field"], "class": enc["class"], "trace": trace}


# ---------------------------------------------------------------- 定点乘除

def _twos(x: int, n: int) -> str:
    return f"{x & ((1 << n) - 1):0{n}b}"


def booth(multiplicand: int, multiplier: int, bits: int = 8, algo: str = "booth") -> dict:
    """定点一位乘除：booth=补码一位乘；original=原码一位乘；restore=原码恢复余数除法。

    booth：两操作数为 n 位补码（含符号），积为 2n 位补码；
    original：n 位原码（1 符号 + n−1 数值），积符号单独异或；
    restore：n 位原码除法，被除数数值至多 2(n−1) 位，商溢出抛 ValueError。
    """
    _pos_int(bits, "bits", 2)
    algo = str(algo).lower()
    if algo not in ("booth", "original", "restore"):
        raise ValueError(f"algo 只能是 booth / original / restore，收到 {algo!r}")
    for nm, v in (("multiplicand", multiplicand), ("multiplier", multiplier)):
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError(f"{nm} 必须是整数")
    trace = []
    if algo == "booth":
        lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
        if not (lo <= multiplicand <= hi and lo <= multiplier <= hi):
            raise ValueError(f"操作数超出 {bits} 位补码范围 [{lo}, {hi}]")
        M, Q = multiplicand, multiplier & ((1 << bits) - 1)
        A, q1 = 0, 0
        trace.append({"step": 0, "action": "初始化", "A": _twos(A, bits + 1),
                      "Q": _twos(Q, bits), "Q_1": q1})
        for i in range(bits):
            q0 = Q & 1
            code = (q0 << 1) | q1
            if code == 1:      # 01: +M
                A += M
                act = "Q0Q-1=01：A ← A + M"
            elif code == 2:    # 10: -M
                A -= M
                act = "Q0Q-1=10：A ← A − M"
            else:
                act = f"Q0Q-1={q0}{q1}：A 不变"
            q1 = Q & 1
            Q = ((A & 1) << (bits - 1)) | (Q >> 1)
            A >>= 1  # Python 负数 >> 为算术右移
            trace.append({"step": i + 1, "action": act + "，算术右移",
                          "A": _twos(A, bits + 1), "Q": _twos(Q, bits), "Q_1": q1})
        product = multiplicand * multiplier
        return {"algo": "booth", "bits": bits, "product": product,
                "product_binary": _twos(product, 2 * bits), "trace": trace}
    w = bits - 1  # 数值位
    lim = (1 << w) - 1
    if algo == "original":
        if not (-lim <= multiplicand <= lim and -lim <= multiplier <= lim):
            raise ValueError(f"操作数超出 {bits} 位原码范围 [{-lim}, {lim}]")
        sign = (1 if multiplicand < 0 else 0) ^ (1 if multiplier < 0 else 0)
        m, q = abs(multiplicand), abs(multiplier)
        P, carry = 0, 0
        trace.append({"step": 0, "action": f"符号位异或 = {sign}", "P": _twos(P, w), "Q": _twos(q, w)})
        for i in range(w):
            if q & 1:
                P += m
                act = "Q0=1：P ← P + |M|"
            else:
                act = "Q0=0：P 不变"
            carry = 1 if P >= (1 << w) else 0
            P &= (1 << w) - 1
            low = P & 1
            P = (carry << (w - 1)) | (P >> 1)
            q = (low << (w - 1)) | (q >> 1)
            trace.append({"step": i + 1, "action": act + "，{P,Q} 右移",
                          "P": _twos(P, w), "Q": _twos(q, w)})
        mag = (P << w) | q
        product = -mag if sign else mag
        return {"algo": "original", "bits": bits, "sign": sign, "product": product,
                "magnitude_binary": f"{mag:0{2 * w}b}", "trace": trace}
    # restore：恢复余数除法
    if multiplier == 0:
        raise ValueError("除数不能为 0")
    if not (-((1 << (2 * w)) - 1) <= multiplicand <= (1 << (2 * w)) - 1):
        raise ValueError(f"被除数数值超出 {2 * w} 位")
    if not (-lim <= multiplier <= lim):
        raise ValueError(f"除数超出 {bits} 位原码范围 [{-lim}, {lim}]")
    sign = (1 if multiplicand < 0 else 0) ^ (1 if multiplier < 0 else 0)
    dvd, dvs = abs(multiplicand), abs(multiplier)
    if dvd // dvs > lim:
        raise ValueError("商溢出：超出数值位可表示范围")
    R, Q = dvd >> w, dvd & ((1 << w) - 1)
    trace.append({"step": 0, "action": f"符号位异或 = {sign}", "R": _twos(R, w + 1), "Q": _twos(Q, w)})
    for i in range(w):
        R = (R << 1) | ((Q >> (w - 1)) & 1)
        Q = (Q << 1) & ((1 << w) - 1)
        R -= dvs
        if R < 0:
            R += dvs
            act = "左移后 R−|D| < 0：恢复余数，商 0"
        else:
            Q |= 1
            act = "左移后 R−|D| ≥ 0：商 1"
        trace.append({"step": i + 1, "action": act, "R": _twos(R, w + 1), "Q": _twos(Q, w)})
    quotient = -Q if sign else Q
    remainder = -R if (multiplicand < 0) else R
    return {"algo": "restore", "bits": bits, "sign": sign, "quotient": quotient,
            "remainder": remainder, "trace": trace}


# ---------------------------------------------------------------- 海明码

def hamming(data_bits: str, parity: str = "even", sec_ded: bool = False,
            received_bits: str | None = None) -> dict:
    """海明码编码 / 单比特纠错（可选 SEC-DED 双错检测）。

    校验位在 1,2,4,… 号位（1 起编号），第 i 个校验位覆盖位号第 i 位为 1 的所有位；
    parity="even"/"odd" 显式指定奇偶；sec_ded=True 时在码字最前加总体校验位（0 号位）。
    给 received_bits 时返回 syndrome、错位定位与纠错结果。
    """
    _bits_str(data_bits, "data_bits")
    if parity not in ("even", "odd"):
        raise ValueError(f"parity 只能是 even / odd，收到 {parity!r}")
    k = len(data_bits)
    r = 0
    while (1 << r) < k + r + 1:
        r += 1
    n = k + r
    code = [0] * (n + 1)  # 1 起编号
    di = 0
    data_pos = []
    for pos in range(1, n + 1):
        if pos & (pos - 1):
            code[pos] = int(data_bits[di])
            data_pos.append(pos)
            di += 1
    groups = {}
    for i in range(r):
        p = 1 << i
        covered = [pos for pos in range(1, n + 1) if pos & p and pos != p]
        x = 0
        for pos in covered:
            x ^= code[pos]
        code[p] = x if parity == "even" else 1 - x
        groups[p] = covered
    cw = "".join(map(str, code[1:]))
    overall = None
    if sec_ded:
        ones = cw.count("1")
        overall = (0 if ones % 2 == 0 else 1) if parity == "even" else (1 if ones % 2 == 0 else 0)
        cw = str(overall) + cw
    trace = [{"step": "place", "data_positions": data_pos, "parity_positions": [1 << i for i in range(r)]},
             {"step": "parity_groups", "groups": {str(p): g for p, g in groups.items()}, "parity": parity}]
    out = {"data_bits": data_bits, "parity": parity, "sec_ded": sec_ded, "redundant_bits": r,
           "codeword": cw, "parity_positions": [1 << i for i in range(r)], "trace": trace}
    if sec_ded:
        out["overall_parity"] = overall
    if received_bits is None:
        return out
    _bits_str(received_bits, "received_bits")
    if len(received_bits) != len(cw):
        raise ValueError(f"received_bits 长度应为 {len(cw)}，收到 {len(received_bits)}")
    if sec_ded:
        recv_overall = int(received_bits[0])
        body = received_bits[1:]
    else:
        recv_overall, body = None, received_bits
    syndrome = 0
    for pos in range(1, n + 1):
        if body[pos - 1] == "1":
            syndrome ^= pos
    # odd 校验：每组期望奇数个 1，syndrome 位需取反
    if parity == "odd":
        syndrome ^= (1 << r) - 1
    overall_ok = True
    if sec_ded:
        total_ones = received_bits.count("1")
        overall_ok = (total_ones % 2 == 0) if parity == "even" else (total_ones % 2 == 1)
    corrected_body = body
    error_position = 0
    double_error = False
    correctable = True
    if syndrome != 0:
        if sec_ded and overall_ok:
            double_error, correctable = True, False
        else:
            error_position = syndrome
            if syndrome > n:
                double_error, correctable = True, False
            else:
                lst = list(body)
                lst[syndrome - 1] = "1" if lst[syndrome - 1] == "0" else "0"
                corrected_body = "".join(lst)
    elif sec_ded and not overall_ok:
        error_position = 0  # 总体校验位自身出错
    if sec_ded:
        fixed_overall = recv_overall
        if syndrome == 0 and not overall_ok:
            fixed_overall = 1 - recv_overall
        corrected = str(fixed_overall) + corrected_body
    else:
        corrected = corrected_body
    data_out = "".join(corrected_body[pos - 1] for pos in data_pos)
    out.update({"received_bits": received_bits, "syndrome": syndrome,
                "error_position": error_position, "double_error": double_error,
                "correctable": correctable, "corrected_codeword": corrected,
                "decoded_data": data_out})
    out["trace"].append({"step": "check", "syndrome": syndrome, "overall_ok": overall_ok,
                         "error_position": error_position, "double_error": double_error})
    return out

# ---------------------------------------------------------------- Cache

def cache(address_bits: int = 32, cache_size: int = 1024, block_size: int = 16,
          mapping: str = "direct", ways: int = 1, addresses: list | None = None,
          policy: str = "LRU", hit_time_ns: float = 1, miss_penalty_ns: float = 100) -> dict:
    """Cache 地址位划分（Tag/Index/Offset）、访存命中率模拟（FIFO/LRU）与 AMAT。

    mapping="direct"（ways 强制 1）/ "full"（全相联）/ "set"（N 路组相联，ways ≥ 2）。
    地址为字节地址；AMAT = hit_time + 失效率 × miss_penalty。
    """
    _pos_int(address_bits, "address_bits", 2)
    _pow2(cache_size, "cache_size")
    _pow2(block_size, "block_size")
    if block_size > cache_size:
        raise ValueError("block_size 不能大于 cache_size")
    if mapping not in ("direct", "full", "set"):
        raise ValueError(f"mapping 只能是 direct / full / set，收到 {mapping!r}")
    num_blocks = cache_size // block_size
    if mapping == "direct":
        ways = 1
    elif mapping == "full":
        ways = num_blocks
    else:
        _pos_int(ways, "ways", 2)
        if num_blocks % ways:
            raise ValueError(f"ways={ways} 必须整除块数 {num_blocks}")
    num_sets = num_blocks // ways
    offset_bits = block_size.bit_length() - 1
    index_bits = num_sets.bit_length() - 1
    tag_bits = address_bits - offset_bits - index_bits
    if tag_bits < 1:
        raise ValueError("地址位数不足以划分出 Tag（至少 1 位）")
    if policy not in ("LRU", "FIFO"):
        raise ValueError(f"policy 只能是 LRU / FIFO，收到 {policy!r}")
    if hit_time_ns <= 0 or miss_penalty_ns < 0:
        raise ValueError("hit_time_ns 必须为正、miss_penalty_ns 不能为负")
    addresses = list(addresses or [])
    for a in addresses:
        if isinstance(a, bool) or not isinstance(a, int) or not 0 <= a < (1 << address_bits):
            raise ValueError(f"地址 {a!r} 超出 {address_bits} 位地址空间")
    sets: dict = {s: [] for s in range(num_sets)}  # 每行 [tag, 序号]；LRU 末尾最新，FIFO 末尾最后装入
    hits = misses = 0
    trace = []
    for t, addr in enumerate(addresses):
        block = addr >> offset_bits
        idx = block % num_sets
        tag = block >> index_bits
        lines = sets[idx]
        tags = [ln[0] for ln in lines]
        hit = tag in tags
        evicted = None
        if hit:
            hits += 1
            if policy == "LRU":
                ln = lines.pop(tags.index(tag))
                lines.append(ln)
        else:
            misses += 1
            if len(lines) >= ways:
                evicted = lines.pop(0)[0]
            lines.append([tag, t])
        trace.append({"step": t + 1, "addr": addr, "tag": tag, "index": idx,
                      "offset": addr & ((1 << offset_bits) - 1),
                      "hit": hit, "evicted": evicted, "set_tags": [ln[0] for ln in lines]})
    total = hits + misses
    miss_rate = misses / total if total else 0.0
    amat = hit_time_ns + miss_rate * miss_penalty_ns
    return {"mapping": mapping, "ways": ways, "num_blocks": num_blocks, "num_sets": num_sets,
            "tag_bits": tag_bits, "index_bits": index_bits, "offset_bits": offset_bits,
            "hits": hits, "misses": misses,
            "hit_rate": round(hits / total, 4) if total else None,
            "amat_ns": round(amat, 4), "policy": policy, "trace": trace}


# ---------------------------------------------------------------- 流水线

def pipeline(instructions: list, forwarding: bool = True) -> dict:
    """经典 5 级流水线（IF/ID/EX/MEM/WB）冒险检测与停顿模拟。

    instructions: [{"dst": "R1", "src": ["R2","R3"], "op": "add"/"load"/...}, ...]
    单发射顺序流水；WB 前半写寄存器、ID 后半读（同拍可先写后读）。
    无转发：RAW 消费者 ID 须不早于生产者 WB；有转发：ALU 结果 EX 末可转发，
    load 结果 MEM 末才可用（load-use 相邻插 1 停顿）。WAR/WAW 检测但不产生停顿。
    """
    if not isinstance(instructions, (list, tuple)) or not instructions:
        raise ValueError("instructions 不能为空")
    ins = []
    for i, raw in enumerate(instructions):
        if not isinstance(raw, dict) or not raw.get("dst"):
            raise ValueError(f"第 {i + 1} 条指令缺少 dst")
        src = raw.get("src", [])
        if not isinstance(src, (list, tuple)) or any(not isinstance(s, str) or not s for s in src):
            raise ValueError(f"第 {i + 1} 条指令 src 必须是寄存器名列表")
        ins.append({"dst": raw["dst"], "src": list(src), "op": str(raw.get("op", "add")).lower()})
    n = len(ins)
    ifs = [0] * n
    hazards = []
    stalls = 0
    for i in range(n):
        earliest = ifs[i - 1] + 1 if i else 0
        for j in range(i):
            if ins[j]["dst"] in ins[i]["src"]:
                load = ins[j]["op"] == "load"
                if forwarding:
                    # ALU：EX_i >= EX_j+1 → f_i >= f_j+1；load：EX_i >= MEM_j+1 → f_i >= f_j+2
                    need = ifs[j] + (2 if load else 1)
                    kind = "RAW(load-use)" if load and need > earliest else "RAW"
                else:
                    # ID_i >= WB_j（同拍先写后读）→ f_i >= f_j+3
                    need = ifs[j] + 3
                    kind = "RAW"
                if need > earliest:
                    hazards.append({"type": kind, "from": j + 1, "to": i + 1,
                                    "reg": ins[j]["dst"], "stalls": need - earliest})
                    earliest = need
            if ins[i]["dst"] == ins[j]["dst"]:
                hazards.append({"type": "WAW", "from": j + 1, "to": i + 1,
                                "reg": ins[i]["dst"], "stalls": 0})
            if ins[i]["dst"] in ins[j]["src"]:
                hazards.append({"type": "WAR", "from": j + 1, "to": i + 1,
                                "reg": ins[i]["dst"], "stalls": 0})
        stalls += earliest - (ifs[i - 1] + 1 if i else 0)
        ifs[i] = earliest
    schedule = []
    for i, f in enumerate(ifs):
        schedule.append({"instr": i + 1, "op": ins[i]["op"], "dst": ins[i]["dst"],
                         "src": ins[i]["src"], "IF": f + 1, "ID": f + 2, "EX": f + 3,
                         "MEM": f + 4, "WB": f + 5})
    total_cycles = ifs[-1] + 5
    seq_cycles = 5 * n
    return {"forwarding": bool(forwarding), "instructions": n, "stalls": stalls,
            "total_cycles": total_cycles, "cpi": round(total_cycles / n, 4),
            "throughput": round(n / total_cycles, 4),
            "speedup": round(seq_cycles / total_cycles, 4),
            "hazards": hazards, "schedule": schedule, "trace": schedule}


# ---------------------------------------------------------------- 主存扩展与交叉存储

def storage(mode: str = "expand", *, chip_words: int | None = None, chip_bits: int | None = None,
            target_words: int | None = None, target_bits: int | None = None,
            banks: int | None = None, cycle_ns: float | None = None, bus_ns: float | None = None,
            scheme: str = "low", words: int | None = None, word_bits: int | None = None) -> dict:
    """主存字位扩展芯片/译码器计算（mode="expand"）与多体交叉带宽模拟（mode="interleave"）。

    expand：芯片 chip_words×chip_bits → 目标 target_words×target_bits；
            字扩展组数决定译码器规模（k-2^k 译码器），片内地址 = log2(chip_words)。
    interleave：banks 体，存储周期 cycle_ns，总线传送周期 bus_ns；
            low 低位交叉：连续读 words 个字，启动间隔 max(bus, cycle/banks)，
            总时间 = cycle + (words−1)×间隔；high 高位交叉：顺序访问，总时间 = words×cycle。
    """
    if mode == "expand":
        for nm, v in (("chip_words", chip_words), ("chip_bits", chip_bits),
                      ("target_words", target_words), ("target_bits", target_bits)):
            _pos_int(v, nm)
        _pow2(chip_words, "chip_words")
        if target_words % chip_words or target_bits % chip_bits:
            raise ValueError("目标容量必须能被芯片容量整除（字向与位向分别整除）")
        word_groups = target_words // chip_words
        bit_groups = target_bits // chip_bits
        chips = word_groups * bit_groups
        chip_addr = chip_words.bit_length() - 1
        total_addr = target_words.bit_length() - 1
        if target_words & (target_words - 1):
            raise ValueError("target_words 必须是 2 的幂（地址译码按 2 的幂）")
        dec_bits = word_groups.bit_length() - 1
        trace = [{"step": "bit_expand", "bit_groups": bit_groups,
                  "note": f"位扩展：{bit_groups} 片并联凑足 {target_bits} 位"},
                 {"step": "word_expand", "word_groups": word_groups,
                  "note": f"字扩展：{word_groups} 组，片选由 {dec_bits}-{word_groups} 译码器给出"},
                 {"step": "address", "chip_address_bits": chip_addr, "total_address_bits": total_addr,
                  "decoder_bits": dec_bits}]
        return {"mode": "expand", "chips_total": chips, "word_groups": word_groups,
                "bit_groups": bit_groups, "chip_address_bits": chip_addr,
                "total_address_bits": total_addr,
                "decoder": f"{dec_bits}-{word_groups} 译码器" if word_groups > 1 else "无需译码器",
                "trace": trace}
    if mode != "interleave":
        raise ValueError(f"mode 只能是 expand / interleave，收到 {mode!r}")
    _pos_int(banks, "banks")
    _pos_int(words, "words")
    _pos_int(word_bits, "word_bits")
    if not isinstance(cycle_ns, (int, float)) or cycle_ns <= 0:
        raise ValueError("cycle_ns 必须为正")
    if not isinstance(bus_ns, (int, float)) or bus_ns <= 0:
        raise ValueError("bus_ns 必须为正")
    if scheme not in ("low", "high"):
        raise ValueError(f"scheme 只能是 low / high，收到 {scheme!r}")
    if scheme == "low":
        interval = max(bus_ns, cycle_ns / banks)
        time_ns = cycle_ns + (words - 1) * interval
        pipelined = banks >= cycle_ns / bus_ns
        trace = [{"step": "interval", "start_interval_ns": interval,
                  "full_pipeline_condition": f"banks >= cycle/bus = {cycle_ns / bus_ns:g}",
                  "satisfied": pipelined},
                 {"step": "time", "formula": f"{cycle_ns} + ({words}-1)×{interval} = {time_ns:g} ns"}]
    else:
        time_ns = words * cycle_ns
        pipelined = False
        trace = [{"step": "time", "formula": f"{words}×{cycle_ns} = {time_ns:g} ns（高位交叉顺序访问）"}]
    bits = words * word_bits
    bandwidth = bits / (time_ns * 1e-9)
    return {"mode": "interleave", "scheme": scheme, "banks": banks, "words": words,
            "time_ns": round(time_ns, 6), "bandwidth_bps": round(bandwidth, 3),
            "bandwidth_Mbps": round(bandwidth / 1e6, 4), "pipelined": pipelined, "trace": trace}


REGISTRY = {
    "co.ieee754": ieee754,
    "co.booth": booth,
    "co.hamming": hamming,
    "co.cache": cache,
    "co.pipeline": pipeline,
    "co.storage": storage,
}
