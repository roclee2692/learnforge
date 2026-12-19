"""编译原理计算题的确定性求解器。

每个函数返回 dict：精确答案 + trace（分步过程）；非法输入抛 ValueError。
文法表示：{非终结符: [产生式, ...]}，产生式为空格分隔的符号串（或符号元组）；
空串/ε/epsilon 表示空产生式。终结符 = 不在非终结符集合里的符号。
口径：FIRST/FOLLOW/SELECT 用不动点迭代；LL(1)/SLR(1) 冲突显式标注；
正则支持 连接、|、*、+、?、()、ε；DFA 用子集构造 + Hopcroft 最小化。
"""
from __future__ import annotations

import re
from itertools import combinations

EPS = "ε"
END = "$"


# ---------------------------------------------------------------- 文法解析与集合运算

def _norm_prod(p) -> tuple:
    if isinstance(p, str):
        toks = p.split()
    else:
        toks = list(p)
    out = []
    for t in toks:
        if t in (EPS, "epsilon", "eps", "ε", ""):
            continue
        out.append(t)
    return tuple(out)


def _parse_grammar(grammar, start=None):
    if isinstance(grammar, str):
        g: dict = {}
        order = []
        for line in grammar.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"(.+?)\s*(?:->|→|::=)\s*(.*)", line)
            if not m:
                raise ValueError(f"产生式写法不对：{line!r}（应形如 A -> α | β）")
            lhs = m.group(1).strip()
            if lhs not in g:
                g[lhs] = []
                order.append(lhs)
            for alt in m.group(2).split("|"):
                g[lhs].append(_norm_prod(alt))
        if not g:
            raise ValueError("文法为空")
        start = start or order[0]
    elif isinstance(grammar, dict):
        if not grammar:
            raise ValueError("文法为空")
        g = {}
        for k, v in grammar.items():
            if not isinstance(k, str) or not k:
                raise ValueError(f"非终结符非法：{k!r}")
            alts = v if isinstance(v, (list, tuple)) else [v]
            if not alts:
                raise ValueError(f"非终结符 {k} 没有产生式")
            g[k] = [_norm_prod(p) for p in alts]
        start = start or next(iter(grammar))
    else:
        raise ValueError("grammar 必须是 dict 或产生式字符串")
    if start not in g:
        raise ValueError(f"开始符号 {start!r} 不在文法里")
    nts = set(g)
    terms = set()
    for prods in g.values():
        for p in prods:
            for s in p:
                if s not in nts:
                    terms.add(s)
    return g, start, nts, terms


def _first_of_seq(seq, first, nts):
    res = set()
    if not seq:
        return {EPS}
    for sym in seq:
        fs = first[sym] if sym in nts else {sym}
        res |= fs - {EPS}
        if EPS not in fs:
            break
    else:
        res.add(EPS)
    return res


def _compute_first(g, nts):
    first = {nt: set() for nt in nts}
    changed = True
    while changed:
        changed = False
        for A, prods in g.items():
            for p in prods:
                add = _first_of_seq(p, first, nts)
                if not add <= first[A]:
                    first[A] |= add
                    changed = True
    return first


def _compute_follow(g, start, nts, first):
    follow = {nt: set() for nt in nts}
    follow[start].add(END)
    changed = True
    while changed:
        changed = False
        for A, prods in g.items():
            for p in prods:
                for i, B in enumerate(p):
                    if B not in nts:
                        continue
                    beta = p[i + 1:]
                    fb = _first_of_seq(beta, first, nts)
                    add = fb - {EPS}
                    if EPS in fb or not beta:
                        add |= follow[A]
                    if not add <= follow[B]:
                        follow[B] |= add
                        changed = True
    return follow


def _fmt_set(s):
    return sorted(s)


# ---------------------------------------------------------------- FIRST / FOLLOW / SELECT

def _fresh(base, existing):
    cand = base + "'"
    while cand in existing:
        cand += "'"
    existing.add(cand)
    return cand


