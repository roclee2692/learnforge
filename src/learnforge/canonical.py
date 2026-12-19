"""通用图/树精确规范标号（Canonical Labeling）。

图：Weisfeiler-Lehman 颜色细化 + 确定性个体化-回溯最小规范编码。
顶点任意置换（含对称自同构与多边权图）命中同一规范编码；拓扑或边权实质不同绝不碰撞。
树：AHU（Aho-Hopcroft-Ullman）规范编码。
"""
from __future__ import annotations


def _adjacency(nodes, edges, directed):
    idx = {n: i for i, n in enumerate(nodes)}
    n = len(nodes)
    W = [[None] * n for _ in range(n)]
    for e in edges:
        u, v, w = e[0], e[1], e[2] if len(e) > 2 else 1
        i, j = idx[u], idx[v]
        W[i][j] = w
        if not directed:
            W[j][i] = w
    return W


def _wl_refine(W, directed, partition):
    """对有序胞腔划分做 WL 细化直至稳定。返回 (cells, color_of_vertex)。"""
    n = len(W)
    cells = [list(c) for c in partition]

    def color_map():
        cm = {}
        for ci, cell in enumerate(cells):
            for v in cell:
                cm[v] = ci
        return cm

    while True:
        cm = color_map()
        sig = {}
        for v in range(n):
            nb = []
            for u in range(n):
                if W[v][u] is not None:
                    nb.append((cm[u], W[v][u], 0))
                if directed and W[u][v] is not None:
                    nb.append((cm[u], W[u][v], 1))
            sig[v] = (cm[v], tuple(sorted(nb)))
        # 按签名分裂胞腔（保持确定性顺序）
        new_cells = []
        split = False
        for cell in cells:
            groups = {}
            for v in cell:
                groups.setdefault(sig[v], []).append(v)
            if len(groups) > 1:
                split = True
            for key in sorted(groups, key=lambda k: str(k)):
                new_cells.append(sorted(groups[key]))
        cells = new_cells
        if not split:
            break
    return cells, color_map()


def _encode(W, order):
    rows = []
    for i in order:
        row = []
        for j in order:
            w = W[i][j]
            row.append("." if w is None else str(w))
        rows.append(",".join(row))
    return ";".join(rows)


def canonical_graph(nodes, edges, directed=False, marks=None):
    """返回图的规范编码字符串（顶点置换不变、非同构不碰撞）。

    nodes: 顶点名列表；edges: [u,v,w]（w 缺省 1）。WL 细化 + 个体化回溯取最小邻接编码。
    marks: 需保持角色的 distinguished 顶点名列表（如 source/sink），按序优先个体化，
    使规范编码在保持这些顶点角色的置换下不变。
    """
    if not nodes:
        return ""
    W = _adjacency(nodes, edges, directed)
    n = len(nodes)
    idx = {nm: i for i, nm in enumerate(nodes)}
    marked = [idx[m] for m in (marks or []) if m in idx]
    # 初始胞腔：marked 顶点各成单元素胞腔（按 marks 顺序），其余按不变量分组
    cells = [[v] for v in marked]
    rest = [v for v in range(n) if v not in marked]
    init = {}
    for v in rest:
        outw = tuple(sorted(W[v][u] for u in range(n) if W[v][u] is not None))
        inw = tuple(sorted(W[u][v] for u in range(n) if W[u][v] is not None)) if directed else outw
        init.setdefault((len(outw), len(inw), outw, inw), []).append(v)
    cells += [sorted(init[k]) for k in sorted(init, key=lambda k: str(k))]
    cells, _ = _wl_refine(W, directed, cells)

    best = [None]

    def search(cells):
        # 找第一个非单元素胞腔
        target = None
        for ci, cell in enumerate(cells):
            if len(cell) > 1:
                target = ci
                break
        if target is None:
            order = [cell[0] for cell in cells]
            enc = _encode(W, order)
            if best[0] is None or enc < best[0]:
                best[0] = enc
            return
        cell = cells[target]
        for v in cell:
            new_cells = []
            for ci, c in enumerate(cells):
                if ci == target:
                    new_cells.append([v])
                    rest = [x for x in c if x != v]
                    if rest:
                        new_cells.append(rest)
                else:
                    new_cells.append(list(c))
            refined, _ = _wl_refine(W, directed, new_cells)
            search(refined)

    search(cells)
    return best[0] if best[0] is not None else _encode(W, list(range(n)))


def canonical_tree(children, root=0):
    """AHU 树规范编码。children: {node: [child,...]}（有根树）。返回规范字符串。"""
    def enc(v):
        sub = sorted(enc(c) for c in children.get(v, []))
        return "(" + "".join(sub) + ")"
    return enc(root)


def canonical_undirected_tree(nodes, edges):
    """无根无向树的 AHU 规范编码（取所有可能根的最小编码，置换不变）。"""
    adj = {n: [] for n in nodes}
    for e in edges:
        u, v = e[0], e[1]
        adj[u].append(v)
        adj[v].append(u)

    def rooted_enc(root):
        def enc(v, parent):
            sub = sorted(enc(c, v) for c in adj[v] if c != parent)
            return "(" + "".join(sub) + ")"
        return enc(root, None)
    return min(rooted_enc(r) for r in nodes)