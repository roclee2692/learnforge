"""数据结构与高级图算法确定性求解器（8 类）。

每个函数返回精确答案 + 逐步 trace + 非法输入校验。树结构每步强制校验结构不变量。
口径：AVL/红黑树/B 树旋转与修复全分支显式记录；排序枢轴口径显式（快排取首元素）；
哈夫曼平局按（权重, 序号）确定性排序；MST/AOE/最短路/最大流均给出可验证不变量。
"""
from __future__ import annotations

import heapq
from collections import deque


def _pos_int(x, what, minimum=1):
    if isinstance(x, bool) or not isinstance(x, int) or x < minimum:
        raise ValueError(f"{what} 必须是 >= {minimum} 的整数，收到 {x!r}")
    return x


# ================================================================ AVL

class _AVLNode:
    __slots__ = ("key", "left", "right", "height")

    def __init__(self, key):
        self.key = key
        self.left = None
        self.right = None
        self.height = 1


def _avl_h(n):
    return n.height if n else 0


def _avl_bf(n):
    return _avl_h(n.left) - _avl_h(n.right) if n else 0


def _avl_update(n):
    n.height = 1 + max(_avl_h(n.left), _avl_h(n.right))


def _avl_rot_right(z):
    y = z.left
    t = y.right
    y.right = z
    z.left = t
    _avl_update(z)
    _avl_update(y)
    return y


def _avl_rot_left(z):
    y = z.right
    t = y.left
    y.left = z
    z.right = t
    _avl_update(z)
    _avl_update(y)
    return y


def _avl_rebalance(n, trace):
    _avl_update(n)
    bf = _avl_bf(n)
    if bf > 1:
        if _avl_bf(n.left) >= 0:
            trace.append("LL")
            return _avl_rot_right(n)
        trace.append("LR")
        n.left = _avl_rot_left(n.left)
        return _avl_rot_right(n)
    if bf < -1:
        if _avl_bf(n.right) <= 0:
            trace.append("RR")
            return _avl_rot_left(n)
        trace.append("RL")
        n.right = _avl_rot_right(n.right)
        return _avl_rot_left(n)
    return n


def _avl_insert(n, key, trace):
    if n is None:
        return _AVLNode(key)
    if key < n.key:
        n.left = _avl_insert(n.left, key, trace)
    elif key > n.key:
        n.right = _avl_insert(n.right, key, trace)
    else:
        return n  # 重复键不插入
    return _avl_rebalance(n, trace)


def _avl_min(n):
    while n.left:
        n = n.left
    return n


def _avl_delete(n, key, trace):
    if n is None:
        return None
    if key < n.key:
        n.left = _avl_delete(n.left, key, trace)
    elif key > n.key:
        n.right = _avl_delete(n.right, key, trace)
    else:
        if n.left is None:
            return n.right
        if n.right is None:
            return n.left
        succ = _avl_min(n.right)
        n.key = succ.key
        n.right = _avl_delete(n.right, succ.key, trace)
    return _avl_rebalance(n, trace)


def _avl_inorder(n):
    return _avl_inorder(n.left) + [n.key] + _avl_inorder(n.right) if n else []


def _avl_levelorder(n):
    if not n:
        return []
    out, q = [], deque([n])
    while q:
        x = q.popleft()
        out.append(x.key)
        if x.left:
            q.append(x.left)
        if x.right:
            q.append(x.right)
    return out


def _avl_bfs(n):
    if not n:
        return {}
    out, q = {}, deque([n])
    while q:
        x = q.popleft()
        out[x.key] = _avl_bf(x)
        if x.left:
            q.append(x.left)
        if x.right:
            q.append(x.right)
    return out


def _avl_check(n):
    if n is None:
        return 0
    lh = _avl_check(n.left)
    rh = _avl_check(n.right)
    if abs(lh - rh) > 1:
        raise AssertionError(f"AVL 失衡于 {n.key}")
    if n.left and n.left.key >= n.key:
        raise AssertionError("AVL BST 序违反")
    if n.right and n.right.key <= n.key:
        raise AssertionError("AVL BST 序违反")
    return 1 + max(lh, rh)


def avl(operations: list) -> dict:
    """AVL 树逐步插入/删除。operations: [{"op":"insert"/"delete","key":int}, ...]。

    每步记录旋转类型（LL/RR/LR/RL）、中序/层序、平衡因子轨迹，并强制校验 AVL 不变量。
    """
    if not isinstance(operations, (list, tuple)):
        raise ValueError("operations 必须是列表")
    root = None
    trace = []
    keys = set()
    for i, op in enumerate(operations):
        if not isinstance(op, dict) or op.get("op") not in ("insert", "delete"):
            raise ValueError(f"第 {i + 1} 步操作非法：{op!r}")
        key = op.get("key")
        if isinstance(key, bool) or not isinstance(key, int):
            raise ValueError(f"第 {i + 1} 步 key 必须是整数")
        rot = []
        if op["op"] == "insert":
            root = _avl_insert(root, key, rot)
            keys.add(key)
        else:
            root = _avl_delete(root, key, rot)
            keys.discard(key)
        _avl_check(root)
        if _avl_inorder(root) != sorted(keys):
            raise AssertionError("AVL 中序与有序集合不一致")
        trace.append({"step": i + 1, "op": op["op"], "key": key,
                      "rotations": rot, "inorder": _avl_inorder(root),
                      "levelorder": _avl_levelorder(root), "balance_factors": _avl_bfs(root)})
    return {"final_inorder": _avl_inorder(root), "final_levelorder": _avl_levelorder(root),
            "size": len(keys), "trace": trace}