def _eliminate_left_recursion(g, start, trace):
    nts = set(g)
    order = [start] + sorted(nts - {start})
    for i, Ai in enumerate(order):
        substituted = []
        for p in g[Ai]:
            if p and p[0] in order[:i]:
                Aj = p[0]
                for delta in g[Aj]:
                    substituted.append(delta + p[1:])
                trace.append({"step": "eliminate_indirect", "nt": Ai, "via": Aj})
            else:
                substituted.append(p)
        g[Ai] = substituted
        # 直接左递归
        rec = [p for p in g[Ai] if p and p[0] == Ai]
        nonrec = [p for p in g[Ai] if not (p and p[0] == Ai)]
        if rec:
            Ap = _fresh(Ai, nts)
            g[Ai] = [beta + (Ap,) for beta in nonrec] or [(Ap,)]
            g[Ap] = [p[1:] + (Ap,) for p in rec] + [()]
            order.append(Ap)
            trace.append({"step": "eliminate_direct", "nt": Ai, "fresh": Ap})
    return g


def _common_prefix(prods):
    if not prods:
        return ()
    pref = prods[0]
    for p in prods[1:]:
        k = 0
        while k < len(pref) and k < len(p) and pref[k] == p[k]:
            k += 1
        pref = pref[:k]
        if not pref:
            break
    return pref


def _left_factor(g, nts, trace):
    for A in list(g):
        prods = sorted(set(g[A]))
        changed = True
        while changed:
            changed = False
            groups: dict = {}
            for p in prods:
                key = p[0] if p else ()
                groups.setdefault(key, []).append(p)
            new = []
            for key, grp in groups.items():
                if key == () or len(grp) < 2:
                    new.extend(grp)
                    continue
                lcp = _common_prefix(grp)
                if not lcp:
                    new.extend(grp)
                    continue
                Ap = _fresh(A, nts)
                new.append(lcp + (Ap,))
                g[Ap] = sorted({p[len(lcp):] for p in grp})
                trace.append({"step": "left_factor", "nt": A, "prefix": list(lcp), "fresh": Ap})
                changed = True
            prods = sorted(set(new))
        g[A] = prods
    return g


def first_follow(grammar, start: str | None = None, factor: bool = True) -> dict:
    """消除左递归（间接+直接）、提取左公因子，计算 FIRST / FOLLOW / SELECT。

    factor=False 时只消除左递归不提左公因子（LL(1) 冲突判定需在原文法结构上看 SELECT 重叠）。
    """
    g, start, nts, terms = _parse_grammar(grammar, start)
    original = {A: [list(p) for p in prods] for A, prods in g.items()}
    trace = []
    g = _eliminate_left_recursion(g, start, trace)
    nts = set(g)
    if factor:
        g = _left_factor(g, nts, trace)
    first = _compute_first(g, nts)
    follow = _compute_follow(g, start, nts, first)
    select = []
    for A in sorted(g):
        for idx, p in enumerate(g[A]):
            fs = _first_of_seq(p, first, nts)
            sel = fs - {EPS}
            if EPS in fs:
                sel |= follow[A]
            select.append({"lhs": A, "index": idx, "rhs": list(p), "select": _fmt_set(sel)})
    return {"start": start, "original": original,
            "grammar": {A: [list(p) for p in g[A]] for A in sorted(g)},
            "nonterminals": sorted(nts), "terminals": sorted(terms),
            "first": {A: _fmt_set(first[A]) for A in sorted(nts)},
            "follow": {A: _fmt_set(follow[A]) for A in sorted(nts)},
            "select": select, "trace": trace}


# ---------------------------------------------------------------- LL(1)

def _tokenize(s):
    s = s.strip()
    return s.split() if " " in s else list(s)


def ll1(grammar, start: str | None = None, input: str | None = None) -> dict:
    """LL(1) 冲突判定、预测分析表构造与逐步栈分析。"""
    ff = first_follow(grammar, start, factor=False)
    g = {A: [tuple(p) for p in prods] for A, prods in ff["grammar"].items()}
    nts = set(g)
    terms = set(ff["terminals"]) | {END}
    select_map = {(s["lhs"], s["index"]): set(s["select"]) for s in ff["select"]}
    table: dict = {A: {} for A in g}
    conflicts = []
    for A in sorted(g):
        for idx, p in enumerate(g[A]):
            for t in sorted(select_map[(A, idx)]):
                if t in table[A]:
                    other = table[A][t]
                    conflicts.append({"nt": A, "terminal": t,
                                      "productions": [other, idx],
                                      "kind": "LL1-conflict"})
                    if isinstance(table[A][t], int):
                        table[A][t] = [table[A][t], idx]
                    else:
                        table[A][t].append(idx)
                else:
                    table[A][t] = idx
    is_ll1 = not conflicts
    out = {"is_ll1": is_ll1, "conflicts": conflicts,
           "table": {A: {t: (v if isinstance(v, int) else v) for t, v in sorted(row.items())}
                     for A, row in sorted(table.items())},
           "first": ff["first"], "follow": ff["follow"], "grammar": ff["grammar"],
           "start": ff["start"], "trace": ff["trace"]}
    if input is not None:
        out["parse"] = _ll1_parse(g, table, ff["start"], _tokenize(input), is_ll1)
    return out


