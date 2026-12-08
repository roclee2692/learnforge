"""v0.3 核心算法管道：同构指纹去重、盲测防撞索引、蓝图统计与约束满足参数化出题。

红线（与 docs/ALGORITHM_SPEC.md 对应）：
- 除 reindex_holdout（只由 lf holdout add / lf holdout reindex 显式调用）外，
  本模块任何函数都不打开 holdout/ 下的题目原文，只读 holdout_index/ 的单向摘要与目录元数据。
- 索引未就绪（missing/corrupt/stale）时，写盘路径 fail-closed：拒绝落盘并提示 lf holdout reindex。
- 计算/SQL 候选题必须实时调求解器算出答案并通过 grading.verify，验算失败即丢弃。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import unicodedata
from pathlib import Path

from . import grade as grading
from . import verifiers
from .store import Data, LFError

INDEX_VERSION = 1
KNOWN_TYPES = {"choice", "judge", "fill", "calc", "sql", "short", "design", "code"}


# ---------------------------------------------------------------- 文本规范化与词元

def _norm_text(s) -> str:
    """空白/标点/全半角归一化：NFKC + casefold，去掉所有空白与标点，只留字母数字与汉字。"""
    s = unicodedata.normalize("NFKC", str(s)).casefold()
    return "".join(ch for ch in s if ch.isalnum())


def _tokens(text: str) -> list:
    """中英文混合词元：英文/数字词 + 汉字二元组（与教材检索同口径）。"""
    text = unicodedata.normalize("NFKC", str(text)).lower()
    out = re.findall(r"[a-z0-9_]+", text)
    for run in re.findall(r"[一-鿿]+", text):
        out += [run[i:i + 2] for i in range(len(run) - 1)] or [run]
    return out


def _sha(*parts) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


_ENTITY_PATTERNS = [
    r"(?:进程|线程|事务|节点|主机|路由器|部门|子网|进程名)\s*[A-Za-z][0-9]*",
    r"\bP[0-9]+\b", r"\bT[0-9]+\b", r"\b[A-Z]\b",
]


def _mask_entities(text: str) -> str:
    """把表层实体标签（进程A、P1、T2、节点B……）按首次出现顺序替换成 ENT0/ENT1/…，
    数值参数原样保留：重命名不变、变参可分。"""
    mapping: dict = {}
    pattern = re.compile("|".join(_ENTITY_PATTERNS))

    def sub(m):
        key = re.sub(r"\s+", "", m.group(0))
        if key not in mapping:
            mapping[key] = f"ENT{len(mapping)}"
        return mapping[key]
    return pattern.sub(sub, str(text))


# ---------------------------------------------------------------- 求解器参数规范化

def _attr_list(s) -> list:
    """保序解析属性串（_attrs 返回 frozenset 会丢顺序，双射重命名需要首现顺序）。"""
    if isinstance(s, (list, tuple, set, frozenset)):
        return list(s)
    s = str(s).strip()
    if any(ch in s for ch in ", ，、"):
        return [a.strip() for a in re.split(r"[,\s，、]+", s) if a.strip()]
    if re.fullmatch(r"[A-Z]*", s) and s:
        return list(s)
    return [s] if s else []


def _fd_pairs(fds) -> list:
    if isinstance(fds, str):
        fds = [f for f in re.split(r"[;；\n]+", fds) if f.strip()]
    out = []
    for f in fds:
        if isinstance(f, str):
            parts = re.split(r"\s*(?:->|→|=>)\s*", f.strip())
            if len(parts) != 2:
                return None  # 非法写法：退回原始规范化
            out.append((_attr_list(parts[0]), _attr_list(parts[1])))
        else:
            out.append((_attr_list(f[0]), _attr_list(f[1])))
    return out


def _canon_db_args(args: dict) -> dict:
    """函数依赖类参数：属性字母按首现顺序双射重命名（A/B/C 与 X/Y/Z 同构），
    依赖集排序后规范化；数值与结构保留。"""
    symbols: list = []
    for key in ("R", "attrs"):
        if key in args:
            for a in _attr_list(args[key]):
                if a not in symbols:
                    symbols.append(a)
    pairs = _fd_pairs(args.get("fds", [])) if "fds" in args else []
    if pairs is None:
        return json.loads(json.dumps(args, sort_keys=True, default=str))
    for l, r in pairs:
        for a in l + r:
            if a not in symbols:
                symbols.append(a)
    for s in args.get("schemas", []):
        for a in _attr_list(s):
            if a not in symbols:
                symbols.append(a)
    rename = {a: f"X{i}" for i, a in enumerate(symbols)}
    out = {k: v for k, v in args.items() if k not in ("R", "attrs", "fds", "schemas")}
    if "R" in args:
        out["R"] = sorted(rename[a] for a in _attr_list(args["R"]))
    if "attrs" in args:
        out["attrs"] = sorted(rename[a] for a in _attr_list(args["attrs"]))
    if "fds" in args:
        out["fds"] = sorted((tuple(sorted(rename[a] for a in l)), tuple(sorted(rename[a] for a in r)))
                            for l, r in pairs)
    if "schemas" in args:
        out["schemas"] = sorted(tuple(sorted(rename[a] for a in _attr_list(s))) for s in args["schemas"])
    return json.loads(json.dumps(out, sort_keys=True, default=str))


def _canon_args(fn: str, args: dict) -> dict:
    """按求解器家族做结构同构规范化：实体重命名不变，数值参数保留。"""
    args = json.loads(json.dumps(args, sort_keys=True, default=str))
    if fn.startswith("db.") and fn not in ("db.run_sql", "db.grade_sql", "db.serializable", "db.recovery",
                                           "db.check_set"):
        return _canon_db_args(args)
    if fn in ("os.cpu_sched",):
        out = dict(args)
        out["procs"] = [{k: v for k, v in p.items() if k != "name"} for p in args.get("procs", [])]
        return out
    if fn in ("os.banker", "os.check_banker_sequence"):
        return {k: v for k, v in args.items() if k != "names"}
    if fn == "cn.routing":
        from . import canonical as _canon
        return {"graph": _canon.canonical_graph(args.get("nodes", []), args.get("edges", []),
                                                directed=True, marks=[args.get("source")]),
                "algo": args.get("algo", "dijkstra")}
    if fn == "ds.mst_aoe":
        from . import canonical as _canon
        algo = args.get("algo", "prim")
        return {"graph": _canon.canonical_graph(args.get("nodes", []), args.get("edges", []),
                                                directed=(algo == "aoe")), "algo": algo}
    if fn == "ds.shortest_flow":
        from . import canonical as _canon
        marks = [args.get("source")]
        if args.get("sink"):
            marks.append(args["sink"])
        return {"graph": _canon.canonical_graph(args.get("nodes", []), args.get("edges", []),
                                                directed=True, marks=marks), "algo": args.get("algo", "bellman_ford")}
    if fn == "co.pipeline":
        return _canon_pipeline_args(args)
    if fn == "compiler.regex_dfa":
        return _canon_regex_args(args)
    if fn in ("compiler.first_follow", "compiler.ll1", "compiler.lr_slr"):
        return _canon_grammar_args(args)
    if fn == "compiler.dataflow_dag":
        return _canon_tac_args(args)
    return args


def _canon_pipeline_args(args: dict) -> dict:
    rename: dict = {}
    ins = []
    for p in args.get("instructions", []):
        for r in [p.get("dst")] + list(p.get("src", [])):
            if r and r not in rename:
                rename[r] = f"R{len(rename)}"
        ins.append({"dst": rename.get(p.get("dst")), "src": [rename.get(s) for s in p.get("src", [])],
                    "op": p.get("op", "add")})
    return {"instructions": ins, "forwarding": args.get("forwarding", True)}


def _canon_regex_args(args: dict) -> dict:
    regex = args.get("regex", "")
    rename: dict = {}
    out = []
    for ch in regex:
        if ch in "|*+?()":
            out.append(ch)
        else:
            if ch not in rename:
                rename[ch] = chr(ord("a") + len(rename))
            out.append(rename[ch])
    inp = args.get("input")
    if inp is not None:
        cin = []
        for ch in inp:
            if ch not in rename:
                rename[ch] = chr(ord("a") + len(rename))
            cin.append(rename[ch])
        inp = "".join(cin)
    return {"regex": "".join(out), "input": inp, "minimize": args.get("minimize", True)}


def _canon_grammar_args(args: dict) -> dict:
    g = args.get("grammar", {})
    if isinstance(g, str):
        return args  # 字符串文法不易安全重命名，保留原文（数值/结构仍由内容区分）
    start = args.get("start") or (next(iter(g)) if g else None)
    nt_order = ([start] if start in g else []) + [k for k in g if k != start]
    nt_rename = {nt: f"N{i}" for i, nt in enumerate(nt_order)}
    term_rename: dict = {}
    new_g: dict = {}
    for nt in nt_order:
        prods = g[nt]
        alts = prods if isinstance(prods, (list, tuple)) else [prods]
        new_alts = []
        for p in alts:
            toks = p.split() if isinstance(p, str) else list(p)
            new_toks = []
            for t in toks:
                if t in ("ε", "epsilon", "eps", ""):
                    new_toks.append("ε")
                elif t in nt_rename:
                    new_toks.append(nt_rename[t])
                else:
                    if t not in term_rename:
                        term_rename[t] = f"t{len(term_rename)}"
                    new_toks.append(term_rename[t])
            new_alts.append(" ".join(new_toks))
        new_g[nt_rename[nt]] = new_alts
    out = {"grammar": new_g, "start": nt_rename.get(start, start)}
    if "input" in args:
        toks = args["input"].split() if " " in args["input"] else list(args["input"])
        out["input"] = " ".join(term_rename.get(t, t) for t in toks)
    if "factor" in args:
        out["factor"] = args["factor"]
    return out


def _canon_tac_args(args: dict) -> dict:
    rename: dict = {}

    def rn(tok):
        if re.fullmatch(r"[A-Za-z_]\w*", tok):
            if tok not in rename:
                rename[tok] = f"v{len(rename)}"
            return rename[tok]
        return tok

    def canon_line(line):
        m = re.match(r"(\w+)\s*=\s*(.+)", line.strip())
        if m:
            lhs, rhs = rn(m.group(1)), m.group(2).strip()
            bm = re.match(r"(\w+)\s*([+\-*/%<>=!]+)\s*(\w+)", rhs)
            if bm:
                return f"{lhs} = {rn(bm.group(1))} {bm.group(2)} {rn(bm.group(3))}"
            return f"{lhs} = {rn(rhs)}"
        return line

    out = {}
    if "tac" in args:
        out["tac"] = [canon_line(l) for l in args["tac"]]
    if "blocks" in args:
        block_rename = {b: f"B{i}" for i, b in enumerate(args["blocks"])}
        out["blocks"] = {block_rename[b]: [canon_line(l) for l in lines]
                         for b, lines in args["blocks"].items()}
        if "edges" in args:
            out["edges"] = [[block_rename.get(u, u), block_rename.get(v, v)] for u, v in args["edges"]]
    if "registers" in args:
        out["registers"] = args["registers"]
    return out


def _spec_canon(spec: dict) -> dict:
    return {"fn": spec.get("fn"), "args": _canon_args(spec.get("fn", ""), spec.get("args", {})),
            "pick": sorted((spec.get("pick") or {}).items())}


# ---------------------------------------------------------------- 指纹

def fingerprint_question(q: dict) -> dict:
    """确定性纯本地指纹。

    exact_hash：空白/标点/全半角归一化后的精确哈希；
    param_hash：剥离表层实体命名差异后的结构与数值同构哈希（计算题按验算参数，
                SQL 按规范化语句，其余按实体掩码后的题干）；
    skeleton_hash：pack/type/concept/验算器名构成的题型骨架，仅用于多样性统计；
    tokens：中英文混合归一化词元。
    """
    stem = str(q.get("stem", ""))
    options = q.get("options") or {}
    opt_norm = sorted((_norm_text(k), _norm_text(v)) for k, v in options.items())
    exact_hash = _sha("exact", q.get("type", ""), _norm_text(stem), json.dumps(opt_norm, ensure_ascii=False))
    specs = q.get("verify") or []
    specs = specs if isinstance(specs, list) else [specs]
    checks = q.get("check") or {}
    if q.get("type") == "sql":
        ans = q.get("answer")
        sql_text = ans.get("sql", "") if isinstance(ans, dict) else str(ans or "")
        sql_norm = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", sql_text).casefold()).strip()
        param_hash = _sha("sql", sql_norm, json.dumps(sorted(q.get("datasets", []))))
    elif specs:
        canon = sorted((_spec_canon(sp) for sp in specs), key=lambda s: json.dumps(s, sort_keys=True, default=str))
        check_canon = sorted(({"fn": sp.get("fn"), "args": _canon_args(sp.get("fn", ""), sp.get("args", {}))}
                              for sp in checks.values()), key=lambda s: json.dumps(s, sort_keys=True, default=str))
        ans = q.get("answer")
        keys = sorted(ans) if isinstance(ans, dict) else ["_"]
        param_hash = _sha("calc", json.dumps(canon, sort_keys=True, default=str),
                          json.dumps(check_canon, sort_keys=True, default=str), json.dumps(keys))
    else:
        masked = _mask_entities(stem)
        opt_masked = sorted((_norm_text(k), _norm_text(_mask_entities(v))) for k, v in options.items())
        param_hash = _sha("text", q.get("type", ""), _norm_text(masked),
                          json.dumps(opt_masked, ensure_ascii=False))
    pack = q.get("pack") or (q.get("concept") or ["?"])[0].split(".")[0]
    skeleton_hash = _sha("skel", pack, q.get("type", ""), json.dumps(sorted(q.get("concept", []))),
                         json.dumps(sorted(sp.get("fn", "") for sp in specs)), json.dumps(sorted(checks)))
    tokens = _tokens(stem + " " + " ".join(str(v) for v in options.values()))
    return {"exact_hash": exact_hash, "param_hash": param_hash, "skeleton_hash": skeleton_hash, "tokens": tokens}


def _jaccard(a: list, b: list) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


# ---------------------------------------------------------------- 盲测防撞索引（零读取）

def _holdout_files(data: Data, pack: str) -> dict:
    """只取目录元数据（文件名/大小/mtime），绝不打开文件内容。"""
    hd = data.root / "holdout"
    sig: dict = {}
    if hd.is_dir():
        with os.scandir(hd) as it:
            for entry in it:
                if entry.name.startswith(pack) and entry.name.endswith(".jsonl"):
                    st = entry.stat(follow_symlinks=False)
                    sig[entry.name] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    return dict(sorted(sig.items()))


def _index_path(data: Data, pack: str) -> Path:
    return data.root / "holdout_index" / f"{pack}.json"


def holdout_status(data: Data, pack: str) -> tuple:
    """返回 (status, verified, index)。status ∈ none/fresh/missing/corrupt/stale。
    只读索引文件与目录元数据；索引未就绪时绝不偷读盲测原文补建。"""
    files = _holdout_files(data, pack)
    if not files:
        return "none", True, None
    path = _index_path(data, pack)
    if not path.exists():
        return "missing", False, None
    try:
        idx = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "corrupt", False, None
    if (not isinstance(idx, dict) or idx.get("version") != INDEX_VERSION
            or not isinstance(idx.get("files"), dict)
            or not isinstance(idx.get("exact"), list) or not isinstance(idx.get("param"), list)):
        return "corrupt", False, None
    if idx["files"] != files:
        return "stale", False, None
    return "fresh", True, idx


def reindex_holdout(data: Data, pack: str | None = None) -> dict:
    """显式授权（lf holdout add / lf holdout reindex）才能调用：读盲测原文，
    重建单向不可逆摘要索引。索引只存哈希与文件系统元数据签名，不存题号/题干/参数/答案。"""
    from .store import read_jsonl
    hd = data.root / "holdout"
    if pack:
        packs = [pack]
    else:
        names = sorted(e.name for e in os.scandir(hd)) if hd.is_dir() else []
        packs = sorted({n.split("-")[0].split(".")[0] for n in names if n.endswith(".jsonl")})
    out = {}
    for p in packs:
        files = _holdout_files(data, p)
        exact, param = set(), set()
        for name in files:
            for q in read_jsonl(hd / name, allow_holdout=True):
                fp = fingerprint_question(q)
                exact.add(fp["exact_hash"])
                param.add(fp["param_hash"])
        idx = {"version": INDEX_VERSION, "pack": p, "files": files,
               "exact": sorted(exact), "param": sorted(param)}
        path = _index_path(data, p)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
        out[p] = {"files": len(files), "hashes": len(exact), "status": "fresh"}
    return out


# ---------------------------------------------------------------- 查重

_BANK_INDEX_CACHE: dict = {}


def _bank_signature(data: Data) -> tuple:
    d = data.p("bank")
    if not d.exists():
        return (str(data.root), ())
    sig = []
    for f in sorted(d.glob("*.jsonl")):
        st = f.stat()
        sig.append((f.name, st.st_size, st.st_mtime_ns))
    return (str(data.root), tuple(sig))


def _get_bank_index(data: Data) -> dict:
    """按题库文件快照缓存倒排指纹索引：O(1) exact/param 匹配 + 词元倒排候选过滤。"""
    key = _bank_signature(data)
    cached = _BANK_INDEX_CACHE.get(key)
    if cached is not None:
        return cached
    bank = data.bank()
    exact_map: dict[str, list[str]] = {}
    param_map: dict[str, list[str]] = {}
    noncalc_tokens: dict[str, dict[str, set[str]]] = {}
    noncalc_inv: dict[str, dict[str, list[str]]] = {}
    for qid, bq in sorted(bank.items()):
        bfp = fingerprint_question(bq)
        exact_map.setdefault(bfp["exact_hash"], []).append(qid)
        param_map.setdefault(bfp["param_hash"], []).append(qid)
        if not (bq.get("verify") or bq.get("type") == "sql"):
            bp = data.pack_of(bq)
            tset = set(bfp["tokens"])
            noncalc_tokens.setdefault(bp, {})[qid] = tset
            inv = noncalc_inv.setdefault(bp, {})
            for tok in tset:
                inv.setdefault(tok, []).append(qid)
    idx = {"exact": exact_map, "param": param_map,
           "noncalc_tokens": noncalc_tokens, "noncalc_inv": noncalc_inv}
    if len(_BANK_INDEX_CACHE) > 16:
        _BANK_INDEX_CACHE.clear()
    _BANK_INDEX_CACHE[key] = idx
    return idx


def check_duplicate(data: Data, q: dict, *, threshold: float = 0.82) -> dict:
    """库内 + 盲测索引查重。返回 duplicate/exact/holdout_collision/holdout_verified/
    holdout_index_status/similarity/matched_ids/reason。盲测碰撞零泄露（matched_ids 为空）。"""
    fp = fingerprint_question(q)
    pack = q.get("pack") or (q.get("concept") or ["?"])[0].split(".")[0]
    bidx = _get_bank_index(data)
    matched: list[str] = []
    matched_set: set[str] = set()
    exact = False
    similarity = 0.0
    is_calc = bool(q.get("verify")) or q.get("type") == "sql"
    for qid in bidx["exact"].get(fp["exact_hash"], ()):
        if qid not in matched_set:
            matched.append(qid)
            matched_set.add(qid)
        exact = True
        similarity = 1.0
    for qid in bidx["param"].get(fp["param_hash"], ()):
        if qid not in matched_set:
            matched.append(qid)
            matched_set.add(qid)
        similarity = 1.0
    if not is_calc:
        qset = set(fp["tokens"])
        inv = bidx["noncalc_inv"].get(pack, {})
        tok_map = bidx["noncalc_tokens"].get(pack, {})
        candidates: set[str] = set()
        for tok in qset:
            candidates.update(inv.get(tok, ()))
        near: list[str] = []
        for qid in sorted(candidates):
            bset = tok_map[qid]
            union = len(qset | bset)
            sim = (len(qset & bset) / union) if union else 0.0
            if sim > similarity:
                similarity = sim
            if qid not in matched_set and sim >= threshold:
                near.append(qid)
                matched_set.add(qid)
        matched += near
    matched.sort()
    status, verified, idx = holdout_status(data, pack)
    collision = bool(idx and (fp["exact_hash"] in idx["exact"] or fp["param_hash"] in idx["param"]))
    duplicate = bool(matched) or collision or (not is_calc and similarity >= threshold)
    if collision:
        reason = "与盲测卷摘要索引碰撞（不展示盲测内容）"
    elif exact:
        reason = "与库内题目完全一致（归一化后）"
    elif matched:
        reason = "与库内题目结构同构或词元高度相似"
    elif not verified:
        reason = f"盲测索引状态 {status}：写盘前请先运行 lf holdout reindex"
    else:
        reason = "未发现重复"
    return {"duplicate": duplicate, "exact": exact, "holdout_collision": collision,
            "holdout_verified": verified, "holdout_index_status": status,
            "similarity": round(similarity, 4), "matched_ids": matched, "reason": reason}


# ---------------------------------------------------------------- 入库

def _validate_record(data: Data, q: dict) -> str | None:
    """Schema/题型/知识点校验，返回拒绝原因（None 表示通过）。"""
    if not isinstance(q, dict):
        return "记录不是 JSON 对象"
    if q.get("type") not in KNOWN_TYPES:
        return f"题型非法：{q.get('type')!r}（支持 {sorted(KNOWN_TYPES)}）"
    if not q.get("stem") or not str(q["stem"]).strip():
        return "缺少题干 stem"
    cs = q.get("concept")
    if not isinstance(cs, list) or not cs:
        return "concept 必须是非空列表"
    pack = q.get("pack")
    if pack not in data.packs():
        return f"学科包 {pack!r} 不存在"
    known = {c["id"] for c in data.concept_map(pack)}
    unknown = [c for c in cs if c not in known]
    if unknown:
        return f"知识点不在能力地图里：{unknown}"
    if "score" in q and (not isinstance(q["score"], (int, float)) or q["score"] <= 0):
        return f"score 必须是正数：{q['score']!r}"
    if q["type"] in ("choice", "judge", "fill", "calc", "sql") and "answer" not in q:
        return f"客观题（{q['type']}）缺少 answer 字段"
    if q.get("source") not in (None, "real", "gen", "seed"):
        return f"source 非法：{q.get('source')!r}"
    return None


def ingest_questions(data: Data, records: list, *, pack: str | None = None, source: str = "real",
                     paper: str | None = None, dry_run: bool = True, allow_near_dup: bool = False,
                     atomic: bool = True) -> dict:
    """批量入库：逐条 Schema 校验、知识点校验、库内/批内去重、盲碰撞检查、验算预检。

    dry_run 只读；holdout_verified=False 时写盘 fail-closed；
    atomic=True 任一拒绝则整批磁盘零变更；atomic=False 仅落盘合法题并写入 fingerprint。
    """
    accepted, rejected = [], []
    batch_fps: list = []
    statuses: dict = {}
    for i, rec in enumerate(records):
        q = dict(rec) if isinstance(rec, dict) else rec
        if isinstance(q, dict):
            if pack:
                q["pack"] = pack
            q.setdefault("pack", (q.get("concept") or ["?"])[0].split(".")[0])
            q["source"] = source
            if paper:
                q["papers"] = sorted(set(q.get("papers", []) + [paper]))
        why = _validate_record(data, q)
        if why is None:
            p = q["pack"]
            status, verified, idx = holdout_status(data, p)
            statuses[p] = (status, verified)
            fp = fingerprint_question(q)
            if idx and (fp["exact_hash"] in idx["exact"] or fp["param_hash"] in idx["param"]):
                why = "与盲测卷摘要索引碰撞（不展示盲测内容）"
            elif any(fp["exact_hash"] == b["exact_hash"] or fp["param_hash"] == b["param_hash"]
                     for b in batch_fps):
                why = "与批内另一条记录重复"
            else:
                dup = check_duplicate(data, q)
                if dup["duplicate"]:
                    near_only = (not dup["exact"] and not dup["holdout_collision"]
                                 and dup["similarity"] < 1.0)
                    if not (allow_near_dup and near_only):
                        why = dup["reason"] + (f"（{', '.join(dup['matched_ids'])}）" if dup["matched_ids"] else "")
            if why is None and (q.get("verify") or q.get("type") == "sql"):
                v = grading.verify(data, q)
                if v["ok"] is not True:
                    why = f"验算未通过：{v['reason']}"
            if why is None:
                batch_fps.append(fp)
        if why is None:
            accepted.append(q)
        else:
            rejected.append({"index": i, "id": q.get("id") if isinstance(q, dict) else None, "reason": why})
    all_verified = all(v for _, v in statuses.values()) if statuses else True
    worst = next((s for s, _ in statuses.values() if s not in ("fresh", "none")),
                 next(iter(statuses.values()), ("none", True))[0] if statuses else "none")
    saved_ids: list = []
    ok = not rejected
    if not dry_run:
        if not all_verified:
            ok = False
            rejected = rejected + [{"index": i, "id": q.get("id"),
                                    "reason": f"盲测索引未就绪（{worst}），fail-closed 拒绝落盘：请先运行 lf holdout reindex"}
                                   for i, q in enumerate(accepted)]
            accepted = []
        elif atomic and rejected:
            ok = False  # 整批零变更
        else:
            for q in accepted:
                q["fingerprint"] = {k: v for k, v in fingerprint_question(q).items() if k != "tokens"}
                saved = data.add_question(q)
                saved_ids.append(saved["id"])
            ok = not rejected
    return {"dry_run": dry_run, "ok": ok, "holdout_verified": all_verified,
            "holdout_index_status": worst, "accepted": accepted, "rejected": rejected, "saved_ids": saved_ids}


# ---------------------------------------------------------------- 蓝图

def build_blueprint(data: Data, pack: str, *, include_seed: bool = False, write: bool = False) -> dict:
    """从题库统计考点蓝图。默认只统计 source=="real"；任何情况下排除 gen 与 holdout。

    weights：按 score 计权（多知识点分摊 score/m）；count_weights：按题量计权（分摊 1/m）；
    types：按题型分值归一化。样本为 0 → source="insufficient"，绝不覆盖原 blueprint.yaml。
    """
    if pack not in data.packs():
        raise LFError(f"没有学科包 {pack}")
    cmap = data.concept_map(pack)
    known = [c["id"] for c in cmap]
    srcs = {"real", "seed"} if include_seed else {"real"}
    sample = [q for q in data.bank().values()
              if data.pack_of(q) == pack and q.get("source") in srcs]
    weights = {c: 0.0 for c in known}
    counts = {c: 0.0 for c in known}
    types: dict = {}
    for q in sample:
        cs = [c for c in q.get("concept", []) if c in weights]
        if not cs:
            continue
        m = len(cs)
        score = float(q.get("score", 0))
        for c in cs:
            weights[c] += score / m
            counts[c] += 1 / m
        types[q["type"]] = types.get(q["type"], 0.0) + score
    total_w, total_c, total_t = sum(weights.values()), sum(counts.values()), sum(types.values())
    weights = {c: round(w / total_w, 6) for c, w in weights.items()} if total_w else weights
    counts = {c: round(w / total_c, 6) for c, w in counts.items()} if total_c else counts
    types = {t: round(v / total_t, 6) for t, v in sorted(types.items())} if total_t else {}
    gaps = [c for c in known if weights.get(c, 0) == 0]
    written = False
    if sample and write:
        bp = {"source": "real+seed" if include_seed else "real", "sample_size": len(sample),
              "weights": weights, "count_weights": counts, "types": types}
        from . import yamlcompat as yaml
        data.p("packs", pack, "blueprint.yaml").write_text(
            "# 由 lf blueprint 从题库统计生成\n" + yaml.safe_dump(bp, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
        written = True
    return {"pack": pack, "source": ("real+seed" if include_seed else "real") if sample else "insufficient",
            "sample_size": len(sample), "weights": weights, "count_weights": counts, "types": types,
            "coverage_gaps": gaps, "written": written}


def _largest_remainder(weights: dict, total: int) -> dict:
    """最大余数法整数分配：总和恰为 total，平局按知识点 ID 字典序。"""
    if not weights or total <= 0:
        return {k: 0 for k in weights}
    s = sum(weights.values())
    quotas = {k: weights[k] / s * total for k in weights}
    slots = {k: math.floor(q) for k, q in quotas.items()}
    rest = total - sum(slots.values())
    order = sorted(weights, key=lambda k: (-(quotas[k] - slots[k]), k))
    for k in order[:rest]:
        slots[k] += 1
    return slots

# ---------------------------------------------------------------- 参数化模板库

_VERIFIER_HINTS: dict[str, list[str]] = {
    "os.cpu_sched": ["先按到达时间列出各进程，明确该调度算法是否抢占及平局规则。",
                     "画出甘特图并记录每个进程的完成时刻。",
                     "周转时间 = 完成时刻 - 到达时刻，等待时间 = 周转时间 - 服务时间，再求均值。"],
    "os.page_replace": ["逐个扫描页面访问序列，追踪当前物理块中的页面集合。",
                        "区分“缺页”（页面不在块内，含初始冷加载）与“置换”（块满时换出旧页）。",
                        "核对每一步淘汰策略（FIFO/LRU/OPT/CLOCK）是否严格一致。"],
    "os.banker": ["先逐进程计算 Need = Max - Allocation。",
                  "若含资源请求，先检查 Request ≤ Need 且 Request ≤ Available，再试分配。",
                  "反复寻找 Finish=False 且 Need ≤ Work 的进程，回收 Allocation 到 Work。"],
    "os.disk_sched": ["把磁道请求按算法规则排成服务序列，注意初始磁头位置与移动方向。",
                      "逐段累加相邻磁道差的绝对值得到总寻道长度。",
                      "最后用总寻道长度除以请求个数得到平均寻道长度。"],
    "os.addr_translate": ["由页面大小换算页内偏移位数，用整除/取模拆出页号与页内偏移。",
                          "查页表确认有效位并取出物理块号。",
                          "物理地址 = 物理块号 × 页面大小 + 页内偏移。"],
    "os.eat": ["区分快表命中（仅查 TLB + 1 次访存）与未命中（查 TLB + 查页表 + 访存）两条路径。",
               "按命中率与失效率加权求和，注意是否要求快表与内存并行查询。"],
    "os.page_table_levels": ["先算单页可容纳的页表项数 = 页面大小 / 页表项大小。",
                             "由逻辑地址位数减去页内偏移位数得到总页号位数，再按每级索引位数向上取整求级数。"],
    "os.inode_max": ["分别统计直接指针、一次/二次/三次间接指针各自能指向的数据块数。",
                     "每块可存地址项数 = 块大小 / 地址项字节数，累加总块数后乘以块大小。"],
    "os.bitmap": ["确认行号、列号与块号是从 0 还是从 1 开始编号。",
                  "用整除与取模在二维行列坐标和一维块号之间换算。"],
    "db.closure": ["初始化结果为待求属性集本身。",
                   "反复扫描所有函数依赖：若左部已被当前集合包含，则把右部并入，直到集合不再增长。"],
    "db.keys": ["先把属性分为 L（仅左部）、R（仅右部）、LR（左右都出现）、N（未出现）四类。",
                "L 与 N 类属性必在任何候选码中，先求其闭包；若覆盖全集即为唯一候选码。",
                "否则逐步并入 LR 类属性组合测试闭包，并保证极小性。"],
    "db.normal_form": ["先求出全部候选码，区分主属性与非主属性。",
                       "依次检查是否存在非主属性对码的部分依赖（2NF）、传递依赖（3NF）以及决定因素非超码（BCNF）。"],
    "db.min_cover": ["三步法：右部单属性化 → 去除冗余函数依赖 → 去除左部多余属性。",
                     "每删一条依赖或一个左部属性前，都用剩余依赖集求闭包验证是否可推回。"],
    "db.decompose_3nf": ["先求最小函数依赖集，把左部相同的依赖合并构成关系模式。",
                         "若没有任何分解子模式包含原关系的候选码，再补入一个候选码模式保证无损连接。"],
    "db.decompose_bcnf": ["检查每个子模式中所有投影依赖的左部是否为该子模式的超码。",
                          "若 X→Y 违背 BCNF，则按 (X∪Y) 与 (R-Y) 分解，直到全部满足 BCNF。"],
    "db.serializable": ["只关注不同事务访问同一数据项且至少一个是写操作（RW/WR/WW）的冲突对。",
                        "按冲突先后画前驱图有向边，判断图中是否有环。"],
    "db.recovery": ["从最后一个检查点向前确定当时活跃事务，向后扫描日志收集新开始、已提交与已中止事务。",
                    "已提交事务进 REDO，未提交且未写 abort 的事务进 UNDO。"],
    "cn.subnet": ["VLSM 先按主机需求从大到小排序，为每组找满足 2^h - 2 ≥ 主机数的最小主机位 h。",
                  "确认掩码前缀长度 /p = 32 - h，按对齐边界依次切分网络号、可用主机范围与广播地址。"],
    "cn.crc": ["在原数据比特串末尾补 r = len(生成多项式) - 1 个 0。",
               "按位异或（模 2 除法，不借位）持续对齐最高位 1，最终 r 位余数即 FCS。"],
    "cn.sliding_window": ["分别计算帧发送时延 t_trans = L / B 与传播时延 t_prop = RTT / 2。",
                          "检查窗口大小是否受限于序号位数（GBN ≤ 2^k - 1，SR ≤ 2^(k-1)），再算有效利用率并截断至 1。"],
    "cn.routing": ["Dijkstra 每轮选当前距离最小的未定节点松弛邻边；距离向量则按 Bellman-Ford 逐轮松弛全部边。",
                   "记录每轮距离表变化，确保最终最短路径与前驱一致。"],
    "cn.tcp_congestion": ["区分慢启动（每 RTT/ACK 指数增长至 ssthresh）与拥塞避免（线性增长）。",
                          "遇到 timeout 或 3dup 时先更新 ssthresh = max(cwnd // 2, 2)，再按 Tahoe / Reno 口径重置 cwnd。"],
}


def _default_hints(concept: str, type_: str, verify, stem: str, options) -> list[str]:
    fn = verify.get("fn") if isinstance(verify, dict) else (verify[0].get("fn") if isinstance(verify, list) and verify else None)
    if fn and fn in _VERIFIER_HINTS:
        return list(_VERIFIER_HINTS[fn])
    if type_ == "sql":
        return ["先确认涉及的表结构、连接键与过滤条件，避免把分组条件误写进 WHERE。",
                "检查边界情况（空分组、重复记录、NULL 值与排序去重），在多数据集下结果应一致。"]
    if type_ == "choice":
        return [f"回到知识点 {concept} 的核心定义与适用边界，先排除明显违背前置条件的选项。",
                "把题干中的限定词与剩余选项逐一比对，确认唯一严格成立的表述。"]
    if type_ == "judge":
        return [f"紧扣知识点 {concept} 的充要条件，尝试构造反例检验题干断言是否恒成立。",
                "特别留意绝对化表述（如“总是/必然/等价于”）在边界条件下是否失效。"]
    return [f"先明确题目对应的核心算法或定理（{concept}）的输入条件与输出口径。",
            "分步列出中间状态或关键公式，最后核对边界与单位。"]


def _mk(concept: str, type_: str, score: int, stem: str, answer, *, verify=None, check=None,
        explain: str = "", options=None, datasets=None, hints=None):
    q = {"concept": [concept], "type": type_, "score": score, "stem": stem, "answer": answer,
         "explain": explain, "difficulty": {"est": 0.45}}
    if verify is not None:
        q["verify"] = verify
    if check is not None:
        q["check"] = check
    if options is not None:
        q["options"] = options
    if datasets is not None:
        q["datasets"] = datasets
    q["hints"] = hints if hints is not None else _default_hints(concept, type_, verify, stem, options)
    return q


def _v(fn: str, args: dict, pick: dict | None = None) -> dict:
    sp = {"fn": fn, "args": args}
    if pick is not None:
        sp["pick"] = pick
    return sp


# ---- OS（10 类可验算模板） ----

def _t_os_sched(rng):
    n = rng.randint(3, 5)
    procs = [{"name": f"P{i + 1}", "arrive": rng.randint(0, 6), "burst": rng.randint(1, 9)} for i in range(n)]
    algo = rng.choice(["FCFS", "SJF", "SRTF", "HRRN", "RR"])
    args = {"procs": procs, "algo": algo}
    if algo == "RR":
        args["quantum"] = rng.randint(1, 4)
    r = verifiers.get("os.cpu_sched")(**args)
    desc = "；".join(f"{p['name']} 到达 {p['arrive']}、服务 {p['burst']}" for p in procs)
    qname = f"（时间片 {args['quantum']}）" if algo == "RR" else ""
    return _mk("os.sched.algos", "calc", 8,
               f"进程到达与服务时间如下：{desc}。采用 {algo}{qname} 调度，求平均周转时间与平均等待时间。",
               {"avg_turnaround": r["avg_turnaround"], "avg_wait": r["avg_wait"]},
               verify=_v("os.cpu_sched", args, {"avg_turnaround": "avg_turnaround", "avg_wait": "avg_wait"}),
               explain=f"{algo} 甘特图：{r['gantt']}；平均周转 {r['avg_turnaround']}，平均等待 {r['avg_wait']}。")


def _t_os_replace(rng):
    frames = rng.randint(3, 5)
    refs = [rng.randint(0, 7) for _ in range(rng.randint(12, 20))]
    algo = rng.choice(["FIFO", "LRU", "OPT", "CLOCK"])
    args = {"frames": frames, "refs": refs, "algo": algo}
    r = verifiers.get("os.page_replace")(**args)
    return _mk("os.vm.replace", "calc", 7,
               f"物理块 {frames} 个（初始为空），页面访问序列 {refs}。用 {algo} 置换算法，求缺页次数与置换次数。",
               {"faults": r["faults"], "replacements": r["replacements"]},
               verify=_v("os.page_replace", args, {"faults": "faults", "replacements": "replacements"}),
               explain=f"{algo}：缺页 {r['faults']} 次（含初始装入），置换 {r['replacements']} 次。")


def _t_os_banker(rng):
    n, m = rng.randint(3, 4), 3
    mx = [[rng.randint(1, 6) for _ in range(m)] for _ in range(n)]
    alloc = [[rng.randint(0, mx[i][j]) for j in range(m)] for i in range(n)]
    avail = [rng.randint(0, 4) for _ in range(m)]
    args = {"available": avail, "max": mx, "allocation": alloc}
    r = verifiers.get("os.banker")(**args)
    return _mk("os.deadlock.banker", "calc", 8,
               f"系统有 {m} 类资源，Available={avail}，Max={mx}，Allocation={alloc}（进程按行序 P0~P{n - 1}）。"
               f"判断当前状态是否安全，并给出 P0 的 Need 向量。",
               {"safe": r["safe"], "need_0": r["need"][0]},
               verify=_v("os.banker", args, {"safe": "safe", "need_0": "need.0"}),
               explain=f"Need = Max - Allocation；安全性检查结果：{'安全' if r['safe'] else '不安全'}。")


def _t_os_disk(rng):
    head = rng.randint(40, 160)
    reqs = sorted(rng.sample(range(0, 200), rng.randint(6, 9)))
    algo = rng.choice(["SSTF", "SCAN", "CSCAN"])
    direction = rng.choice(["up", "down"])
    args = {"head": head, "requests": reqs, "algo": algo, "direction": direction}
    r = verifiers.get("os.disk_sched")(**args)
    return _mk("os.io.disk", "calc", 7,
               f"磁头当前在 {head} 号柱面，向{'大号' if direction == 'up' else '小号'}方向移动，请求序列 {reqs}。"
               f"用 {algo}（SCAN/CSCAN 只走到最远请求即掉头，CSCAN 回程计入）求服务顺序与总寻道长度。",
               {"order": r["order"], "total": r["total"]},
               verify=_v("os.disk_sched", args, {"order": "order", "total": "total"}),
               explain=f"{algo} 服务顺序 {r['order']}，总寻道 {r['total']}。")


def _t_os_addr(rng):
    page_size = rng.choice([1024, 2048, 4096])
    frames = rng.sample(range(0, 16), 4)
    table = {str(i): frames[i] for i in range(4)}
    logical = rng.randint(0, 4 * page_size - 1)
    args = {"page_size": page_size, "page_table": table, "logical": logical}
    r = verifiers.get("os.addr_translate")(**args)
    return _mk("os.mem.paging", "calc", 6,
               f"页大小 {page_size} B，页表（页号→块号）{table}。逻辑地址 {logical} 对应的页号、页内偏移、块号与物理地址各是多少？",
               {"page": r["page"], "offset": r["offset"], "frame": r["frame"], "physical": r["physical"]},
               verify=_v("os.addr_translate", args,
                         {"page": "page", "offset": "offset", "frame": "frame", "physical": "physical"}),
               explain=f"页号 = {logical} // {page_size} = {r['page']}，偏移 {r['offset']}，物理地址 = 块号×页大小+偏移。")


def _t_os_eat(rng):
    mem = rng.choice([50, 100, 150, 200])
    hit = rng.choice([0.7, 0.75, 0.8, 0.85, 0.9, 0.95])
    tlb = rng.choice([10, 20, 30])
    levels = rng.choice([1, 2])
    args = {"mem_ns": mem, "hit_rate": hit, "tlb_ns": tlb, "levels": levels}
    r = verifiers.get("os.eat")(**args)
    return _mk("os.mem.paging", "calc", 6,
               f"内存访问 {mem} ns，快表查询 {tlb} ns，命中率 {hit:.0%}，{levels} 级页表（串行查找）。求有效访问时间 EAT。",
               {"eat": r["eat"]}, verify=_v("os.eat", args, {"eat": "eat"}),
               explain=r["formula"])


def _t_os_ptl(rng):
    va = rng.choice([32, 48, 64])
    page = rng.choice([1024, 2048, 4096, 8192])
    pte = rng.choice([4, 8])
    args = {"va_bits": va, "page_size": page, "pte_bytes": pte}
    r = verifiers.get("os.page_table_levels")(**args)
    return _mk("os.mem.multilevel", "calc", 6,
               f"虚拟地址 {va} 位，页大小 {page} B，页表项 {pte} B。求页内偏移位数、每页可容纳页表项数与所需页表级数。",
               {"offset_bits": r["offset_bits"], "entries_per_page": r["entries_per_page"], "levels": r["levels"]},
               verify=_v("os.page_table_levels", args,
                         {"offset_bits": "offset_bits", "entries_per_page": "entries_per_page", "levels": "levels"}),
               explain=f"偏移 {r['offset_bits']} 位，每页 {r['entries_per_page']} 项，需 {r['levels']} 级。")


def _t_os_inode(rng):
    block = rng.choice([512, 1024, 2048, 4096])
    direct = rng.randint(6, 12)
    single, double, triple = 1, rng.randint(0, 1), rng.randint(0, 1)
    args = {"block_size": block, "addr_bytes": 4, "direct": direct, "single": single,
            "double": double, "triple": triple}
    r = verifiers.get("os.inode_max")(**args)
    return _mk("os.fs.alloc", "calc", 7,
               f"混合索引：块大小 {block} B，地址项 4 B，直接地址 {direct} 个、一次间接 {single} 个、"
               f"二次间接 {double} 个、三次间接 {triple} 个。求最大文件块数与字节数。",
               {"max_blocks": r["max_blocks"], "max_bytes": r["max_bytes"]},
               verify=_v("os.inode_max", args, {"max_blocks": "max_blocks", "max_bytes": "max_bytes"}),
               explain=f"每块可放 {r['addrs_per_block']} 个地址；最大 {r['max_blocks']} 块 = {r['human']}。")


def _t_os_bitmap(rng):
    word = rng.choice([16, 32, 64])
    block = rng.randint(1, 4096)
    args = {"word_bits": word, "block": block, "base": 1}
    r = verifiers.get("os.bitmap")(**args)
    return _mk("os.fs.free", "calc", 5,
               f"位示图字长 {word} 位，行号、列号、盘块号均从 1 开始。第 {block} 号盘块对应的行号与列号是多少？",
               {"row": r["row"], "col": r["col"]},
               verify=_v("os.bitmap", args, {"row": "row", "col": "col"}),
               explain=f"块号-1 = {block - 1}，行 = {block - 1}//{word}+1，列 = {block - 1}%{word}+1。")


def _t_os_locate(rng):
    block, direct = 1024, rng.randint(8, 12)
    k = block // 4
    offset = rng.randint(0, (direct + k + k * k) * block - 1)
    args = {"byte_offset": offset, "block_size": block, "addr_bytes": 4, "direct": direct}
    r = verifiers.get("os.inode_locate")(**args)
    return _mk("os.fs.alloc", "calc", 6,
               f"混合索引：块大小 {block} B，地址项 4 B，直接地址 {direct} 个（其余为一次/二次/三次间接）。"
               f"文件内字节偏移 {offset} 落在哪一级索引？逻辑块号是多少？",
               {"logical_block": r["logical_block"], "level": r["level"]},
               verify=_v("os.inode_locate", args, {"logical_block": "logical_block", "level": "level"}),
               explain=f"逻辑块号 = {offset}//{block} = {r['logical_block']}，落在 {r['level']}。")


# ---- DB（8 类可验算模板 + 双数据集 SQL） ----

def _rand_fds(rng, n_attrs=None):
    n = n_attrs or rng.randint(4, 6)
    attrs = [chr(ord("A") + i) for i in range(n)]
    fds = []
    for _ in range(rng.randint(4, 6)):
        lhs = rng.sample(attrs, rng.randint(1, 2))
        rhs = rng.sample([a for a in attrs if a not in lhs], rng.randint(1, 2))
        fds.append(f"{''.join(sorted(lhs))}->{''.join(sorted(rhs))}")
    return "".join(attrs), "; ".join(dict.fromkeys(fds))


def _t_db_closure(rng):
    R, F = _rand_fds(rng)
    x = "".join(sorted(rng.sample(list(R), rng.randint(1, 2))))
    args = {"attrs": x, "fds": F}
    r = verifiers.get("db.closure")(**args)
    return _mk("db.norm.fd", "calc", 6,
               f"关系模式 R({R})，函数依赖集 F = {{{F}}}。求属性集 {x} 的闭包 {x}+。",
               {"closure": r["closure"]}, verify=_v("db.closure", args, {"closure": "closure"}),
               explain=f"逐步应用依赖：{r['trace']}")


def _t_db_keys(rng):
    R, F = _rand_fds(rng)
    args = {"R": R, "fds": F}
    r = verifiers.get("db.keys")(**args)
    return _mk("db.norm.keys", "calc", 7,
               f"关系模式 R({R})，F = {{{F}}}。求 R 的所有候选码。",
               {"keys": r["keys"]}, verify=_v("db.keys", args, {"keys": "keys"}),
               explain=f"候选码 {r['keys']}，主属性 {r['prime']}。")


def _t_db_cover(rng):
    R, F = _rand_fds(rng)
    args = {"fds": F}
    r = verifiers.get("db.min_cover")(**args)
    return _mk("db.norm.cover", "calc", 7,
               f"求函数依赖集 F = {{{F}}} 的一个最小依赖集。",
               {"cover": r["cover"]}, verify=_v("db.min_cover", args, {}),
               check={"cover": {"fn": "db.check_min_cover", "args": {"fds": F}}},
               explain=f"一个最小依赖集：{r['cover']}（答案不唯一，按等价+三条件判分）。")


def _t_db_nf(rng):
    R, F = _rand_fds(rng)
    args = {"R": R, "fds": F}
    r = verifiers.get("db.normal_form")(**args)
    return _mk("db.norm.nf", "calc", 6,
               f"关系模式 R({R})，F = {{{F}}}。R 最高达到第几范式？",
               {"nf": r["nf"]}, verify=_v("db.normal_form", args, {"nf": "nf"}),
               explain=f"{r['nf']}：{r['reason']}")


def _t_db_decomp(rng):
    R, F = _rand_fds(rng)
    args = {"R": R, "fds": F}
    r = verifiers.get("db.decompose_3nf")(**args)
    return _mk("db.norm.decomp", "calc", 8,
               f"关系模式 R({R})，F = {{{F}}}。给出一个保持函数依赖且无损连接的 3NF 分解。",
               {"schemas": r["schemas"]}, verify=_v("db.decompose_3nf", args, {}),
               check={"schemas": {"fn": "db.check_decomposition", "args": {"R": R, "fds": F, "target": "3NF"}}},
               explain=f"3NF 合成：{r['schemas']}（答案不唯一，按性质判分）。")


def _t_db_lossless(rng):
    R, F = _rand_fds(rng, 4)
    cut = rng.randint(2, 3)
    s1, s2 = R[:cut] + R[-1], R[cut - 1:]
    args = {"R": R, "fds": F, "schemas": [s1, s2]}
    r = verifiers.get("db.lossless")(**args)
    return _mk("db.norm.decomp", "calc", 6,
               f"R({R})，F = {{{F}}}，分解为 ρ = {{{s1}, {s2}}}。该分解是否无损连接？丢失了哪些函数依赖？",
               {"lossless": r["lossless"], "lost_fds": r["lost_fds"]},
               verify=_v("db.lossless", args, {"lossless": "lossless", "lost_fds": "lost_fds"}),
               explain=f"Chase 表法：{'无损' if r['lossless'] else '有损'}；丢失依赖 {r['lost_fds'] or '无'}。")


def _t_db_serial(rng):
    txns = rng.randint(2, 3)
    ops = [f"{op}{t}({x})" for t in range(1, txns + 1) for x in "AB" for op in "rw"]
    rng.shuffle(ops)
    schedule = " ".join(ops)
    args = {"schedule": schedule}
    r = verifiers.get("db.serializable")(**args)
    return _mk("db.cc.serial", "calc", 6,
               f"调度 S = {schedule}。S 是否冲突可串行化？",
               {"serializable": r["serializable"]},
               verify=_v("db.serializable", args, {"serializable": "serializable"}),
               explain=f"前驱图边 {r['edges'] or '无'}；{'无环，可串行化' if r['serializable'] else '有环，不可串行化'}。")


def _t_db_recovery(rng):
    n = rng.randint(3, 4)
    log = [f"<T{t} start>" for t in range(1, n + 1)]
    rng.shuffle(log)
    cp = rng.randint(1, len(log))
    log.insert(cp, "<checkpoint>")
    for t in range(1, n + 1):
        if rng.random() < 0.7:
            log.append(f"<T{t} commit>" if rng.random() < 0.75 else f"<T{t} abort>")
    args = {"log": log}
    r = verifiers.get("db.recovery")(**args)
    return _mk("db.txn.recovery", "calc", 7,
               f"日志如下（最后一条之后发生故障）：{' '.join(log)}。给出 REDO、UNDO 与无需处理的事务列表。",
               {"redo": r["redo"], "undo": r["undo"], "ignore": r["ignore"]},
               verify=_v("db.recovery", args, {"redo": "redo", "undo": "undo", "ignore": "ignore"}),
               explain=f"REDO {r['redo']}，UNDO {r['undo']}，忽略 {r['ignore']}。")


_SQL_DATASETS = ["datasets/school_textbook.sql", "datasets/school_edge.sql"]


def _sql_q(concept, stem, sql):
    r = verifiers.get("db.run_sql")(sql, str(Path(__file__).parent / "packs" / "db" / _SQL_DATASETS[0]))
    explain = f"在教材样例数据集上执行返回 {len(r.get('rows', []))} 行。" if "rows" in r else r.get("error", "")
    return _mk(concept, "sql", 6, stem, {"sql": sql}, datasets=list(_SQL_DATASETS), explain=explain)


def _t_db_sql_single(rng):
    dept = rng.choice(["CS", "MA", "IS"])
    op = rng.choice(["<", ">", "<=", ">="])
    age = rng.randint(17, 22)
    sql = f"SELECT Sname FROM Student WHERE Sdept='{dept}' AND Sage{op}{age}"
    return _sql_q("db.sql.single", f"查询 {dept} 系年龄{op.replace('<', '小于').replace('>', '大于')}{'等于' if '=' in op else ''} {age} 岁的学生姓名。", sql)


def _t_db_sql_group(rng):
    op = rng.choice([">", ">=", "<"])
    g = rng.randint(70, 95)
    sql = f"SELECT Cno, AVG(Grade) AS avg_grade FROM SC GROUP BY Cno HAVING AVG(Grade){op}{g}"
    return _sql_q("db.sql.group", f"查询平均成绩{op.replace('<', '低于').replace('>', '高于')}{'等于' if '=' in op else ''} {g} 分的课程号及其平均成绩。", sql)


def _t_db_sql_join(rng):
    g = rng.randint(75, 95)
    sql = (f"SELECT Sname, Cname, Grade FROM Student JOIN SC ON Student.Sno=SC.Sno "
           f"JOIN Course ON SC.Cno=Course.Cno WHERE Grade>={g}")
    return _sql_q("db.sql.join", f"查询成绩不低于 {g} 分的学生姓名、课程名与成绩。", sql)


def _t_db_sql_nested(rng):
    c = rng.choice(["1", "2", "3", "4", "5"])
    g = rng.randint(70, 95)
    sql = f"SELECT Sname FROM Student WHERE Sno IN (SELECT Sno FROM SC WHERE Cno='{c}' AND Grade>{g})"
    return _sql_q("db.sql.nested", f"查询选修了 {c} 号课程且成绩高于 {g} 分的学生姓名。", sql)


# ---- CN（5 类可验算模板） ----

def _t_cn_subnet(rng):
    base = rng.choice([f"10.{rng.randint(0, 255)}.0.0/16", f"192.168.{rng.randint(0, 255)}.0/24",
                       f"172.{rng.randint(16, 31)}.0.0/16"])
    n = rng.choice([2, 3, 4, 5, 8])
    args = {"cidr": base, "subnets": n}
    r = verifiers.get("cn.subnet")(**args)
    answer = {f"network_{i + 1}": r["subnets"][i]["network"] for i in range(n)}
    answer["prefix"] = r["subnets"][0]["prefix"]
    answer["usable_hosts"] = r["subnets"][0]["usable_hosts"]
    pick = {f"network_{i + 1}": f"subnets.{i}.network" for i in range(n)}
    pick.update({"prefix": "subnets.0.prefix", "usable_hosts": "subnets.0.usable_hosts"})
    return _mk("cn.net.subnet", "calc", 8,
               f"把地址块 {base} 等长划分为 {n} 个子网，给出各子网的网络地址、子网前缀与每子网可用主机数。",
               answer, verify=_v("cn.subnet", args, pick),
               explain=f"借 {r['borrowed_bits']} 位，前缀 /{r['subnets'][0]['prefix']}。")


def _t_cn_vlsm(rng):
    base = f"192.168.{rng.randint(0, 255)}.0/24"
    needs = sorted([rng.randint(50, 120), rng.randint(20, 40), rng.randint(5, 15)], reverse=True)
    args = {"cidr": base, "subnets": needs}
    r = verifiers.get("cn.subnet")(**args)
    answer = {f"network_{i + 1}": r["subnets"][i]["network"] for i in range(len(needs))}
    answer.update({f"prefix_{i + 1}": r["subnets"][i]["prefix"] for i in range(len(needs))})
    pick = {f"network_{i + 1}": f"subnets.{i}.network" for i in range(len(needs))}
    pick.update({f"prefix_{i + 1}": f"subnets.{i}.prefix" for i in range(len(needs))})
    return _mk("cn.net.subnet", "calc", 8,
               f"地址块 {base} 用 VLSM 分配给 3 个部门，主机需求分别为 {needs[0]}、{needs[1]}、{needs[2]} 台。"
               f"按需求从大到小给出各子网的网络地址与前缀。",
               answer, verify=_v("cn.subnet", args, pick),
               explain="VLSM 先满足大需求，依次从块首顺序分配。")


def _t_cn_crc(rng):
    data = "".join(rng.choice("01") for _ in range(rng.randint(8, 14)))
    gen = rng.choice(["1101", "10011", "1011", "11001", "100001"])
    r = verifiers.get("cn.crc")(data, gen)
    if rng.random() < 0.5:
        return _mk("cn.dl.crc", "calc", 6,
                   f"数据比特串 {data}，CRC 生成多项式比特串 {gen}。求 FCS 与发送码字。",
                   {"fcs": r["fcs"], "codeword": r["codeword"]},
                   verify=_v("cn.crc", {"data_bits": data, "generator": gen},
                             {"fcs": "fcs", "codeword": "codeword"}),
                   explain=f"补 {len(gen) - 1} 个 0 做模 2 除法，余数即 FCS。")
    cw = r["codeword"]
    pos = rng.randrange(len(cw))
    bad = cw[:pos] + ("0" if cw[pos] == "1" else "1") + cw[pos + 1:]
    r2 = verifiers.get("cn.crc")(data, gen, bad)
    return _mk("cn.dl.crc", "calc", 7,
               f"数据 {data}、生成多项式 {gen} 的 CRC 码字在传输中第 {pos + 1} 位出错，接收端收到 {bad}。"
               f"能否检出错误？接收余数是多少？",
               {"error_detected": r2["error_detected"], "received_remainder": r2["received_remainder"]},
               verify=_v("cn.crc", {"data_bits": data, "generator": gen, "received_bits": bad},
                         {"error_detected": "error_detected", "received_remainder": "received_remainder"}),
               explain="接收端对收到的整个比特串做模 2 除法，余数非零即检出错误。")


def _t_cn_window(rng):
    frame = rng.choice([1000, 2000, 4000, 8000])
    bw = rng.choice([1e6, 2e6, 10e6])
    rtt = rng.choice([0.01, 0.02, 0.03, 0.04])
    proto = rng.choice(["SW", "GBN", "SR"])
    seq = rng.randint(3, 5)
    window = 1 if proto == "SW" else rng.randint(1, 2 ** seq)
    args = {"frame_bits": frame, "bandwidth_bps": bw, "rtt_s": rtt, "window_size": window,
            "protocol": proto, "seq_bits": seq}
    r = verifiers.get("cn.sliding_window")(**args)
    answer = {"t_trans": r["t_trans"], "utilization": r["utilization"]}
    pick = {"t_trans": "t_trans", "utilization": "utilization"}
    answer["max_window"] = r["max_window"]
    pick["max_window"] = "max_window"
    return _mk("cn.dl.window", "calc", 6,
               f"帧长 {frame} bit，带宽 {bw / 1e6:g} Mb/s，RTT = {rtt * 1000:g} ms，确认帧发送时延忽略。"
               f"用 {proto}、序号 {seq} bit，发送窗口取 {window}。求发送时延、最大合法窗口与实际信道利用率。",
               answer, verify=_v("cn.sliding_window", args, pick),
               explain=r["formula"] + (f"；{r['note']}" if r.get("note") else ""))


def _t_cn_routing(rng):
    n = rng.randint(4, 5)
    nodes = [f"N{i + 1}" for i in range(n)]
    edges = []
    for i in range(n):
        for j in range(i + 1, n):
            if rng.random() < 0.55 or j == i + 1:  # 链式保底，减少全孤立
                w = rng.randint(1, 9)
                edges += [[nodes[i], nodes[j], w], [nodes[j], nodes[i], w]]
    source = rng.choice(nodes)
    algo = rng.choice(["dijkstra", "dv"])
    args = {"nodes": nodes, "edges": edges, "source": source, "algo": algo}
    r = verifiers.get("cn.routing")(**args)
    others = [x for x in nodes if x != source]
    answer = {f"dist_{x}": r["dist"][x] for x in others}
    pick = {f"dist_{x}": f"dist.{x}" for x in others}
    desc = "，".join(f"{u}-{v} 费用 {w}" for u, v, w in edges[::2])
    return _mk("cn.net.route", "calc", 8,
               f"网络链路（双向费用相同）：{desc}。用{'链路状态 Dijkstra' if algo == 'dijkstra' else '距离向量'}算法"
               f"求 {source} 到其余各节点的最短路径费用（不可达记为 null）。",
               answer, verify=_v("cn.routing", args, pick),
               explain=f"{algo} 计算结果：{r['dist']}。")


def _t_cn_tcp(rng):
    ssthresh = rng.choice([8, 12, 16, 24])
    algo = rng.choice(["reno", "tahoe"])
    k, j = rng.randint(4, 8), rng.randint(1, 4)
    ev = rng.choice(["3dup", "timeout"])
    events = ["ack"] * k + [ev] + ["ack"] * j
    args = {"init_ssthresh": ssthresh, "events": events, "algo": algo}
    r = verifiers.get("cn.tcp_congestion")(**args)
    return _mk("cn.tp.congestion", "calc", 8,
               f"TCP {algo} 连接初始 ssthresh = {ssthresh} MSS、cwnd = 1 MSS。前 {k} 轮全部正常确认，"
               f"第 {k + 1} 轮发生{'3 个重复确认' if ev == '3dup' else '超时'}，之后 {j} 轮又全部正常确认。"
               f"求最终的 cwnd 与 ssthresh。",
               {"cwnd": r["cwnd"], "ssthresh": r["ssthresh"]},
               verify=_v("cn.tcp_congestion", args, {"cwnd": "cwnd", "ssthresh": "ssthresh"}),
               explain=f"逐轮：{[(t['event'], t['cwnd'], t['ssthresh']) for t in r['trace']]}")


# ---- 非计算参数化变体 ----

def _t_os_sem_fill(rng):
    a = rng.randint(1, 5)
    b = -rng.randint(1, 4)
    return _mk("os.sync.semaphore", "fill", 4,
               f"资源信号量 S 初值为 {a}，当前值为 {b}。此时可用资源数为____个，等待该资源的阻塞进程数为____个。",
               [["0"], [str(-b)]],
               explain="S < 0 时可用资源为 0，|S| 为阻塞进程数。")


def _t_os_belady_judge(rng):
    a = rng.randint(2, 4)
    return _mk("os.vm.replace", "judge", 2,
               f"判断：FIFO 页面置换算法中，物理块数从 {a} 增加到 {a + 1} 时，缺页次数一定不会增加。",
               False, explain="FIFO 存在 Belady 异常：块数增多缺页反而可能增多。")


def _t_db_closure_fill(rng):
    R, F = _rand_fds(rng, 4)
    x = rng.choice(list(R))
    r = verifiers.get("db.closure")(x, F)
    return _mk("db.norm.fd", "fill", 4,
               f"R({R})，F = {{{F}}}，属性集 {x} 的闭包 {x}+ = ____。",
               r["closure"], explain=f"闭包为 {r['closure']}。")


def _t_db_bcnf_judge(rng):
    return _mk("db.norm.nf", "judge", 2,
               "判断：达到 BCNF 的关系模式一定也达到 3NF。", True,
               explain="BCNF 比 3NF 更严格：每个非平凡依赖的决定因素都含码。")


def _t_cn_mask_fill(rng):
    p = rng.randint(17, 30)
    mask = verifiers.get("cn.subnet")(f"10.0.0.0/{p}", 1)["subnets"][0]["mask"]
    return _mk("cn.net.ip", "fill", 4,
               f"CIDR 前缀 /{p} 对应的子网掩码是____，该前缀下主机位有____位。",
               [[mask], [str(32 - p)]], explain=f"/{p} 即前 {p} 位为 1。")


def _t_cn_tahoe_judge(rng):
    s = rng.choice([8, 16, 24])
    return _mk("cn.tp.congestion", "judge", 2,
               f"判断：TCP Tahoe 在 ssthresh = {s} MSS 时发生超时，会把 cwnd 置为 1 MSS 并重新慢开始。",
               True, explain="Tahoe 对超时与 3 个重复确认都回到慢开始。")


def _t_cn_gbn_choice(rng):
    n = rng.randint(2, 5)
    correct = 2 ** n - 1
    opts = [correct, 2 ** n, 2 ** (n - 1), correct + 2]
    rng.shuffle(opts)
    letters = "ABCD"
    answer = letters[opts.index(correct)]
    return _mk("cn.dl.window", "choice", 2,
               f"Go-Back-N 协议用 {n} bit 给帧编号，发送窗口的最大值为（ ）。",
               answer, options={letters[i]: str(opts[i]) for i in range(4)},
               explain=f"GBN 窗口上限 2^{n}-1 = {correct}。")


def _template(concept, type_, fn):
    return {"concept": concept, "type": type_, "fn": fn}


TEMPLATES: dict = {
    "os": [_template("os.sched.algos", "calc", _t_os_sched),
           _template("os.vm.replace", "calc", _t_os_replace),
           _template("os.deadlock.banker", "calc", _t_os_banker),
           _template("os.io.disk", "calc", _t_os_disk),
           _template("os.mem.paging", "calc", _t_os_addr),
           _template("os.mem.paging", "calc", _t_os_eat),
           _template("os.mem.multilevel", "calc", _t_os_ptl),
           _template("os.fs.alloc", "calc", _t_os_inode),
           _template("os.fs.alloc", "calc", _t_os_locate),
           _template("os.fs.free", "calc", _t_os_bitmap),
           _template("os.sync.semaphore", "fill", _t_os_sem_fill),
           _template("os.vm.replace", "judge", _t_os_belady_judge)],
    "db": [_template("db.norm.fd", "calc", _t_db_closure),
           _template("db.norm.keys", "calc", _t_db_keys),
           _template("db.norm.cover", "calc", _t_db_cover),
           _template("db.norm.nf", "calc", _t_db_nf),
           _template("db.norm.decomp", "calc", _t_db_decomp),
           _template("db.norm.decomp", "calc", _t_db_lossless),
           _template("db.cc.serial", "calc", _t_db_serial),
           _template("db.txn.recovery", "calc", _t_db_recovery),
           _template("db.sql.single", "sql", _t_db_sql_single),
           _template("db.sql.group", "sql", _t_db_sql_group),
           _template("db.sql.join", "sql", _t_db_sql_join),
           _template("db.sql.nested", "sql", _t_db_sql_nested),
           _template("db.norm.fd", "fill", _t_db_closure_fill),
           _template("db.norm.nf", "judge", _t_db_bcnf_judge)],
    "cn": [_template("cn.net.subnet", "calc", _t_cn_subnet),
           _template("cn.net.subnet", "calc", _t_cn_vlsm),
           _template("cn.dl.crc", "calc", _t_cn_crc),
           _template("cn.dl.window", "calc", _t_cn_window),
           _template("cn.net.route", "calc", _t_cn_routing),
           _template("cn.tp.congestion", "calc", _t_cn_tcp),
           _template("cn.net.ip", "fill", _t_cn_mask_fill),
           _template("cn.tp.congestion", "judge", _t_cn_tahoe_judge),
           _template("cn.dl.window", "choice", _t_cn_gbn_choice)],
}


# ---------------------------------------------------------------- 约束满足生成

_MAX_TRIES = 60          # 每个槽位的候选尝试上限
_SATURATION = 45         # 连续撞重达到该次数即判参数空间近饱和


def generate_questions(data: Data, pack: str, *, count: int = 10, concepts: list | None = None,
                       types: list | None = None, seed: int | None = None, save: bool = False,
                       paper: str | None = None) -> dict:
    """按蓝图槽位做约束满足参数化出题。

    分值权重投影到筛选子集并重新归一化（全 0 则均匀），最大余数法取整（平局按 ID 字典序）；
    槽位不足时按可行槽位加权再分配，仍不足则如实少出并计入 skipped，绝不凑数。
    同 seed 严格可复现；计算/SQL 候选实时调求解器并通过 grading.verify，失败即丢弃。
    save=True 且盲测索引未就绪时 fail-closed 拒绝落盘。
    """
    if pack not in data.packs():
        raise LFError(f"没有学科包 {pack}")
    if not isinstance(count, int) or count < 0:
        raise LFError("count 必须是非负整数")
    rng = random.Random(seed)
    cmap = {c["id"]: c for c in data.concept_map(pack)}
    if concepts:
        unknown = [c for c in concepts if c not in cmap]
        if unknown:
            raise LFError(f"知识点不在能力地图里：{unknown}")
    if types:
        bad = [t for t in types if t not in KNOWN_TYPES]
        if bad:
            raise LFError(f"题型非法：{bad}")
    from . import templates as _tpls
    pack_tpls = list(TEMPLATES.get(pack, [])) + _tpls.load_pack_templates(data, pack)
    tpls = [t for t in pack_tpls
            if (not concepts or t["concept"] in concepts)
            and (not types or t["type"] in types)
            and (concepts or cmap.get(t["concept"], {}).get("tier", "core") != "lookup")]
    by_concept: dict = {}
    for t in tpls:
        by_concept.setdefault(t["concept"], []).append(t)
    subset = sorted(set(concepts)) if concepts else sorted(by_concept)
    if not subset:
        status, verified, _ = holdout_status(data, pack)
        return {"pack": pack, "seed": seed, "holdout_verified": verified, "holdout_index_status": status,
                "generated": [], "skipped": count, "saved_ids": [],
                "stats": {"target_distribution": {}, "target_slots": {}, "actual_distribution": {},
                          "allocation_deviation": {"l1_distance": 0.0, "max_abs_deviation": 0.0},
                          "shortfall_reasons": {pack: {"reason": "no_template", "requested": count, "filled": 0}}}}
    weights = {c: cmap[c]["weight"] for c in subset}
    if sum(weights.values()) <= 0:
        weights = {c: 1.0 for c in subset}
    total = sum(weights.values())
    weights = {c: w / total for c, w in weights.items()}
    target_slots = _largest_remainder(weights, count)

    bank = data.bank()
    bank_fps = [(qid, fingerprint_question(q)) for qid, q in sorted(bank.items())]
    status, verified, idx = holdout_status(data, pack)
    prefix = f"{pack}-gen-"
    nums = [int(i[len(prefix):]) for i in bank if i.startswith(prefix) and i[len(prefix):].isdigit()]
    next_num = max(nums, default=0) + 1

    generated: list = []
    batch_fps: list = []
    fail_reasons: dict = {}
    filled: dict = {c: 0 for c in subset}

    def dup_hit(fp: dict, q: dict) -> bool:
        if idx and (fp["exact_hash"] in idx["exact"] or fp["param_hash"] in idx["param"]):
            return True
        is_calc = bool(q.get("verify")) or q.get("type") == "sql"
        for _, bfp in bank_fps + batch_fps:
            if bfp["exact_hash"] == fp["exact_hash"] or bfp["param_hash"] == fp["param_hash"]:
                return True
        if not is_calc:
            for _, bfp in bank_fps + batch_fps:
                if _jaccard(fp["tokens"], bfp["tokens"]) >= 0.82:
                    return True
        return False

    def try_slot(c: str):
        nonlocal next_num
        tlist = by_concept.get(c)
        if not tlist:
            return "no_template"
        dups = verify_fails = 0
        for _ in range(_MAX_TRIES):
            t = rng.choice(tlist)
            try:
                q = t["fn"](rng)
            except Exception:
                verify_fails += 1
                continue
            q.update({"pack": pack, "source": "gen", "id": f"{prefix}{next_num:04d}"})
            if paper:
                q["papers"] = [paper]
            fp = fingerprint_question(q)
            if dup_hit(fp, q):
                dups += 1
                if dups >= _SATURATION:
                    return "space_exhausted"
                continue
            if q.get("verify") or q["type"] == "sql":
                v = grading.verify(data, q)
                if v["ok"] is not True:
                    verify_fails += 1
                    continue
            q["fingerprint"] = {k: v for k, v in fp.items() if k != "tokens"}
            generated.append(q)
            batch_fps.append((q["id"], fp))
            filled[c] = filled.get(c, 0) + 1
            next_num += 1
            return None
        return "verify_failed" if verify_fails > dups else "dedup_filtered"

    for c in subset:
        for _ in range(target_slots.get(c, 0)):
            why = try_slot(c)
            if why:
                fail_reasons[c] = why
    # 不足槽位按可行槽位加权再分配（排除 no_template / space_exhausted）
    rounds = 0
    while len(generated) < count and rounds < 3:
        feasible = [c for c in subset if by_concept.get(c)
                    and fail_reasons.get(c) not in ("no_template", "space_exhausted")]
        if not feasible:
            break
        extra = _largest_remainder({c: weights[c] for c in feasible}, count - len(generated))
        before = len(generated)
        for c in feasible:
            for _ in range(extra.get(c, 0)):
                why = try_slot(c)
                if why:
                    fail_reasons[c] = why
        rounds += 1
        if len(generated) == before:
            break
    skipped = count - len(generated)

    actual: dict = {}
    for q in generated:
        cs = q.get("concept", [])
        for c in cs:
            actual[c] = actual.get(c, 0.0) + 1 / len(cs)
    n_gen = len(generated)
    actual = {c: round(v / n_gen, 6) for c, v in sorted(actual.items())} if n_gen else {}
    keys = sorted(set(weights) | set(actual))
    devs = [abs(weights.get(k, 0.0) - actual.get(k, 0.0)) for k in keys]
    shortfall = {c: {"reason": fail_reasons[c], "requested": target_slots.get(c, 0), "filled": filled.get(c, 0)}
                 for c in sorted(fail_reasons) if filled.get(c, 0) < target_slots.get(c, 0)}
    stats = {"target_distribution": {c: round(w, 6) for c, w in weights.items()},
             "target_slots": target_slots,
             "actual_distribution": actual,
             "allocation_deviation": {"l1_distance": round(sum(devs), 6),
                                      "max_abs_deviation": round(max(devs), 6) if devs else 0.0},
             "shortfall_reasons": shortfall,
             "skeleton_diversity": len({q["fingerprint"]["skeleton_hash"] for q in generated})}
    saved_ids: list = []
    out = {"pack": pack, "seed": seed, "holdout_verified": verified, "holdout_index_status": status,
           "generated": generated, "skipped": skipped, "saved_ids": saved_ids, "stats": stats}
    if save:
        if not verified:
            out["warning"] = f"盲测索引未就绪（{status}），fail-closed 拒绝落盘：请先运行 lf holdout reindex"
        else:
            for q in generated:
                saved = data.add_question(dict(q))
                saved_ids.append(saved["id"])
    return out


# ---- CO（6 类可验算模板 + 非计算变体） ----

def _t_co_ieee_enc(rng):
    val = rng.randint(-2000, 2000) / (2 ** rng.randint(0, 10))
    args = {"value": val, "precision": "single"}
    r = verifiers.get("co.ieee754")(**args)
    return _mk("co.data.float", "calc", 7,
               f"将十进制数 {val} 编码为 IEEE 754 单精度浮点数，给出符号位、阶码（移码）、类别与位串。",
               {"sign": r["sign"], "exponent_field": r["exponent_field"], "class": r["class"], "bits": r["bits"]},
               verify=_v("co.ieee754", args, {"sign": "sign", "exponent_field": "exponent_field",
                                              "class": "class", "bits": "bits"}),
               explain=f"规格化后阶码加偏置 127，类别 {r['class']}。")


def _t_co_ieee_add(rng):
    a = rng.randint(-500, 500) / (2 ** rng.randint(0, 6))
    b = rng.randint(-500, 500) / (2 ** rng.randint(0, 6))
    op = rng.choice(["add", "sub"])
    args = {"value": a, "other": b, "op": op, "precision": "single"}
    r = verifiers.get("co.ieee754")(**args)
    sym = "+" if op == "add" else "−"
    return _mk("co.data.float", "calc", 8,
               f"用 IEEE 754 单精度浮点运算计算 {a} {sym} {b}，给出结果值与位串。",
               {"value": r["value"], "bits": r["bits"]},
               verify=_v("co.ieee754", args, {"value": "value", "bits": "bits"}),
               explain="对阶 → 尾数加减 → 规格化 → 向偶数舍入。")


def _t_co_booth(rng):
    n = rng.randint(4, 8)
    algo = rng.choice(["booth", "original", "restore"])
    if algo == "booth":
        lo, hi = -(1 << (n - 1)), (1 << (n - 1)) - 1
        m, q = rng.randint(lo, hi), rng.randint(lo, hi)
    else:
        lim = (1 << (n - 1)) - 1
        m, q = rng.randint(-lim, lim), rng.randint(-lim, lim)
        if algo == "restore":
            while q == 0 or abs(m) > lim * abs(q):
                q = rng.randint(-lim, lim)
                m = rng.randint(-lim * abs(q) if q else -lim, lim * abs(q) if q else lim)
    args = {"multiplicand": m, "multiplier": q, "bits": n, "algo": algo}
    r = verifiers.get("co.booth")(**args)
    if algo == "restore":
        answer = {"quotient": r["quotient"], "remainder": r["remainder"]}
        pick = {"quotient": "quotient", "remainder": "remainder"}
        stem = f"用原码恢复余数除法计算 {m} ÷ {q}（{n} 位原码），求商与余数。"
    else:
        answer = {"product": r["product"]}
        pick = {"product": "product"}
        name = "Booth 补码一位乘" if algo == "booth" else "原码一位乘"
        stem = f"用{name}计算 {m} × {q}（{n} 位），求乘积。"
    return _mk("co.alu.booth", "calc", 7, stem, answer,
               verify=_v("co.booth", args, pick), explain=f"{algo} 逐位迭代得结果。")


def _t_co_hamming(rng):
    k = rng.randint(4, 8)
    data = "".join(rng.choice("01") for _ in range(k))
    parity = rng.choice(["even", "odd"])
    sec = rng.random() < 0.5
    if rng.random() < 0.5:
        args = {"data_bits": data, "parity": parity, "sec_ded": sec}
        r = verifiers.get("co.hamming")(**args)
        return _mk("co.data.check", "calc", 7,
                   f"对数据 {data} 编{'偶' if parity == 'even' else '奇'}校验海明码"
                   f"{'（含 SEC-DED 总体校验位）' if sec else ''}，求校验位数与码字。",
                   {"redundant_bits": r["redundant_bits"], "codeword": r["codeword"]},
                   verify=_v("co.hamming", args, {"redundant_bits": "redundant_bits", "codeword": "codeword"}),
                   explain="校验位在 1,2,4,… 号位，按覆盖组求校验。")
    enc = verifiers.get("co.hamming")(data, parity=parity, sec_ded=sec)
    cw = enc["codeword"]
    pos = rng.randrange(len(cw))
    bad = cw[:pos] + ("0" if cw[pos] == "1" else "1") + cw[pos + 1:]
    args = {"data_bits": data, "parity": parity, "sec_ded": sec, "received_bits": bad}
    r = verifiers.get("co.hamming")(**args)
    return _mk("co.data.check", "calc", 7,
               f"{'偶' if parity == 'even' else '奇'}校验海明码{'（SEC-DED）' if sec else ''}发送 {data}，"
               f"接收端收到 {bad}。求 syndrome、错位位置与纠错后数据。",
               {"syndrome": r["syndrome"], "error_position": r["error_position"], "decoded_data": r["decoded_data"]},
               verify=_v("co.hamming", args, {"syndrome": "syndrome", "error_position": "error_position",
                                              "decoded_data": "decoded_data"}),
               explain="syndrome 指示出错位号，翻转即纠正。")


def _t_co_cache(rng):
    ab = rng.randint(8, 12)
    bs = rng.choice([4, 8, 16])
    cs = bs * rng.choice([2, 4, 8])
    mapping = rng.choice(["direct", "full", "set"])
    ways = 1 if mapping == "direct" else (cs // bs if mapping == "full" else rng.choice([2, 4]))
    if mapping == "set" and (cs // bs) % ways:
        ways = 2
    addrs = [rng.randrange(1 << ab) for _ in range(rng.randint(8, 16))]
    pol = rng.choice(["LRU", "FIFO"])
    args = {"address_bits": ab, "cache_size": cs, "block_size": bs, "mapping": mapping,
            "ways": ways, "addresses": addrs, "policy": pol, "hit_time_ns": 1, "miss_penalty_ns": 100}
    r = verifiers.get("co.cache")(**args)
    return _mk("co.mem.cache", "calc", 7,
               f"{mapping} 映射 Cache 容量 {cs} B、块 {bs} B"
               f"{f'、{ways} 路组相联' if mapping == 'set' else ''}，{pol} 替换，"
               f"访存序列 {addrs}（{ab} 位字节地址）。求命中数、缺失数与 AMAT（命中 1 ns、缺失开销 100 ns）。",
               {"hits": r["hits"], "misses": r["misses"], "amat_ns": r["amat_ns"]},
               verify=_v("co.cache", args, {"hits": "hits", "misses": "misses", "amat_ns": "amat_ns"}),
               explain=f"Tag/Index/Offset = {r['tag_bits']}/{r['index_bits']}/{r['offset_bits']} 位。")


def _t_co_pipeline(rng):
    n = rng.randint(3, 6)
    regs = [f"R{i}" for i in range(1, 7)]
    ins = []
    for _ in range(n):
        dst = rng.choice(regs)
        src = rng.sample(regs, rng.randint(1, 2))
        op = "load" if rng.random() < 0.25 else "add"
        ins.append({"dst": dst, "src": src, "op": op})
    fwd = rng.random() < 0.5
    args = {"instructions": ins, "forwarding": fwd}
    r = verifiers.get("co.pipeline")(**args)
    desc = "；".join(f"{p['dst']}←{'load' if p['op'] == 'load' else '+'.join(p['src'])}" for p in ins)
    return _mk("co.cpu.pipeline", "calc", 7,
               f"指令序列：{desc}。5 级流水线{'开启' if fwd else '关闭'}转发，求总周期数与停顿周期数。",
               {"total_cycles": r["total_cycles"], "stalls": r["stalls"]},
               verify=_v("co.pipeline", args, {"total_cycles": "total_cycles", "stalls": "stalls"}),
               explain=f"CPI={r['cpi']}，加速比={r['speedup']}。")


def _t_co_storage(rng):
    if rng.random() < 0.5:
        cw = rng.choice([256, 512, 1024, 2048])
        cb = rng.choice([1, 4, 8])
        tw = cw * rng.choice([2, 4, 8])
        tb = cb * rng.choice([1, 2, 4])
        args = {"mode": "expand", "chip_words": cw, "chip_bits": cb, "target_words": tw, "target_bits": tb}
        r = verifiers.get("co.storage")(**args)
        return _mk("co.mem.main", "calc", 7,
                   f"用 {cw}×{cb} 位芯片组成 {tw}×{tb} 位主存，求芯片总数、字扩展组数、位扩展组数。",
                   {"chips_total": r["chips_total"], "word_groups": r["word_groups"], "bit_groups": r["bit_groups"]},
                   verify=_v("co.storage", args, {"chips_total": "chips_total", "word_groups": "word_groups",
                                                  "bit_groups": "bit_groups"}),
                   explain=f"译码器：{r['decoder']}。")
    banks = rng.choice([2, 4, 8])
    cycle = rng.choice([100, 200, 400])
    bus = rng.choice([25, 50, 100])
    words = rng.randint(2, 8)
    wb = rng.choice([16, 32, 64])
    scheme = rng.choice(["low", "high"])
    args = {"mode": "interleave", "banks": banks, "cycle_ns": cycle, "bus_ns": bus,
            "scheme": scheme, "words": words, "word_bits": wb}
    r = verifiers.get("co.storage")(**args)
    return _mk("co.mem.main", "calc", 7,
               f"{banks} 体{'低' if scheme == 'low' else '高'}位交叉存储，周期 {cycle} ns、总线传送 {bus} ns，"
               f"连续读 {words} 个 {wb} 位的字。求总时间与带宽（Mb/s）。",
               {"time_ns": r["time_ns"], "bandwidth_Mbps": r["bandwidth_Mbps"]},
               verify=_v("co.storage", args, {"time_ns": "time_ns", "bandwidth_Mbps": "bandwidth_Mbps"}),
               explain=f"{'流水' if r['pipelined'] else '顺序'}访问。")


def _t_co_repr_fill(rng):
    v = rng.randint(1, 255)
    return _mk("co.data.repr", "fill", 4,
               f"十进制 {v} 的 8 位二进制是____，十六进制是____。",
               [[f"{v:08b}"], [f"0x{v:02X}"]], explain=f"{v} = {v:08b}B = 0x{v:02X}。")


def _t_co_cache_judge(rng):
    ways = rng.choice([2, 4, 8])
    return _mk("co.mem.cache", "judge", 2,
               f"判断：{ways} 路组相联映射中，每个主存块只能装入其对应组内的 {ways} 行之一。",
               True, explain="组相联：组间直接映射、组内全相联。")


# ---- COMPILER（5 类可验算模板 + 非计算变体） ----

def _rand_regex(rng):
    alpha = rng.sample(["a", "b", "c", "d"], rng.randint(2, 3))

    def atom():
        return rng.choice(alpha)

    def factor(depth):
        a = atom() if depth <= 0 or rng.random() < 0.6 else "(" + expr(depth - 1) + ")"
        if rng.random() < 0.4:
            a += rng.choice(["*", "+", "?"])
        return a

    def term(depth):
        return "".join(factor(depth) for _ in range(rng.randint(1, 3)))

    def expr(depth):
        t = term(depth)
        if rng.random() < 0.4:
            t += "|" + term(depth)
        return t
    return expr(2), alpha


def _t_cp_regex(rng):
    rex, alpha = _rand_regex(rng)
    s = "".join(rng.choice(alpha) for _ in range(rng.randint(0, 6)))
    args = {"regex": rex, "input": s}
    r = verifiers.get("compiler.regex_dfa")(**args)
    return _mk("compiler.lex.dfa", "calc", 7,
               f"把正则表达式 {rex} 经 NFA→DFA→最小化，求最小 DFA 状态数，并判定串 {s!r} 是否被接受。",
               {"min_dfa_states": r["min_dfa_states"], "matches": r["matches"]},
               verify=_v("compiler.regex_dfa", args, {"min_dfa_states": "min_dfa_states", "matches": "matches"}),
               explain=f"字母表 {r['alphabet']}，子集构造 {r['dfa_states']} 态，最小化 {r['min_dfa_states']} 态。")


def _rand_grammar(rng):
    nts = ["S", "A", "B"][:rng.randint(2, 3)]
    terms = rng.sample(["a", "b", "c", "d"], rng.randint(2, 3))
    g = {}
    for i, nt in enumerate(nts):
        prods = []
        for _ in range(rng.randint(1, 3)):
            k = rng.random()
            if k < 0.3:
                prods.append(rng.choice(terms))
            elif k < 0.45:
                prods.append("ε")
            elif k < 0.75:
                prods.append(rng.choice(terms) + " " + rng.choice(nts))
            else:
                prods.append(rng.choice(terms) + " " + rng.choice(terms))
        g[nt] = prods
    return g, "S", terms


def _t_cp_first(rng):
    g, start, terms = _rand_grammar(rng)
    args = {"grammar": g, "start": start}
    r = verifiers.get("compiler.first_follow")(**args)
    desc = "；".join(f"{A}→{'|'.join(' '.join(p) or 'ε' for p in prods)}" for A, prods in g.items())
    return _mk("compiler.parse.first", "calc", 7,
               f"文法 {desc}。消除左递归后求 FIRST(S) 与 FOLLOW(S)。",
               {"FIRST_S": r["first"]["S"], "FOLLOW_S": r["follow"]["S"]},
               verify=_v("compiler.first_follow", args, {"FIRST_S": "first.S", "FOLLOW_S": "follow.S"}),
               explain="不动点迭代求 FIRST/FOLLOW。")


def _t_cp_ll1(rng):
    g, start, terms = _rand_grammar(rng)
    s = "".join(rng.choice(terms) for _ in range(rng.randint(0, 5)))
    inp = " ".join(s)
    args = {"grammar": g, "start": start, "input": inp}
    r = verifiers.get("compiler.ll1")(**args)
    desc = "；".join(f"{A}→{'|'.join(' '.join(p) or 'ε' for p in prods)}" for A, prods in g.items())
    return _mk("compiler.parse.ll1", "calc", 7,
               f"文法 {desc}。判断是否 LL(1)，并判定串 {inp!r} 是否被预测分析接受。",
               {"is_ll1": r["is_ll1"], "accepted": r["parse"]["accepted"]},
               verify=_v("compiler.ll1", args, {"is_ll1": "is_ll1", "accepted": "parse.accepted"}),
               explain=f"冲突数 {len(r['conflicts'])}。")


def _t_cp_lr(rng):
    g, start, terms = _rand_grammar(rng)
    args = {"grammar": g, "start": start}
    r = verifiers.get("compiler.lr_slr")(**args)
    desc = "；".join(f"{A}→{'|'.join(' '.join(p) or 'ε' for p in prods)}" for A, prods in g.items())
    return _mk("compiler.parse.lr", "calc", 8,
               f"文法 {desc}。构造 LR(0) 规范项目集族，求状态数与是否 SLR(1)。",
               {"states": r["states"], "is_slr1": r["is_slr1"]},
               verify=_v("compiler.lr_slr", args, {"states": "states", "is_slr1": "is_slr1"}),
               explain=f"SLR 冲突数 {len(r['slr_conflicts'])}。")


def _t_cp_dag(rng):
    vars_ = ["a", "b", "c", "d"]
    ops = ["+", "-", "*"]
    tac = []
    subs = []
    for i in range(rng.randint(4, 7)):
        if subs and rng.random() < 0.4:
            a, b, op = rng.choice(subs)
        else:
            a, b = rng.sample(vars_, 2)
            op = rng.choice(ops)
            subs.append((a, b, op))
        tac.append(f"t{i + 1} = {a} {op} {b}")
    args = {"tac": tac}
    r = verifiers.get("compiler.dataflow_dag")(**args)
    return _mk("compiler.opt.local", "calc", 7,
               f"基本块三地址码：{'；'.join(tac)}。构造 DAG 做公共子表达式消除，求消除个数与 DAG 节点数。",
               {"eliminated": r["eliminated"], "dag_nodes": r["dag_nodes"]},
               verify=_v("compiler.dataflow_dag", args, {"eliminated": "eliminated", "dag_nodes": "dag_nodes"}),
               explain=f"优化后：{r['optimized_tac']}")


def _t_cp_liveness(rng):
    nblocks = rng.randint(2, 3)
    pool = ["a", "b", "c", "d", "e", "f"]
    blocks = {}
    defined = []
    for i in range(nblocks):
        lines = []
        for _ in range(rng.randint(2, 3)):
            dst = rng.choice(pool)
            if defined and rng.random() < 0.7:
                a, b = rng.choice(defined), rng.choice(pool)
                lines.append(f"{dst} = {a} {rng.choice(['+', '-', '*'])} {b}")
            else:
                lines.append(f"{dst} = {rng.randint(1, 9)}")
            defined.append(dst)
        blocks[f"B{i + 1}"] = lines
    edges = [[f"B{i + 1}", f"B{i + 2}"] for i in range(nblocks - 1)]
    k = rng.randint(2, 4)
    args = {"blocks": blocks, "edges": edges, "registers": k}
    r = verifiers.get("compiler.dataflow_dag")(**args)
    desc = "；".join(f"{b} {'；'.join(lines)}" for b, lines in blocks.items())
    chain = "→".join(blocks)
    return _mk("compiler.opt.dataflow", "calc", 7,
               f"CFG {chain}，各块三地址码：{desc}。求 OUT(B1) 与 {k} 个寄存器是否够图着色分配。",
               {"OUT_B1": r["liveness"]["OUT"]["B1"], "colorable": r["colorable"]},
               verify=_v("compiler.dataflow_dag", args, {"OUT_B1": "liveness.OUT.B1", "colorable": "colorable"}),
               explain="活跃变量逆向不动点 + 干涉图着色。")


def _t_cp_phase_fill(rng):
    return _mk("compiler.intro.phases", "fill", 4,
               "编译过程中，识别单词的阶段是____分析，把单词组织成语法单位的阶段是____分析。",
               [["词法"], ["语法"]], explain="词法→单词，语法→短语。")


def _t_cp_lr_judge(rng):
    return _mk("compiler.parse.lr", "judge", 2,
               "判断：SLR(1) 用 FOLLOW 集限制归约动作的填写列，因此比 LR(0) 更精确。",
               True, explain="LR(0) 对所有终结符归约，SLR 仅对 FOLLOW(A)。")


def _t_cp_ll1_choice(rng):
    return _mk("compiler.parse.ll1", "choice", 2,
               "LL(1) 文法要求同一非终结符的各产生式 SELECT 集（ ）。",
               "A", options={"A": "两两不相交", "B": "完全相同", "C": "都含 ε", "D": "都含 $"},
               explain="SELECT 集两两不交才能唯一选择产生式。")




TEMPLATES["co"] = [
    _template("co.data.float", "calc", _t_co_ieee_enc),
    _template("co.data.float", "calc", _t_co_ieee_add),
    _template("co.alu.booth", "calc", _t_co_booth),
    _template("co.data.check", "calc", _t_co_hamming),
    _template("co.mem.cache", "calc", _t_co_cache),
    _template("co.cpu.pipeline", "calc", _t_co_pipeline),
    _template("co.mem.main", "calc", _t_co_storage),
    _template("co.data.repr", "fill", _t_co_repr_fill),
    _template("co.mem.cache", "judge", _t_co_cache_judge),
]
TEMPLATES["compiler"] = [
    _template("compiler.lex.dfa", "calc", _t_cp_regex),
    _template("compiler.parse.first", "calc", _t_cp_first),
    _template("compiler.parse.ll1", "calc", _t_cp_ll1),
    _template("compiler.parse.lr", "calc", _t_cp_lr),
    _template("compiler.opt.local", "calc", _t_cp_dag),
    _template("compiler.opt.dataflow", "calc", _t_cp_liveness),
    _template("compiler.intro.phases", "fill", _t_cp_phase_fill),
    _template("compiler.parse.lr", "judge", _t_cp_lr_judge),
    _template("compiler.parse.ll1", "choice", _t_cp_ll1_choice),
]


# ---- DS（8 类可验算模板 + 非计算变体） ----

def _t_ds_avl(rng):
    ops = []
    keys = set()
    for _ in range(rng.randint(5, 12)):
        k = rng.randint(0, 40)
        if keys and rng.random() < 0.3:
            ops.append({"op": "delete", "key": rng.choice(sorted(keys))})
            keys.discard(ops[-1]["key"])
        else:
            ops.append({"op": "insert", "key": k})
            keys.add(k)
    args = {"operations": ops}
    r = verifiers.get("ds.avl")(**args)
    seq = ", ".join(f"{'删' if o['op']=='delete' else '插'}{o['key']}" for o in ops)
    return _mk("ds.tree.avl", "calc", 7, f"AVL 树操作序列：{seq}。求最终中序与层序序列。",
               {"inorder": r["final_inorder"], "levelorder": r["final_levelorder"]},
               verify=_v("ds.avl", args, {"inorder": "final_inorder", "levelorder": "final_levelorder"}),
               explain="逐步插入/删除并旋转，中序有序。")


def _t_ds_rb(rng):
    ops = [{"op": "insert", "key": rng.randint(0, 50)} for _ in range(rng.randint(5, 12))]
    args = {"operations": ops}
    r = verifiers.get("ds.rbtree")(**args)
    seq = ", ".join(str(o["key"]) for o in ops)
    return _mk("ds.tree.rb", "calc", 8, f"红黑树依次插入 {seq}，求最终中序序列。",
               {"inorder": r["final_inorder"]},
               verify=_v("ds.rbtree", args, {"inorder": "final_inorder"}),
               explain="插入修复含变色/旋转，中序有序。")


def _t_ds_btree(rng):
    order = rng.choice([3, 4, 5])
    ops = [{"op": "insert", "key": rng.randint(0, 60)} for _ in range(rng.randint(6, 14))]
    plus = rng.random() < 0.5
    args = {"order": order, "operations": ops, "plus": plus}
    r = verifiers.get("ds.btree")(**args)
    seq = ", ".join(str(o["key"]) for o in ops)
    kind = "B+ 树" if plus else "B 树"
    return _mk("ds.tree.btree", "calc", 7, f"{order} 阶 {kind}依次插入 {seq}，求最终中序关键字序列。",
               {"inorder": r["final_inorder"]},
               verify=_v("ds.btree", args, {"inorder": "final_inorder"}),
               explain="插入触发分裂，中序有序。")


def _t_ds_kmp(rng):
    text = "".join(rng.choice("abc") for _ in range(rng.randint(8, 20)))
    pat = "".join(rng.choice("abc") for _ in range(rng.randint(2, 4)))
    args = {"text": text, "pattern": pat}
    r = verifiers.get("ds.kmp")(**args)
    return _mk("ds.string.kmp", "calc", 7, f"主串 {text}、模式 {pat}，求 KMP 的 next 数组与所有匹配位置。",
               {"next": r["next"], "matches": r["matches"]},
               verify=_v("ds.kmp", args, {"next": "next", "matches": "matches"}),
               explain="前缀函数求 next，逐趟匹配。")


def _t_ds_huffman(rng):
    syms = ["a", "b", "c", "d", "e", "f"][:rng.randint(3, 6)]
    weights = {s: rng.randint(1, 30) for s in syms}
    args = {"weights": weights}
    r = verifiers.get("ds.huffman")(**args)
    desc = ", ".join(f"{s}{w}" for s, w in weights.items())
    return _mk("ds.tree.huffman", "calc", 7, f"字符权值 {desc}，构造哈夫曼树求 WPL。",
               {"wpl": r["wpl"]}, verify=_v("ds.huffman", args, {"wpl": "wpl"}),
               explain="反复合并最小两权，WPL=Σ合并权。")


def _t_ds_mst(rng):
    n = rng.randint(3, 6)
    nodes = [f"v{i}" for i in range(n)]
    edges = [[nodes[i], nodes[j], rng.randint(1, 15)] for i in range(n) for j in range(i + 1, n) if rng.random() < 0.6]
    for i in range(n - 1):  # 保底连通
        edges.append([nodes[i], nodes[i + 1], rng.randint(1, 15)])
    algo = rng.choice(["prim", "kruskal"])
    args = {"nodes": nodes, "edges": edges, "algo": algo}
    r = verifiers.get("ds.mst_aoe")(**args)
    desc = ", ".join(f"{u}-{v}:{w}" for u, v, w in edges)
    return _mk("ds.graph.mst", "calc", 7, f"无向带权图边 {desc}，用 {algo} 求最小生成树总权值。",
               {"total": r["total_weight"]}, verify=_v("ds.mst_aoe", args, {"total": "total_weight"}),
               explain=f"{algo} 贪心选边，总权 {r['total_weight']}。")


def _t_ds_aoe(rng):
    n = rng.randint(3, 5)
    nodes = [f"v{i}" for i in range(n)]
    edges = [[nodes[i], nodes[j], rng.randint(1, 9)] for i in range(n) for j in range(i + 1, n) if rng.random() < 0.6]
    for i in range(n - 1):
        edges.append([nodes[i], nodes[i + 1], rng.randint(1, 9)])
    args = {"nodes": nodes, "edges": edges, "algo": "aoe"}
    r = verifiers.get("ds.mst_aoe")(**args)
    desc = ", ".join(f"{u}→{v}({w})" for u, v, w in edges)
    return _mk("ds.graph.aoe", "calc", 7, f"AOE 网活动 {desc}，求工程工期。",
               {"duration": r["project_duration"]}, verify=_v("ds.mst_aoe", args, {"duration": "project_duration"}),
               explain="拓扑 ve/vl 推得最长路径工期。")


def _t_ds_flow(rng):
    n = rng.randint(2, 4)
    nodes = ["s", "t"] + [f"n{i}" for i in range(n)]
    edges = [[u, v, rng.randint(1, 12)] for u in nodes for v in nodes if u != v and rng.random() < 0.4]
    edges.append(["s", nodes[2], rng.randint(1, 12)])
    edges.append([nodes[2], "t", rng.randint(1, 12)])
    args = {"nodes": nodes, "edges": edges, "source": "s", "sink": "t", "algo": "dinic"}
    r = verifiers.get("ds.shortest_flow")(**args)
    desc = ", ".join(f"{u}→{v}:{w}" for u, v, w in edges)
    return _mk("ds.graph.flow", "calc", 7, f"容量网络 {desc}，求 s 到 t 最大流。",
               {"max_flow": r["max_flow"]}, verify=_v("ds.shortest_flow", args, {"max_flow": "max_flow"}),
               explain="Dinic 增广，最大流=最小割。")


def _t_ds_sort(rng):
    algo = rng.choice(["insertion", "shell", "heap", "quick", "merge", "radix"])
    data = [rng.randint(0, 99) for _ in range(rng.randint(5, 10))]
    args = {"data": data, "algo": algo}
    r = verifiers.get("ds.sort_trace")(**args)
    return _mk("ds.sort.internal", "calc", 6, f"用{algo}排序 {data}，求排序结果。",
               {"sorted": r["sorted"]}, verify=_v("ds.sort_trace", args, {"sorted": "sorted"}),
               explain=f"{algo} 排序结果。")


def _t_ds_fill(rng):
    n = rng.randint(3, 15)
    depth = n.bit_length()
    return _mk("ds.tree.basic", "fill", 4,
               f"含 {n} 个结点的完全二叉树深度为____。", [[str(depth)]],
               explain=f"⌊log2 {n}⌋+1 = {depth}。")


def _t_ds_judge(rng):
    algo = rng.choice(["归并", "快速", "插入", "堆"])
    stable = algo in ("归并", "插入")
    return _mk("ds.sort.internal", "judge", 2,
               f"判断：{algo}排序是稳定的排序算法。", stable,
               explain=f"{algo}排序{'稳定' if stable else '不稳定'}。")


TEMPLATES["ds"] = [
    _template("ds.tree.avl", "calc", _t_ds_avl),
    _template("ds.tree.rb", "calc", _t_ds_rb),
    _template("ds.tree.btree", "calc", _t_ds_btree),
    _template("ds.string.kmp", "calc", _t_ds_kmp),
    _template("ds.tree.huffman", "calc", _t_ds_huffman),
    _template("ds.graph.mst", "calc", _t_ds_mst),
    _template("ds.graph.aoe", "calc", _t_ds_aoe),
    _template("ds.graph.flow", "calc", _t_ds_flow),
    _template("ds.sort.internal", "calc", _t_ds_sort),
    _template("ds.tree.basic", "fill", _t_ds_fill),
    _template("ds.sort.internal", "judge", _t_ds_judge),
]