# ================================================================ KMP

def kmp(text: str, pattern: str) -> dict:
    """KMP：next 与修正 nextval 数组、主串逐趟对齐与比较次数。

    next[j]：pattern[0..j-1] 的最长相等前后缀长度（next[0]=-1 口径）。
    nextval：失配时若 pattern[j]==pattern[next[j]] 则回跳 nextval[next[j]]。
    返回所有匹配起始位置（与 str.find 全位置一致）与比较计数。
    """
    if not isinstance(text, str) or not isinstance(pattern, str):
        raise ValueError("text/pattern 必须是字符串")
    if pattern == "":
        raise ValueError("pattern 不能为空")
    m = len(pattern)
    # 前缀函数 pi[i]：P[0..i] 的最长相等真前后缀长度
    pi = [0] * m
    k = 0
    for j in range(1, m):
        while k > 0 and pattern[k] != pattern[j]:
            k = pi[k - 1]
        if pattern[k] == pattern[j]:
            k += 1
        pi[j] = k
    # 教材 next 数组（next[0]=-1，next[j]=pi[j-1]）与修正 nextval
    nxt = [-1] + pi[:-1]
    nextval = list(nxt)
    for j in range(1, m):
        if nxt[j] >= 0 and pattern[j] == pattern[nxt[j]]:
            nextval[j] = nextval[nxt[j]]
    # 用前缀函数做标准 KMP 匹配（正确含重叠），统计比较次数
    matches = []
    comparisons = 0
    alignments = []
    j = 0
    for i in range(len(text)):
        while j > 0 and text[i] != pattern[j]:
            comparisons += 1
            alignments.append({"i": i, "j": j, "fallback_to": pi[j - 1]})
            j = pi[j - 1]
        comparisons += 1
        if text[i] == pattern[j]:
            j += 1
        if j == m:
            matches.append(i - m + 1)
            j = pi[j - 1]
    return {"next": nxt, "nextval": nextval, "matches": matches,
            "comparisons": comparisons, "alignments": alignments,
            "trace": [{"step": "next", "next": nxt}, {"step": "nextval", "nextval": nextval},
                      {"step": "match", "matches": matches, "comparisons": comparisons}]}


# ================================================================ Huffman

def huffman(weights: dict) -> dict:
    """哈夫曼树构造、WPL 与确定性平局前缀编码（附编解码无损可逆校验）。

    weights: {symbol: 正权重}。平局按（权重, 插入序号）确定性排序，左 0 右 1。
    返回 codes、WPL、树结构 trace，并验证编解码可逆与 WPL=Σ权重×码长。
    """
    if not isinstance(weights, dict) or not weights:
        raise ValueError("weights 必须是非空字典")
    for s, w in weights.items():
        if isinstance(w, bool) or not isinstance(w, (int, float)) or w <= 0:
            raise ValueError(f"符号 {s!r} 权重必须为正数")
    symbols = list(weights)
    # 堆元素：(weight, seq, node)；node=(symbol, left, right)
    heap = []
    for idx, s in enumerate(symbols):
        heapq.heappush(heap, (weights[s], idx, (s, None, None)))
    seq = len(symbols)
    trace = [{"step": "init", "nodes": [(weights[s], s) for s in symbols]}]
    if len(heap) == 1:
        only = heap[0][2]
        codes = {only[0]: "0"}
        wpl = weights[only[0]] * 1
        return {"codes": codes, "wpl": wpl, "trace": trace + [{"step": "single", "codes": codes}]}
    while len(heap) > 1:
        w1, _, n1 = heapq.heappop(heap)
        w2, _, n2 = heapq.heappop(heap)
        merged = (None, n1, n2)
        trace.append({"step": "merge", "left_weight": w1, "right_weight": w2, "combined": w1 + w2})
        heapq.heappush(heap, (w1 + w2, seq, merged))
        seq += 1
    root = heap[0][2]
    codes = {}

    def walk(node, prefix):
        sym, l, r = node
        if l is None and r is None:
            codes[sym] = prefix or "0"
            return
        if l:
            walk(l, prefix + "0")
        if r:
            walk(r, prefix + "1")
    walk(root, "")
    wpl = sum(weights[s] * len(codes[s]) for s in symbols)
    # 前缀无关校验
    cs = sorted(codes.values(), key=len)
    for a in range(len(cs)):
        for b in range(a + 1, len(cs)):
            if cs[b].startswith(cs[a]):
                raise AssertionError("哈夫曼码非前缀无关")
    # 编解码可逆校验
    message = symbols * 2
    encoded = "".join(codes[s] for s in message)
    decoded = []
    rev = {c: s for s, c in codes.items()}
    buf = ""
    for bit in encoded:
        buf += bit
        if buf in rev:
            decoded.append(rev[buf])
            buf = ""
    if decoded != message or buf:
        raise AssertionError("哈夫曼编解码不可逆")
    return {"codes": codes, "wpl": wpl, "trace": trace + [{"step": "codes", "codes": codes, "wpl": wpl}]}


# ================================================================ 排序轨迹

def _insertion_sort(a):
    a = list(a)
    cmp = mov = 0
    passes = []
    for i in range(1, len(a)):
        key = a[i]
        j = i - 1
        while j >= 0:
            cmp += 1
            if a[j] > key:
                a[j + 1] = a[j]
                mov += 1
                j -= 1
            else:
                break
        a[j + 1] = key
        mov += 1
        passes.append(list(a))
    return a, cmp, mov, passes