def _ll1_parse(g, table, start, tokens, is_ll1):
    stack = [END, start]
    inp = list(tokens) + [END]
    steps = []
    ip = 0
    for _ in range(10000):
        top = stack[-1]
        cur = inp[ip] if ip < len(inp) else END
        steps.append({"stack": list(stack), "input": inp[ip:], "top": top, "lookahead": cur})
        if top == END and cur == END:
            return {"accepted": True, "steps": steps, "error": None}
        if top == END or top not in g:
            if top == cur:
                stack.pop()
                ip += 1
                continue
            return {"accepted": False, "steps": steps,
                    "error": f"栈顶 {top} 与输入 {cur} 不匹配"}
        row = table.get(top, {})
        if cur not in row:
            return {"accepted": False, "steps": steps,
                    "error": f"表[{top}][{cur}] 为空，无法推导"}
        idx = row[cur]
        if isinstance(idx, list):
            return {"accepted": False, "steps": steps,
                    "error": f"表[{top}][{cur}] 冲突（非 LL(1)），分析中止"}
        stack.pop()
        for sym in reversed(g[top][idx]):
            stack.append(sym)
    return {"accepted": False, "steps": steps, "error": "步数超限"}


# ---------------------------------------------------------------- LR(0) / SLR(1)

def lr_slr(grammar, start: str | None = None, input: str | None = None) -> dict:
    """LR(0) 规范项目集族与 DFA、LR(0)/SLR(1) 分析表（标注冲突）与移进-归约栈模拟。"""
    g, start, nts, terms = _parse_grammar(grammar, start)
    # 编号产生式：增广 S' -> S 为 0，其余按 (lhs 排序, 原顺序)
    aug = start + "'"
    while aug in g:
        aug += "'"
    prods = [(aug, (start,))]
    for A in sorted(g):
        for p in g[A]:
            prods.append((A, p))
    first = _compute_first(g, nts)
    follow = _compute_follow(g, start, nts, first)
    follow_aug = {aug: {END}}
    follow_aug.update(follow)
    all_nts = nts | {aug}

    def closure(items):
        items = set(items)
        changed = True
        while changed:
            changed = False
            for (pi, dot) in list(items):
                A, rhs = prods[pi]
                if dot < len(rhs):
                    B = rhs[dot]
                    if B in all_nts:
                        for pj, (B2, _) in enumerate(prods):
                            if B2 == B and (pj, 0) not in items:
                                items.add((pj, 0))
                                changed = True
        return frozenset(items)

    def goto(items, X):
        moved = set()
        for (pi, dot) in items:
            A, rhs = prods[pi]
            if dot < len(rhs) and rhs[dot] == X:
                moved.add((pi, dot + 1))
        return closure(moved) if moved else frozenset()

    start_item = closure({(0, 0)})
    states = [start_item]
    index = {start_item: 0}
    trans: dict = {}
    symbols = sorted(terms | all_nts)
    queue = [0]
    while queue:
        si = queue.pop(0)
        I = states[si]
        for X in symbols:
            J = goto(I, X)
            if not J:
                continue
            if J not in index:
                index[J] = len(states)
                states.append(J)
                queue.append(index[J])
            trans[(si, X)] = index[J]

    def build_table(slr):
        action: dict = {i: {} for i in range(len(states))}
        goto_tab: dict = {i: {} for i in range(len(states))}
        conflicts = []
        for i, I in enumerate(states):
            for (pi, dot) in sorted(I):
                A, rhs = prods[pi]
                if dot < len(rhs):
                    X = rhs[dot]
                    if X in terms and (i, X) in trans:
                        _put(action[i], X, f"s{trans[(i, X)]}", conflicts, i, slr)
                else:
                    if pi == 0:
                        _put(action[i], END, "acc", conflicts, i, slr)
                    else:
                        targets = sorted(follow_aug.get(A, set())) if slr else sorted(terms | {END})
                        for t in targets:
                            _put(action[i], t, f"r{pi}", conflicts, i, slr)
            for X in sorted(all_nts):
                if (i, X) in trans:
                    goto_tab[i][X] = trans[(i, X)]
        return action, goto_tab, conflicts

    def _put(cell, t, val, conflicts, i, slr):
        if t in cell and cell[t] != val:
            a, b = cell[t], val
            kind = ("shift-reduce" if {a[0], b[0]} == {"s", "r"}
                    else "reduce-reduce" if a[0] == "r" and b[0] == "r" else "conflict")
            conflicts.append({"state": i, "terminal": t, "entries": [a, b], "kind": kind})
            if isinstance(cell[t], list):
                if val not in cell[t]:
                    cell[t].append(val)
            else:
                cell[t] = [cell[t], val]
        else:
            cell[t] = val

    lr0_action, lr0_goto, lr0_conf = build_table(slr=False)
    slr_action, slr_goto, slr_conf = build_table(slr=True)
    items_repr = []
    for i, I in enumerate(states):
        items_repr.append({"state": i, "items": sorted(
            f"{prods[pi][0]} -> {' '.join(prods[pi][1][:dot])} · {' '.join(prods[pi][1][dot:])}".strip()
            for (pi, dot) in I)})
    out = {"states": len(states), "productions": [f"{i}: {A} -> {' '.join(p) or EPS}"
                                                  for i, (A, p) in enumerate(prods)],
           "items": items_repr,
           "goto": [{"from": i, "symbol": X, "to": j} for (i, X), j in sorted(trans.items())],
           "lr0_table": {i: dict(sorted(row.items())) for i, row in lr0_action.items()},
           "slr_table": {i: dict(sorted(row.items())) for i, row in slr_action.items()},
           "lr0_goto": {i: dict(sorted(row.items())) for i, row in lr0_goto.items()},
           "lr0_conflicts": lr0_conf, "slr_conflicts": slr_conf,
           "is_lr0": not lr0_conf, "is_slr1": not slr_conf,
           "first": {A: _fmt_set(first[A]) for A in sorted(nts)},
           "follow": {A: _fmt_set(follow[A]) for A in sorted(nts)},
           "trace": items_repr}
    if input is not None:
        out["parse"] = _lr_parse(prods, slr_action, slr_goto, _tokenize(input), not slr_conf)
    return out


