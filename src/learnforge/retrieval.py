"""检索引擎：倒排索引 BM25 + RRF（Reciprocal Rank Fusion）多路融合。

零依赖。BM25 用预计算倒排表（词元 → 文档 postings）加速，避免每查询全表扫描；
RRF 融合 BM25 排名与词元重叠（Jaccard）排名。输出与朴素实现一致（同种子可复现）。
"""
from __future__ import annotations

import math
import re
from collections import Counter


def tokens(text):
    text = str(text).lower()
    out = re.findall(r"[a-z0-9_]+", text)
    for run in re.findall(r"[一-鿿]+", text):
        out += [run[i:i + 2] for i in range(len(run) - 1)] or [run]
    return out


def tokenize_advanced(text):
    """中英文混合 + 驼峰/下划线标识符 + 专业缩写分词。

    驼峰边界拆分（getUserName→get/user/name）、下划线拆分、连续大写缩写保留（HTTPServer→http/server），
    中文二元组。返回小写词元列表。
    """
    text = str(text)
    out = []
    # 先抽出中文二元组
    for run in re.findall(r"[一-鿿]+", text):
        out += [run[i:i + 2] for i in range(len(run) - 1)] or [run]
    # 标识符/英文：驼峰与下划线拆分
    for word in re.findall(r"[A-Za-z][A-Za-z0-9_]*", text):
        # 下划线拆分
        for part in word.split("_"):
            if not part:
                continue
            # 驼峰：在大写前切（连续大写视为缩写，缩写后接小写时切在缩写末字母前）
            pieces = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", part)
            pieces = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", pieces)
            for p in pieces.split():
                out.append(p.lower())
    return out


class BM25Index:
    def __init__(self, docs, k1=1.2, b=0.75, delta=0.0, tokenizer=None):
        """docs: [(id, text)]。预计算倒排表与文档长度。

        delta>0 启用 BM25+（每词项贡献加 δ 下界，缓解长文档 tf 饱和）；tokenizer 可换高级分词。
        内置查询缓存（docs 不变时命中；重建索引即失效）。
        """
        self.ids = [d[0] for d in docs]
        self.tf = []
        self.dl = []
        self.inverted = {}
        tok = tokenizer or tokens
        for di, (_, text) in enumerate(docs):
            c = Counter(tok(text))
            self.tf.append(c)
            self.dl.append(sum(c.values()))
            for t in c:
                self.inverted.setdefault(t, []).append(di)
        self.n = len(docs)
        self.avgdl = (sum(self.dl) / self.n) if self.n else 1.0
        if self.avgdl == 0:
            self.avgdl = 1.0  # 全空文档保护
        self.k1, self.b, self.delta = k1, b, delta
        self.tok = tok
        self.df = {t: len(p) for t, p in self.inverted.items()}
        self.norm = [k1 * (1 - b + b * dl / self.avgdl) for dl in self.dl]
        self.idf = {t: math.log(1 + (self.n - df + 0.5) / (df + 0.5)) for t, df in self.df.items()}
        self._cache = {}

    def search(self, query, k=10):
        ck = (query, k)
        if ck in self._cache:
            return self._cache[ck]
        q = self.tok(query)
        scores = {}
        inverted, tf, norm, idf = self.inverted, self.tf, self.norm, self.idf
        k1p = self.k1 + 1
        delta = self.delta
        for t in q:
            postings = inverted.get(t)
            if not postings:
                continue
            w = idf[t]
            for di in postings:
                f = tf[di][t]
                scores[di] = scores.get(di, 0.0) + w * (f * k1p / (f + norm[di]) + delta)
        ranked = sorted(scores.items(), key=lambda x: (-x[1], self.ids[x[0]]))
        res = [(self.ids[di], round(s, 6)) for di, s in ranked[:k]]
        self._cache[ck] = res
        return res


def jaccard_rank(docs, query, k=10):
    qs = set(tokens(query))
    scored = []
    for did, text in docs:
        ts = set(tokens(text))
        j = len(qs & ts) / len(qs | ts) if (qs or ts) else 0.0
        if j > 0:
            scored.append((did, j))
    scored.sort(key=lambda x: (-x[1], x[0]))
    return scored[:k]


def rrf_fuse(rankings, k=60, top=10):
    """RRF：score(d) = Σ 1/(k + rank_i(d))。rankings: [[(id, score), ...], ...]。"""
    fused = {}
    for ranking in rankings:
        for rank, (did, _) in enumerate(ranking, 1):
            fused[did] = fused.get(did, 0.0) + 1.0 / (k + rank)
    out = sorted(fused.items(), key=lambda x: (-x[1], x[0]))
    return [(did, round(s, 6)) for did, s in out[:top]]


def retrieve(docs, query, k=10):
    """BM25 + Jaccard 两路 RRF 融合检索。"""
    idx = BM25Index(docs)
    bm = idx.search(query, k=max(k, 20))
    jc = jaccard_rank(docs, query, k=max(k, 20))
    return rrf_fuse([bm, jc], top=k)

def retrieve_advanced(docs, query, k=10, delta=1.0):
    """BM25+（δ 下界）+ 高级分词 + Jaccard 两路 RRF 融合。"""
    idx = BM25Index(docs, delta=delta, tokenizer=tokenize_advanced)
    bm = idx.search(query, k=max(k, 20))
    jc = jaccard_rank(docs, query, k=max(k, 20))
    return rrf_fuse([bm, jc], top=k)


def multi_source_rrf(sources, query, k=10, delta=1.0, rrf_k=60):
    """多源 RRF 融合召回。sources: [(name, docs)]，如教材页码/experiences/skills。

    每源用 BM25+ 高级分词独立排名，再 RRF 融合（跨源同 id 累加）。返回 [(id, fused_score)]。
    """
    rankings = []
    for name, docs in sources:
        if not docs:
            continue
        idx = BM25Index(docs, delta=delta, tokenizer=tokenize_advanced)
        rankings.append(idx.search(query, k=max(k, 20)))
    return rrf_fuse(rankings, k=rrf_k, top=k)


def load_pack_sources(data, pack):
    """从数据仓库装载多源文档：教材页码、experiences.jsonl、skills/（只读，不碰 holdout）。"""
    from .store import read_jsonl
    sources = []
    book_dir = data.p("packs", pack, "book")
    pages = []
    if book_dir.exists():
        import json
        for f in sorted(book_dir.glob("*.pages.jsonl")):
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    p = json.loads(line)
                    pages.append((f"{f.stem}#p{p.get('page')}", p.get("text", "")))
    if pages:
        sources.append(("book", pages))
    exp = data.p("packs", pack, "experiences.jsonl")
    if exp.exists():
        recs = read_jsonl(exp)
        sources.append(("experiences", [(r.get("id", f"exp{i}"),
                                         f"{r.get('title','')} {r.get('summary','')}") for i, r in enumerate(recs)]))
    skills_dir = data.p("packs", pack, "skills")
    skills = []
    if skills_dir.exists():
        import json
        for f in sorted(skills_dir.glob("*.json")):
            card = json.loads(f.read_text(encoding="utf-8"))
            v = card.get("versions", [{}])[-1]
            skills.append((card.get("id", f.stem), f"{card.get('title','')} {' '.join(v.get('steps',[]))}"))
    if skills:
        sources.append(("skills", skills))
    return sources