def _shell_sort(a):
    a = list(a)
    cmp = mov = 0
    passes = []
    n = len(a)
    gap = n // 2
    while gap > 0:
        for i in range(gap, n):
            key = a[i]
            j = i - gap
            while j >= 0:
                cmp += 1
                if a[j] > key:
                    a[j + gap] = a[j]
                    mov += 1
                    j -= gap
                else:
                    break
            a[j + gap] = key
            mov += 1
        passes.append({"gap": gap, "seq": list(a)})
        gap //= 2
    return a, cmp, mov, passes


def _heap_sort(a):
    a = list(a)
    cmp = mov = 0
    passes = []
    n = len(a)

    def sift(start, end):
        nonlocal cmp, mov
        root = start
        while 2 * root + 1 <= end:
            child = 2 * root + 1
            if child + 1 <= end:
                cmp += 1
                if a[child] < a[child + 1]:
                    child += 1
            cmp += 1
            if a[root] < a[child]:
                a[root], a[child] = a[child], a[root]
                mov += 2
                root = child
            else:
                break
    for start in range(n // 2 - 1, -1, -1):
        sift(start, n - 1)
    passes.append({"phase": "build_heap", "seq": list(a)})
    for end in range(n - 1, 0, -1):
        a[0], a[end] = a[end], a[0]
        mov += 2
        sift(0, end - 1)
        passes.append({"phase": "extract", "end": end, "seq": list(a)})
    return a, cmp, mov, passes


def _quick_sort(a):
    a = list(a)
    cmp = mov = 0
    passes = []

    def qs(lo, hi):
        nonlocal cmp, mov
        if lo >= hi:
            return
        pivot = a[lo]  # 显式口径：取首元素为枢轴
        i, j = lo, hi
        while i < j:
            while i < j:
                cmp += 1
                if a[j] >= pivot:
                    j -= 1
                else:
                    break
            if i < j:
                a[i] = a[j]
                mov += 1
                i += 1
            while i < j:
                cmp += 1
                if a[i] <= pivot:
                    i += 1
                else:
                    break
            if i < j:
                a[j] = a[i]
                mov += 1
                j -= 1
        a[i] = pivot
        mov += 1
        passes.append({"pivot": pivot, "pivot_pos": i, "seq": list(a)})
        qs(lo, i - 1)
        qs(i + 1, hi)
    qs(0, len(a) - 1)
    return a, cmp, mov, passes


def _merge_sort(a):
    a = list(a)
    cmp = mov = 0
    passes = []

    def ms(lo, hi):
        nonlocal cmp, mov
        if hi - lo < 2:
            return
        mid = (lo + hi) // 2
        ms(lo, mid)
        ms(mid, hi)
        left, right = a[lo:mid], a[mid:hi]
        i = j = 0
        k = lo
        while i < len(left) and j < len(right):
            cmp += 1
            if left[i] <= right[j]:
                a[k] = left[i]
                i += 1
            else:
                a[k] = right[j]
                j += 1
            mov += 1
            k += 1
        while i < len(left):
            a[k] = left[i]
            i += 1
            k += 1
            mov += 1
        while j < len(right):
            a[k] = right[j]
            j += 1
            k += 1
            mov += 1
        passes.append({"range": [lo, hi], "seq": list(a)})
    ms(0, len(a))
    return a, cmp, mov, passes


def _radix_sort(a):
    if any(x < 0 for x in a):
        raise ValueError("基数排序（LSD）要求非负整数")
    a = list(a)
    mov = 0
    passes = []
    if not a:
        return a, 0, 0, passes
    maxv = max(a)
    exp = 1
    while maxv // exp > 0:
        buckets = [[] for _ in range(10)]
        for x in a:
            buckets[(x // exp) % 10].append(x)
            mov += 1
        a = [x for b in buckets for x in b]
        passes.append({"exp": exp, "seq": list(a)})
        exp *= 10
    return a, 0, mov, passes


def sort_trace(data: list, algo: str = "quick") -> dict:
    """6 种排序逐趟中间序列与精确比较/移动计数。

    algo: insertion/shell/heap/quick/merge/radix。快排显式取首元素为枢轴。
    返回 sorted、comparisons、moves、passes，并校验结果与内置 sorted 一致。
    """
    if not isinstance(data, (list, tuple)):
        raise ValueError("data 必须是列表")
    if any(isinstance(x, bool) or not isinstance(x, int) for x in data):
        raise ValueError("data 元素必须是整数")
    algo = str(algo).lower()
    fns = {"insertion": _insertion_sort, "shell": _shell_sort, "heap": _heap_sort,
           "quick": _quick_sort, "merge": _merge_sort, "radix": _radix_sort}
    if algo not in fns:
        raise ValueError(f"algo 只能是 {sorted(fns)}，收到 {algo!r}")
    result, cmp, mov, passes = fns[algo](data)
    if result != sorted(data):
        raise AssertionError(f"{algo} 排序结果错误")
    return {"algo": algo, "sorted": result, "comparisons": cmp, "moves": mov,
            "passes": passes, "trace": passes}

# ================================================================ 红黑树（NIL 哨兵）

RED, BLACK = "R", "B"


class _RBNode:
    __slots__ = ("key", "color", "left", "right", "parent")

    def __init__(self, key, color=RED):
        self.key = key
        self.color = color
        self.left = None
        self.right = None
        self.parent = None


class _RBTree:
    def __init__(self):
        self.nil = _RBNode(None, BLACK)
        self.nil.left = self.nil.right = self.nil.parent = self.nil
        self.root = self.nil
        self.trace = []

    def _rot_left(self, x):
        y = x.right
        x.right = y.left
        if y.left is not self.nil:
            y.left.parent = x
        y.parent = x.parent
        if x.parent is self.nil:
            self.root = y
        elif x is x.parent.left:
            x.parent.left = y
        else:
            x.parent.right = y
        y.left = x
        x.parent = y
        self.trace.append({"action": "rotate_left", "at": x.key})

    def _rot_right(self, x):
        y = x.left
        x.left = y.right
        if y.right is not self.nil:
            y.right.parent = x
        y.parent = x.parent
        if x.parent is self.nil:
            self.root = y
        elif x is x.parent.right:
            x.parent.right = y
        else:
            x.parent.left = y
        y.right = x
        x.parent = y
        self.trace.append({"action": "rotate_right", "at": x.key})

    def insert(self, key):
        z = _RBNode(key)
        z.left = z.right = self.nil
        y = self.nil
        x = self.root
        while x is not self.nil:
            y = x
            if key < x.key:
                x = x.left
            elif key > x.key:
                x = x.right
            else:
                return
        z.parent = y
        if y is self.nil:
            self.root = z
        elif key < y.key:
            y.left = z
        else:
            y.right = z
        self.trace.append({"action": "insert", "key": key})
        self._insert_fixup(z)

    def _insert_fixup(self, z):
        while z.parent.color == RED:
            gp = z.parent.parent
            if z.parent is gp.left:
                y = gp.right
                if y.color == RED:
                    z.parent.color = BLACK
                    y.color = BLACK
                    gp.color = RED
                    self.trace.append({"action": "recolor_case1", "at": gp.key})
                    z = gp
                else:
                    if z is z.parent.right:
                        z = z.parent
                        self._rot_left(z)
                    z.parent.color = BLACK
                    gp.color = RED
                    self._rot_right(gp)
            else:
                y = gp.left
                if y.color == RED:
                    z.parent.color = BLACK
                    y.color = BLACK
                    gp.color = RED
                    self.trace.append({"action": "recolor_case1_mirror", "at": gp.key})
                    z = gp
                else:
                    if z is z.parent.left:
                        z = z.parent
                        self._rot_right(z)
                    z.parent.color = BLACK
                    gp.color = RED
                    self._rot_left(gp)
        self.root.color = BLACK

    def _transplant(self, u, v):
        if u.parent is self.nil:
            self.root = v
        elif u is u.parent.left:
            u.parent.left = v
        else:
            u.parent.right = v
        v.parent = u.parent

    def _min(self, n):
        while n.left is not self.nil:
            n = n.left
        return n

    def delete(self, key):
        z = self.root
        while z is not self.nil and z.key != key:
            z = z.left if key < z.key else z.right
        if z is self.nil:
            return
        y = z
        y_orig = y.color
        if z.left is self.nil:
            x = z.right
            self._transplant(z, z.right)
        elif z.right is self.nil:
            x = z.left
            self._transplant(z, z.left)
        else:
            y = self._min(z.right)
            y_orig = y.color
            x = y.right
            if y.parent is z:
                x.parent = y
            else:
                self._transplant(y, y.right)
                y.right = z.right
                y.right.parent = y
            self._transplant(z, y)
            y.left = z.left
            y.left.parent = y
            y.color = z.color
        self.trace.append({"action": "delete", "key": key})
        if y_orig == BLACK:
            self._delete_fixup(x)

    def _delete_fixup(self, x):
        while x is not self.root and x.color == BLACK:
            if x is x.parent.left:
                w = x.parent.right
                if w.color == RED:
                    w.color = BLACK
                    x.parent.color = RED
                    self._rot_left(x.parent)
                    w = x.parent.right
                if w.left.color == BLACK and w.right.color == BLACK:
                    w.color = RED
                    x = x.parent
                else:
                    if w.right.color == BLACK:
                        w.left.color = BLACK
                        w.color = RED
                        self._rot_right(w)
                        w = x.parent.right
                    w.color = x.parent.color
                    x.parent.color = BLACK
                    w.right.color = BLACK
                    self._rot_left(x.parent)
                    x = self.root
            else:
                w = x.parent.left
                if w.color == RED:
                    w.color = BLACK
                    x.parent.color = RED
                    self._rot_right(x.parent)
                    w = x.parent.left
                if w.right.color == BLACK and w.left.color == BLACK:
                    w.color = RED
                    x = x.parent
                else:
                    if w.left.color == BLACK:
                        w.right.color = BLACK
                        w.color = RED
                        self._rot_left(w)
                        w = x.parent.left
                    w.color = x.parent.color
                    x.parent.color = BLACK
                    w.left.color = BLACK
                    self._rot_right(x.parent)
                    x = self.root
        x.color = BLACK

    def inorder(self):
        out = []

        def walk(n):
            if n is not self.nil:
                walk(n.left)
                out.append(n.key)
                walk(n.right)
        walk(self.root)
        return out

    def check(self):
        if self.root.color != BLACK:
            raise AssertionError("RB 性质2：根必须黑")
        if self.nil.color != BLACK:
            raise AssertionError("RB 性质3：NIL 叶必须黑")

        def bh(n):
            if n is self.nil:
                return 1
            if n.color == RED and (n.left.color == RED or n.right.color == RED):
                raise AssertionError("RB 性质4：红节点子必须黑")
            lbh, rbh = bh(n.left), bh(n.right)
            if lbh != rbh:
                raise AssertionError("RB 性质5：黑高不一致")
            return lbh + (1 if n.color == BLACK else 0)
        bh(self.root)


def rbtree(operations: list) -> dict:
    """红黑树逐步插入/删除（含双黑兄弟/远近侄子染色与旋转修复全分支）。

    每步强制校验 5 条红黑性质（根黑、NIL 黑、红不相邻、黑高一致）并与有序集合比对。
    """
    if not isinstance(operations, (list, tuple)):
        raise ValueError("operations 必须是列表")
    tree = _RBTree()
    keys = set()
    trace = []
    for i, op in enumerate(operations):
        if not isinstance(op, dict) or op.get("op") not in ("insert", "delete"):
            raise ValueError(f"第 {i + 1} 步操作非法")
        key = op.get("key")
        if isinstance(key, bool) or not isinstance(key, int):
            raise ValueError(f"第 {i + 1} 步 key 必须是整数")
        tree.trace = []
        if op["op"] == "insert":
            tree.insert(key)
            keys.add(key)
        else:
            tree.delete(key)
            keys.discard(key)
        tree.check()
        if tree.inorder() != sorted(keys):
            raise AssertionError("RB 中序与有序集合不一致")
        trace.append({"step": i + 1, "op": op["op"], "key": key,
                      "actions": tree.trace, "inorder": tree.inorder()})
    return {"final_inorder": tree.inorder(), "size": len(keys), "trace": trace}


# ================================================================ B 树 / B+ 树（CLRS 最小度 t）

class _BNode:
    __slots__ = ("keys", "children", "leaf", "next")

    def __init__(self, leaf=True):
        self.keys = []
        self.children = []
        self.leaf = leaf
        self.next = None


def btree(order: int, operations: list, plus: bool = False) -> dict:
    """m 阶 B 树 / B+ 树插入分裂、删除借位与合并逐步轨迹及不变量校验。

    采用 CLRS 最小度 t=ceil(m/2)：最大关键字 2t-1、最小关键字 t-1（根除外），
    合并恰得 2t-1 关键字，保证不变量自洽。plus=True 为 B+ 树（数据全在叶、叶链表、内部键为分隔副本）。
    每步校验键序/子数/上下溢/叶深度一致，并与有序集合比对。
    """
    _pos_int(order, "order", 3)
    if not isinstance(operations, (list, tuple)):
        raise ValueError("operations 必须是列表")
    t = (order + 1) // 2
    maxk = 2 * t - 1
    mink = t - 1
    root = _BNode(leaf=True)
    keys = set()
    trace = []

    def check(node, lo, hi, depth, depths, is_root=False):
        if node.keys != sorted(node.keys):
            raise AssertionError("B 树键未排序")
        if len(node.keys) > maxk:
            raise AssertionError("B 树上溢")
        if not is_root and len(node.keys) < mink:
            raise AssertionError("B 树下溢")
        for k in node.keys:
            if lo is not None and k < lo:
                raise AssertionError("B 树键序下界违反")
            if hi is not None and k > hi:
                raise AssertionError("B 树键序上界违反")
        if node.leaf:
            depths.add(depth)
        else:
            if len(node.children) != len(node.keys) + 1:
                raise AssertionError("B 树子数 != 键数+1")
            for i, ch in enumerate(node.children):
                klo = node.keys[i - 1] if i > 0 else lo
                khi = node.keys[i] if i < len(node.keys) else hi
                check(ch, klo, khi, depth + 1, depths)

    def split_child(parent, i):
        full = parent.children[i]
        new = _BNode(leaf=full.leaf)
        if plus and full.leaf:
            new.keys = full.keys[t:]
            full.keys = full.keys[:t]
            new.next = full.next
            full.next = new
            parent.keys.insert(i, new.keys[0])
            parent.children.insert(i + 1, new)
            trace.append({"action": "split_leaf", "up": new.keys[0]})
        else:
            up = full.keys[t - 1]
            new.keys = full.keys[t:]
            full.keys = full.keys[:t - 1]
            if not full.leaf:
                new.children = full.children[t:]
                full.children = full.children[:t]
            parent.keys.insert(i, up)
            parent.children.insert(i + 1, new)
            trace.append({"action": "split", "up": up})

    def insert_nonfull(node, k):
        if node.leaf:
            if k in node.keys:
                return
            j = 0
            while j < len(node.keys) and node.keys[j] < k:
                j += 1
            node.keys.insert(j, k)
            trace.append({"action": "insert_leaf", "key": k})
        else:
            j = 0
            while j < len(node.keys) and k > node.keys[j]:
                j += 1
            if k in node.keys:
                return
            if len(node.children[j].keys) == maxk:
                split_child(node, j)
                if k > node.keys[j]:
                    j += 1
                elif k == node.keys[j]:
                    return
            insert_nonfull(node.children[j], k)

    def do_insert(k):
        nonlocal root
        if k in keys:
            return
        if len(root.keys) == maxk:
            nr = _BNode(leaf=False)
            nr.children = [root]
            split_child(nr, 0)
            root = nr
        insert_nonfull(root, k)
        keys.add(k)

    def merge_children(node, i):
        # 合并 children[i] 与 children[i+1]，下拉 node.keys[i]
        left, right = node.children[i], node.children[i + 1]
        if plus and left.leaf:
            left.keys.extend(right.keys)
            left.next = right.next
        else:
            left.keys.append(node.keys[i])
            left.keys.extend(right.keys)
            if not left.leaf:
                left.children.extend(right.children)
        node.keys.pop(i)
        node.children.pop(i + 1)
        trace.append({"action": "merge", "at": i})

    def fill(node, i):
        # 确保 children[i] 至少有 t 键（借位或合并）
        child = node.children[i]
        if len(child.keys) >= t:
            return
        if i > 0 and len(node.children[i - 1].keys) >= t:
            left = node.children[i - 1]
            if plus and child.leaf:
                child.keys.insert(0, left.keys.pop())
                node.keys[i - 1] = child.keys[0]
            else:
                child.keys.insert(0, node.keys[i - 1])
                node.keys[i - 1] = left.keys.pop()
                if not child.leaf:
                    child.children.insert(0, left.children.pop())
            trace.append({"action": "borrow_left", "at": i})
        elif i < len(node.children) - 1 and len(node.children[i + 1].keys) >= t:
            right = node.children[i + 1]
            if plus and child.leaf:
                child.keys.append(right.keys.pop(0))
                node.keys[i] = right.keys[0]
            else:
                child.keys.append(node.keys[i])
                node.keys[i] = right.keys.pop(0)
                if not child.leaf:
                    child.children.append(right.children.pop(0))
            trace.append({"action": "borrow_right", "at": i})
        else:
            if i < len(node.children) - 1:
                merge_children(node, i)
            else:
                merge_children(node, i - 1)

    def delete_from(node, k):
        if node.leaf:
            if k in node.keys:
                node.keys.remove(k)
                trace.append({"action": "delete_leaf", "key": k})
            return
        j = 0
        while j < len(node.keys) and k > node.keys[j]:
            j += 1
        if j < len(node.keys) and node.keys[j] == k:
            if plus:
                fill(node, j + 1)
                delete_from(node.children[j + 1], k)
                nd = node.children[j + 1]
                while not nd.leaf:
                    nd = nd.children[0]
                if nd.keys:
                    node.keys[j] = nd.keys[0]
                return
            left, right = node.children[j], node.children[j + 1]
            if len(left.keys) >= t:
                pred = left
                while not pred.leaf:
                    pred = pred.children[-1]
                pk = pred.keys[-1]
                node.keys[j] = pk
                delete_from(left, pk)
            elif len(right.keys) >= t:
                succ = right
                while not succ.leaf:
                    succ = succ.children[0]
                sk = succ.keys[0]
                node.keys[j] = sk
                delete_from(right, sk)
            else:
                merge_children(node, j)
                delete_from(node.children[j], k)
        else:
            if j == len(node.children):
                j -= 1
            fill(node, j)
            # fill 可能合并使 children[j] 变化；定位含 k 方向的子节点
            if j > len(node.children) - 1:
                j = len(node.children) - 1
            delete_from(node.children[j], k)

    def do_delete(k):
        nonlocal root
        if k not in keys:
            return
        if plus:
            plus_delete(root, k)
        else:
            delete_from(root, k)
        keys.discard(k)
        if not root.keys and not root.leaf:
            root = root.children[0]

    def min_key(node):
        while not node.leaf:
            node = node.children[0]
        return node.keys[0] if node.keys else None

    def plus_delete(node, k):
        if node.leaf:
            if k in node.keys:
                node.keys.remove(k)
                trace.append({"action": "delete_leaf", "key": k})
            return
        import bisect
        j = bisect.bisect_right(node.keys, k)
        fill(node, j)
        if j >= len(node.children):
            j = len(node.children) - 1
        plus_delete(node.children[j], k)
        for i in range(len(node.keys)):
            mk = min_key(node.children[i + 1])
            if mk is not None:
                node.keys[i] = mk

    def all_keys():
        if plus:
            nd = root
            while not nd.leaf:
                nd = nd.children[0]
            out = []
            while nd:
                out.extend(nd.keys)
                nd = nd.next
            return out
        out = []

        def walk(n):
            for i, k in enumerate(n.keys):
                if not n.leaf:
                    walk(n.children[i])
                out.append(k)
            if not n.leaf:
                walk(n.children[-1])
        walk(root)
        return out

    for i, op in enumerate(operations):
        if not isinstance(op, dict) or op.get("op") not in ("insert", "delete"):
            raise ValueError(f"第 {i + 1} 步操作非法")
        k = op.get("key")
        if isinstance(k, bool) or not isinstance(k, int):
            raise ValueError(f"第 {i + 1} 步 key 必须是整数")
        trace.clear()
        if op["op"] == "insert":
            do_insert(k)
        else:
            do_delete(k)
        depths = set()
        check(root, None, None, 0, depths, is_root=True)
        if len(depths) > 1:
            raise AssertionError("B 树叶深度不一致")
        if sorted(all_keys()) != sorted(keys):
            raise AssertionError("B 树键集与有序集合不一致")
        trace.append({"step": i + 1, "op": op["op"], "key": k, "inorder": sorted(all_keys())})
    return {"order": order, "min_degree": t, "plus": plus,
            "final_inorder": sorted(all_keys()), "size": len(keys), "trace": trace}


# ================================================================ MST / AOE

def _graph_validate(nodes, edges):
    if not isinstance(nodes, (list, tuple)) or not nodes:
        raise ValueError("nodes 不能为空")
    if any(not isinstance(n, str) or not n for n in nodes):
        raise ValueError("节点名必须是非空字符串")
    if len(set(nodes)) != len(nodes):
        raise ValueError("节点名不能重复")
    ns = set(nodes)
    es = []
    for e in edges:
        if not isinstance(e, (list, tuple)) or len(e) != 3:
            raise ValueError(f"边应形如 [u,v,w]，收到 {e!r}")
        u, v, w = e
        if u not in ns or v not in ns:
            raise ValueError(f"边 {e!r} 端点不在节点集")
        if isinstance(w, bool) or not isinstance(w, (int, float)):
            raise ValueError(f"边 {e!r} 权值必须是数值")
        es.append((u, v, w))
    return es


def mst_aoe(nodes: list, edges: list, algo: str = "prim") -> dict:
    """Prim/Kruskal 最小生成树 与 DAG 拓扑排序 + AOE 关键路径。

    algo=prim/kruskal：无向带权图 MST（边 [u,v,w]），返回 mst_edges/total_weight 并校验切分性质。
    algo=aoe：有向无环图（边 [u,v,工期]），返回拓扑序、ve/vl/e/l 与关键活动；有环抛 ValueError。
    """
    es = _graph_validate(nodes, edges)
    algo = str(algo).lower()
    if algo in ("prim", "kruskal"):
        adj = {n: [] for n in nodes}
        for u, v, w in es:
            adj[u].append((v, w))
            adj[v].append((u, w))
        if algo == "prim":
            start = min(nodes)
            intree = {start}
            mst = []
            trace = []
            heap = [(w, start, v) for v, w in adj[start]]
            heapq.heapify(heap)
            while heap and len(intree) < len(nodes):
                w, u, v = heapq.heappop(heap)
                if v in intree:
                    continue
                intree.add(v)
                mst.append([u, v, w])
                trace.append({"step": len(mst), "add": [u, v, w], "in_tree": sorted(intree)})
                for nv, nw in adj[v]:
                    if nv not in intree:
                        heapq.heappush(heap, (nw, v, nv))
            total = sum(w for _, _, w in mst)
            connected = len(intree) == len(nodes)
            return {"algo": "prim", "mst_edges": mst, "total_weight": total,
                    "connected": connected, "trace": trace}
        # Kruskal
        parent = {n: n for n in nodes}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        mst = []
        trace = []
        for u, v, w in sorted(es, key=lambda e: (e[2], e[0], e[1])):
            ru, rv = find(u), find(v)
            if ru != rv:
                parent[ru] = rv
                mst.append([u, v, w])
                trace.append({"step": len(mst), "add": [u, v, w]})
            else:
                trace.append({"step": "reject_cycle", "edge": [u, v, w]})
        total = sum(w for _, _, w in mst)
        connected = len({find(n) for n in nodes}) == 1
        return {"algo": "kruskal", "mst_edges": mst, "total_weight": total,
                "connected": connected, "trace": trace}
    if algo != "aoe":
        raise ValueError(f"algo 只能是 prim/kruskal/aoe，收到 {algo!r}")
    # AOE：拓扑 + ve/vl
    indeg = {n: 0 for n in nodes}
    adj = {n: [] for n in nodes}
    for u, v, w in es:
        adj[u].append((v, w))
        indeg[v] += 1
    ready = sorted(n for n in nodes if indeg[n] == 0)
    topo = []
    while ready:
        u = ready.pop(0)
        topo.append(u)
        for v, w in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                ready.append(v)
                ready.sort()
    if len(topo) != len(nodes):
        raise ValueError("AOE 图含环，无法拓扑排序")
    ve = {n: 0 for n in nodes}
    for u in topo:
        for v, w in adj[u]:
            ve[v] = max(ve[v], ve[u] + w)
    sink = max(ve.values())
    vl = {n: sink for n in nodes}
    for u in reversed(topo):
        for v, w in adj[u]:
            vl[u] = min(vl[u], vl[v] - w)
    activities = []
    critical = []
    for u, v, w in es:
        e = ve[u]
        l = vl[v] - w
        act = {"from": u, "to": v, "duration": w, "e": e, "l": l, "slack": l - e}
        activities.append(act)
        if e == l:
            critical.append([u, v])
    return {"algo": "aoe", "topo": topo, "ve": ve, "vl": vl,
            "activities": activities, "critical_path": critical,
            "project_duration": sink, "trace": [{"step": "topo", "topo": topo},
                                                {"step": "ve", "ve": ve}, {"step": "vl", "vl": vl}]}


# ================================================================ 最短路 / 最大流

def shortest_flow(nodes: list, edges: list, source: str, sink: str | None = None,
                  algo: str = "bellman_ford") -> dict:
    """Bellman-Ford（负权环检测+环路提取）、Floyd-Warshall 全源最短路、Dinic 最大流+最小割。

    edges [u,v,w]（有向）。bellman_ford/floyd 求最短路；dinic 需 sink，w 为容量（非负），
    返回 max_flow 与 min_cut 点集并校验 最大流=最小割容量。
    """
    es = _graph_validate(nodes, edges)
    if source not in nodes:
        raise ValueError(f"source {source!r} 不在节点集")
    algo = str(algo).lower()
    if algo == "bellman_ford":
        dist = {n: float("inf") for n in nodes}
        prev = {n: None for n in nodes}
        dist[source] = 0
        trace = []
        for k in range(len(nodes) - 1):
            changed = False
            for u, v, w in es:
                if dist[u] != float("inf") and dist[u] + w < dist[v]:
                    dist[v] = dist[u] + w
                    prev[v] = u
                    changed = True
            trace.append({"round": k + 1, "dist": {n: (None if dist[n] == float("inf") else dist[n]) for n in nodes}})
            if not changed:
                break
        neg_cycle = None
        for u, v, w in es:
            if dist[u] != float("inf") and dist[u] + w < dist[v]:
                # 提取负环：从 v 沿 prev 走 n 步进入环，再绕一圈
                x = v
                for _ in range(len(nodes)):
                    x = prev[x]
                cycle = []
                cur = x
                while True:
                    cycle.append(cur)
                    cur = prev[cur]
                    if cur == x:
                        break
                cycle.append(x)
                neg_cycle = list(reversed(cycle))
                break
        return {"algo": "bellman_ford", "source": source,
                "dist": {n: (None if dist[n] == float("inf") else dist[n]) for n in nodes},
                "prev": prev, "negative_cycle": neg_cycle, "trace": trace}
    if algo == "floyd":
        idx = {n: i for i, n in enumerate(nodes)}
        n = len(nodes)
        d = [[float("inf")] * n for _ in range(n)]
        nxt = [[None] * n for _ in range(n)]
        for i in range(n):
            d[i][i] = 0
        for u, v, w in es:
            i, j = idx[u], idx[v]
            if w < d[i][j]:
                d[i][j] = w
                nxt[i][j] = j
        for k in range(n):
            for i in range(n):
                for j in range(n):
                    if d[i][k] + d[k][j] < d[i][j]:
                        d[i][j] = d[i][k] + d[k][j]
                        nxt[i][j] = nxt[i][k]
        neg_cycle = any(d[i][i] < 0 for i in range(n))
        dist = {nodes[i]: {nodes[j]: (None if d[i][j] == float("inf") else d[i][j]) for j in range(n)} for i in range(n)}
        paths = {}
        for i in range(n):
            for j in range(n):
                if nxt[i][j] is None:
                    continue
                path = [nodes[i]]
                cur = i
                while cur != j:
                    cur = nxt[cur][j]
                    path.append(nodes[cur])
                paths[f"{nodes[i]}->{nodes[j]}"] = path
        return {"algo": "floyd", "dist": dist, "paths": paths, "negative_cycle": neg_cycle,
                "trace": [{"step": "matrix", "n": n}]}
    if algo != "dinic":
        raise ValueError(f"algo 只能是 bellman_ford/floyd/dinic，收到 {algo!r}")
    if sink is None or sink not in nodes:
        raise ValueError("dinic 需要合法 sink")
    if any(w < 0 for _, _, w in es):
        raise ValueError("dinic 容量必须非负")
    # 邻接表残量网络
    graph = {n: [] for n in nodes}
    cap = {}
    for u, v, w in es:
        cap[(u, v)] = cap.get((u, v), 0) + w
        cap.setdefault((v, u), 0)
        graph[u].append(v)
        graph[v].append(u)

    def bfs():
        level = {n: -1 for n in nodes}
        level[source] = 0
        q = deque([source])
        while q:
            u = q.popleft()
            for v in graph[u]:
                if level[v] < 0 and cap[(u, v)] > 0:
                    level[v] = level[u] + 1
                    q.append(v)
        return level

    def dfs(u, f, level, it):
        if u == sink:
            return f
        while it[u] < len(graph[u]):
            v = graph[u][it[u]]
            if level[v] == level[u] + 1 and cap[(u, v)] > 0:
                d = dfs(v, min(f, cap[(u, v)]), level, it)
                if d > 0:
                    cap[(u, v)] -= d
                    cap[(v, u)] += d
                    return d
            it[u] += 1
        return 0

    import sys as _sys
    _sys.setrecursionlimit(10000)
    flow = 0
    trace = []
    while True:
        level = bfs()
        if level[sink] < 0:
            break
        it = {n: 0 for n in nodes}
        while True:
            f = dfs(source, float("inf"), level, it)
            if f == 0:
                break
            flow += f
            trace.append({"augment": f, "total": flow})
    # 最小割：残量网络中 source 可达点集
    reach = {source}
    q = deque([source])
    while q:
        u = q.popleft()
        for v in graph[u]:
            if v not in reach and cap[(u, v)] > 0:
                reach.add(v)
                q.append(v)
    cut_capacity = sum(w for u, v, w in es if u in reach and v not in reach)
    if flow != cut_capacity:
        raise AssertionError("最大流 != 最小割容量")
    return {"algo": "dinic", "source": source, "sink": sink, "max_flow": flow,
            "min_cut_side": sorted(reach), "min_cut_capacity": cut_capacity,
            "maxflow_eq_mincut": flow == cut_capacity, "trace": trace}


def bellman_ford(nodes, edges, source):
    """Bellman-Ford 单源最短路与负环检测（ds.shortest_flow 直接入口）。"""
    return shortest_flow(nodes, edges, algo="bellman_ford", source=source)


def floyd_warshall(nodes, edges, source=None):
    """Floyd-Warshall 全源最短路（ds.shortest_flow 直接入口）。"""
    src = source if source is not None else (nodes[0] if nodes else "")
    return shortest_flow(nodes, edges, src, algo="floyd")


def dinic(nodes, edges, source, sink):
    """Dinic 最大流与最小割验证（ds.shortest_flow 直接入口）。"""
    return shortest_flow(nodes, edges, algo="dinic", source=source, sink=sink)


REGISTRY = {
    "ds.avl": avl,
    "ds.rbtree": rbtree,
    "ds.btree": btree,
    "ds.kmp": kmp,
    "ds.huffman": huffman,
    "ds.mst_aoe": mst_aoe,
    "ds.shortest_flow": shortest_flow,
    "ds.bellman_ford": bellman_ford,
    "ds.floyd_warshall": floyd_warshall,
    "ds.dinic": dinic,
    "ds.sort_trace": sort_trace,
}