def _lr_parse(prods, action, goto, tokens, clean):
    state_stack = [0]
    sym_stack = []
    inp = list(tokens) + [END]
    ip = 0
    steps = []
    for _ in range(10000):
        s = state_stack[-1]
        cur = inp[ip] if ip < len(inp) else END
        steps.append({"states": list(state_stack), "symbols": list(sym_stack),
                      "input": inp[ip:], "lookahead": cur})
        cell = action.get(s, {})
        if cur not in cell:
            return {"accepted": False, "steps": steps, "error": f"状态 {s} 对 {cur} 无动作"}
        act = cell[cur]
        if isinstance(act, list):
            return {"accepted": False, "steps": steps,
                    "error": f"状态 {s} 对 {cur} 冲突 {act}（非 SLR(1)），分析中止"}
        if act == "acc":
            return {"accepted": True, "steps": steps, "error": None}
        if act[0] == "s":
            state_stack.append(int(act[1:]))
            sym_stack.append(cur)
            ip += 1
        elif act[0] == "r":
            pi = int(act[1:])
            A, rhs = prods[pi]
            for _ in rhs:
                state_stack.pop()
                sym_stack.pop()
            top = state_stack[-1]
            if A not in goto.get(top, {}):
                return {"accepted": False, "steps": steps, "error": f"GOTO[{top}][{A}] 缺失"}
            state_stack.append(goto[top][A])
            sym_stack.append(A)
    return {"accepted": False, "steps": steps, "error": "步数超限"}

# ---------------------------------------------------------------- 正则 → NFA → DFA → 最小化

class _RegexParser:
    def __init__(self, s):
        self.s = s
        self.i = 0

    def peek(self):
        return self.s[self.i] if self.i < len(self.s) else None

    def parse(self):
        node = self.expr()
        if self.i != len(self.s):
            raise ValueError(f"正则表达式在位置 {self.i} 有多余字符：{self.s!r}")
        return node

    def expr(self):
        node = self.term()
        while self.peek() == "|":
            self.i += 1
            node = ("alt", node, self.term())
        return node

    def term(self):
        node = None
        while self.peek() is not None and self.peek() not in "|)":
            f = self.factor()
            node = f if node is None else ("cat", node, f)
        if node is None:
            node = ("eps",)
        return node

    def factor(self):
        atom = self.atom()
        while self.peek() in ("*", "+", "?"):
            op = self.peek()
            self.i += 1
            atom = (op, atom)
        return atom

    def atom(self):
        c = self.peek()
        if c is None:
            raise ValueError("正则表达式意外结束")
        if c == "(":
            self.i += 1
            node = self.expr()
            if self.peek() != ")":
                raise ValueError("正则缺少右括号")
            self.i += 1
            return node
        if c in "|)*+?":
            raise ValueError(f"正则位置 {self.i} 出现非法字符 {c!r}")
        self.i += 1
        if c == "ε":
            return ("eps",)
        return ("sym", c)


def _thompson(node, trans, counter):
    """返回 (start, accept)；trans: {state: [(symbol|None, state)]}。"""
    def new():
        counter[0] += 1
        trans[counter[0]] = []
        return counter[0]
    kind = node[0]
    if kind == "eps":
        s, a = new(), new()
        trans[s].append((None, a))
        return s, a
    if kind == "sym":
        s, a = new(), new()
        trans[s].append((node[1], a))
        return s, a
    if kind == "cat":
        s1, a1 = _thompson(node[1], trans, counter)
        s2, a2 = _thompson(node[2], trans, counter)
        trans[a1].append((None, s2))
        return s1, a2
    if kind == "alt":
        s, a = new(), new()
        s1, a1 = _thompson(node[1], trans, counter)
        s2, a2 = _thompson(node[2], trans, counter)
        trans[s].append((None, s1))
        trans[s].append((None, s2))
        trans[a1].append((None, a))
        trans[a2].append((None, a))
        return s, a
    if kind == "*":
        s, a = new(), new()
        s1, a1 = _thompson(node[1], trans, counter)
        trans[s].append((None, s1))
        trans[s].append((None, a))
        trans[a1].append((None, s1))
        trans[a1].append((None, a))
        return s, a
    if kind == "+":
        s1, a1 = _thompson(node[1], trans, counter)
        trans[a1].append((None, s1))
        return s1, a1
    if kind == "?":
        s, a = new(), new()
        s1, a1 = _thompson(node[1], trans, counter)
        trans[s].append((None, s1))
        trans[s].append((None, a))
        trans[a1].append((None, a))
        return s, a
    raise ValueError(f"未知正则节点 {kind}")


def _eclosure(states, trans):
    stack = list(states)
    seen = set(states)
    while stack:
        s = stack.pop()
        for sym, t in trans.get(s, []):
            if sym is None and t not in seen:
                seen.add(t)
                stack.append(t)
    return frozenset(seen)


def _move(states, sym, trans):
    out = set()
    for s in states:
        for sy, t in trans.get(s, []):
            if sy == sym:
                out.add(t)
    return out


def _subset_dfa(nfa_start, nfa_accept, trans, alphabet, max_states=20000):
    start = _eclosure({nfa_start}, trans)
    states = [start]
    index = {start: 0}
    dtrans: dict = {}
    accept = set()
    queue = [0]
    trace = []
    while queue:
        si = queue.pop(0)
        S = states[si]
        if nfa_accept in S:
            accept.add(si)
        row = {}
        for sym in alphabet:
            U = _eclosure(_move(S, sym, trans), trans)
            if not U:
                continue
            if U not in index:
                if len(states) >= max_states:
                    raise ValueError(f"DFA 子集构造状态数超过上限 {max_states}（正则过于歧义，拒绝以防 ReDoS）")
                index[U] = len(states)
                states.append(U)
                queue.append(index[U])
            row[sym] = index[U]
        dtrans[si] = row
        trace.append({"dfa_state": si, "nfa_states": sorted(S), "transitions": dict(row)})
    return {"start": 0, "accept": sorted(accept), "transitions": dtrans,
            "num_states": len(states)}, trace


def _hopcroft(dfa, alphabet):
    n = dfa["num_states"]
    accept = set(dfa["accept"])
    nonaccept = set(range(n)) - accept
    parts = [p for p in (accept, nonaccept) if p]
    trans = dfa["transitions"]

    def inv(block, sym):
        return {s for s in range(n) if trans.get(s, {}).get(sym) in block}

    worklist = list(parts)
    while worklist:
        A = worklist.pop(0)
        for sym in alphabet:
            X = inv(A, sym)
            if not X:
                continue
            new_parts = []
            for Y in parts:
                inter = Y & X
                diff = Y - X
                if inter and diff:
                    new_parts.extend([inter, diff])
                    if Y in worklist:
                        worklist.remove(Y)
                        worklist.extend([inter, diff])
                    else:
                        worklist.append(inter if len(inter) <= len(diff) else diff)
                else:
                    new_parts.append(Y)
            parts = new_parts
    # 按含 start 的块优先、块内最小状态号排序，重编号
    blocks = sorted(parts, key=lambda b: (0 if dfa["start"] in b else 1, min(b)))
    block_of = {}
    for i, b in enumerate(blocks):
        for s in b:
            block_of[s] = i
    mtrans: dict = {i: {} for i in range(len(blocks))}
    for i, b in enumerate(blocks):
        rep = min(b)
        for sym, t in trans.get(rep, {}).items():
            mtrans[i][sym] = block_of[t]
    maccept = sorted({block_of[s] for s in accept})
    return {"start": block_of[dfa["start"]], "accept": maccept, "transitions": mtrans,
            "num_states": len(blocks)}, [sorted(b) for b in blocks]


def _dfa_match(dfa, s):
    cur = dfa["start"]
    for ch in s:
        row = dfa["transitions"].get(cur, {})
        if ch not in row:
            return False
        cur = row[ch]
    return cur in dfa["accept"]


def regex_dfa(regex: str, input: str | None = None, minimize: bool = True) -> dict:
    """正则 → Thompson NFA → 子集构造 DFA → Hopcroft 最小化 DFA，并可判定输入串匹配。"""
    if not isinstance(regex, str):
        raise ValueError("regex 必须是字符串")
    if re.search(r"\|\||^\||\|$|\(\||\|\)", regex):
        raise ValueError(f"正则含空分支（||、首尾 | 或 (|、|)）：{regex!r}")
    try:
        node = _RegexParser(regex).parse()
    except ValueError as e:
        raise ValueError(f"正则解析失败：{e}") from None
    trans: dict = {}
    counter = [0]
    nfa_start, nfa_accept = _thompson(node, trans, counter)
    alphabet = sorted({sy for edges in trans.values() for sy, _ in edges if sy is not None})
    dfa, sub_trace = _subset_dfa(nfa_start, nfa_accept, trans, alphabet)
    out = {"regex": regex, "alphabet": alphabet, "nfa_states": counter[0],
           "dfa_states": dfa["num_states"], "dfa": dfa,
           "trace": [{"step": "thompson", "nfa_states": counter[0], "alphabet": alphabet},
                     {"step": "subset_construction", "states": sub_trace}]}
    if minimize:
        mdfa, partitions = _hopcroft(dfa, alphabet)
        out["min_dfa_states"] = mdfa["num_states"]
        out["min_dfa"] = mdfa
        out["trace"].append({"step": "hopcroft", "partitions": partitions,
                             "min_states": mdfa["num_states"]})
    if input is not None:
        target = out.get("min_dfa", dfa)
        out["input"] = input
        out["matches"] = _dfa_match(target, input)
    return out


# ---------------------------------------------------------------- TAC DAG / 数据流 / 寄存器分配

def _parse_tac(line):
    line = line.strip()
    m = re.match(r"(\w+)\s*=\s*(.+)", line)
    if m:
        lhs, rhs = m.group(1), m.group(2).strip()
        bm = re.match(r"(\w+)\s*([+\-*/%<>=!]+|==|!=|<=|>=)\s*(\w+)", rhs)
        if bm:
            return {"kind": "binop", "dst": lhs, "op": bm.group(2),
                    "a": bm.group(1), "b": bm.group(3)}
        return {"kind": "copy", "dst": lhs, "src": rhs}
    if re.match(r"(if\s+.+\s+goto\s+\w+|goto\s+\w+)", line):
        return {"kind": "jump", "text": line}
    raise ValueError(f"无法解析三地址码：{line!r}")


def _tac_vars(ins):
    if ins["kind"] == "binop":
        return [ins["a"], ins["b"]], [ins["dst"]]
    if ins["kind"] == "copy":
        return ([ins["src"]] if re.fullmatch(r"[A-Za-z_]\w*", ins["src"]) else []), [ins["dst"]]
    return [], []


def _build_dag(tac):
    nodes = []          # {"id", "label", "children": [ids], "names": [附着变量]}
    node_key = {}
    var_node = {}
    optimized = []
    eliminated = 0
    trace = []

    def leaf(name):
        if name in var_node:
            return var_node[name]
        nid = len(nodes)
        nodes.append({"id": nid, "label": name, "children": [], "names": [name]})
        var_node[name] = nid
        return nid

    def interior(op, a, b):
        key = (op, a, b)
        if key in node_key:
            return node_key[key], True
        nid = len(nodes)
        nodes.append({"id": nid, "label": op, "children": [a, b], "names": []})
        node_key[key] = nid
        return nid, False

    for line in tac:
        ins = _parse_tac(line)
        if ins["kind"] == "binop":
            na = leaf(ins["a"])
            nb = leaf(ins["b"])
            nid, reused = interior(ins["op"], na, nb)
            if reused:
                eliminated += 1
                rep = nodes[nid]["names"][0] if nodes[nid]["names"] else ins["dst"]
                optimized.append(f"{ins['dst']} = {rep}")
            else:
                optimized.append(f"{ins['dst']} = {ins['a']} {ins['op']} {ins['b']}")
            nodes[nid]["names"] = [n for n in nodes[nid]["names"] if n != ins["dst"]]
            nodes[nid]["names"].append(ins["dst"])
            var_node[ins["dst"]] = nid
            trace.append({"line": line, "node": nid, "reused": reused})
        elif ins["kind"] == "copy":
            if re.fullmatch(r"[A-Za-z_]\w*", ins["src"]):
                nid = leaf(ins["src"])
                nodes[nid]["names"] = [n for n in nodes[nid]["names"] if n != ins["dst"]]
                nodes[nid]["names"].append(ins["dst"])
                var_node[ins["dst"]] = nid
            else:
                nid = len(nodes)
                nodes.append({"id": nid, "label": ins["src"], "children": [], "names": [ins["dst"]]})
                var_node[ins["dst"]] = nid
            optimized.append(f"{ins['dst']} = {ins['src']}")
            trace.append({"line": line, "node": nid, "reused": False})
        else:
            optimized.append(line)
    return nodes, optimized, eliminated, trace


def _liveness(blocks, edges):
    succ = {b: [] for b in blocks}
    for u, v in edges:
        if u not in blocks or v not in blocks:
            raise ValueError(f"控制流边 {u}->{v} 的端点不在基本块里")
        succ[u].append(v)
    use, defn = {}, {}
    for b, lines in blocks.items():
        u, d = set(), set()
        for line in lines:
            ins = _parse_tac(line)
            uses, defs = _tac_vars(ins)
            for x in uses:
                if x not in d:
                    u.add(x)
            for x in defs:
                d.add(x)
        use[b], defn[b] = u, d
    IN = {b: set() for b in blocks}
    OUT = {b: set() for b in blocks}
    order = sorted(blocks, reverse=True)
    rounds = []
    for _ in range(1000):
        changed = False
        for b in order:
            new_out = set().union(*(IN[s] for s in succ[b])) if succ[b] else set()
            new_in = use[b] | (new_out - defn[b])
            if new_in != IN[b] or new_out != OUT[b]:
                IN[b], OUT[b] = new_in, new_out
                changed = True
        rounds.append({"IN": {b: sorted(IN[b]) for b in sorted(blocks)},
                       "OUT": {b: sorted(OUT[b]) for b in sorted(blocks)}})
        if not changed:
            break
    return IN, OUT, succ, rounds


def _interference(blocks, OUT):
    edges = set()
    nodes = set()

    def clique(vs):
        vs = sorted(vs)
        for i in range(len(vs)):
            nodes.add(vs[i])
            for j in range(i + 1, len(vs)):
                edges.add((vs[i], vs[j]))

    for b, lines in blocks.items():
        live = set(OUT[b])
        clique(live)  # 出口处同时活跃的变量两两干涉
        for line in reversed(lines):
            ins = _parse_tac(line)
            uses, defs = _tac_vars(ins)
            for d in defs:
                nodes.add(d)
                for l in live:
                    if l != d:
                        edges.add(tuple(sorted((d, l))))
                live.discard(d)
            for u in uses:
                nodes.add(u)
                live.add(u)
            clique(live)  # 该指令处同时活跃的变量两两干涉
    return nodes, edges


def _colorable(nodes, edges, k):
    adj = {n: set() for n in nodes}
    for a, b in edges:
        adj[a].add(b)
        adj[b].add(a)
    order = sorted(nodes, key=lambda n: (-len(adj[n]), n))
    color = {}

    def backtrack(i):
        if i == len(order):
            return True
        n = order[i]
        used = {color[m] for m in adj[n] if m in color}
        for c in range(k):
            if c not in used:
                color[n] = c
                if backtrack(i + 1):
                    return True
                del color[n]
        return False
    if len(nodes) > 24:
        # 大图用 DSATUR 贪心给出上界
        for n in order:
            used = {color[m] for m in adj[n] if m in color}
            c = 0
            while c in used:
                c += 1
            color[n] = c
        return max(color.values(), default=-1) + 1 <= k, color
    ok = backtrack(0)
    return ok, color


def dataflow_dag(tac: list | None = None, blocks: dict | None = None, edges: list | None = None,
                 registers: int | None = None) -> dict:
    """基本块 TAC 的 DAG 构造与公共子表达式消除；CFG 活跃变量不动点；图着色寄存器分配可行性。

    给 tac（单基本块三地址码列表）→ DAG + 优化后 TAC + 消除计数；
    给 blocks（{块名: [TAC]}）+ edges（控制流边）→ IN/OUT 不动点 + 干涉图；
    再给 registers=k → k-着色可行性判定。
    """
    out: dict = {}
    if tac is not None:
        if not isinstance(tac, (list, tuple)) or not tac:
            raise ValueError("tac 必须是非空三地址码列表")
        nodes, optimized, eliminated, trace = _build_dag(list(tac))
        out.update({"dag": nodes, "optimized_tac": optimized, "eliminated": eliminated,
                    "dag_nodes": len(nodes), "trace": trace})
    if blocks is not None:
        if not isinstance(blocks, dict) or not blocks:
            raise ValueError("blocks 必须是非空 {块名: [TAC]} 字典")
        edges = list(edges or [])
        IN, OUT, succ, rounds = _liveness(blocks, edges)
        nodes, ig = _interference(blocks, OUT)
        out.update({"liveness": {"IN": {b: sorted(IN[b]) for b in sorted(blocks)},
                                 "OUT": {b: sorted(OUT[b]) for b in sorted(blocks)}},
                    "successors": {b: sorted(succ[b]) for b in sorted(blocks)},
                    "interference": {"nodes": sorted(nodes), "edges": [list(e) for e in sorted(ig)]},
                    "dataflow_trace": rounds})
        if registers is not None:
            _pos_int_local(registers, "registers")
            ok, coloring = _colorable(nodes, ig, registers)
            out["registers"] = registers
            out["colorable"] = ok
            out["coloring"] = {n: coloring.get(n) for n in sorted(nodes)}
    if not out:
        raise ValueError("需要 tac（DAG）或 blocks（数据流）至少一项")
    return out


def _pos_int_local(x, what):
    if isinstance(x, bool) or not isinstance(x, int) or x < 1:
        raise ValueError(f"{what} 必须是正整数，收到 {x!r}")


REGISTRY = {
    "compiler.regex_dfa": regex_dfa,
    "compiler.first_follow": first_follow,
    "compiler.ll1": ll1,
    "compiler.lr_slr": lr_slr,
    "compiler.dataflow_dag": dataflow_dag,
}
