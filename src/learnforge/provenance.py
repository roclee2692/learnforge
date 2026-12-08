"""来源硬审计与反证冲突图谱（Stage 1）。

设计目标：代码级防幻觉。所有经验/资源进入账本前必须经过本模块的策略执行；
即使模型伪标 `source_type="official"`，商业域名、软文特征、伪布尔核验与本地原文
不一致都会被强制降级，并留下可审计的 `downgrade_reason`。

本模块只读数据仓库内的 `packs/*/experiences.jsonl` 与 `sources/` 原文；
绝不打开 `holdout/*.jsonl`。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import yamlcompat as yaml
from .store import Data, LFError

SOURCE_TYPES = ("official", "paper", "primary_post", "community_consensus",
                "commercial", "search_summary", "personal_note")
EVIDENCE_LEVELS = ("high", "medium", "low", "anecdotal")
EVIDENCE_RANK = {"high": 3, "medium": 2, "low": 1, "anecdotal": 0}
RANK_LEVEL = {3: "high", 2: "medium", 1: "low", 0: "anecdotal"}

TRACKING_KEYS = {"spm", "ref", "fbclid", "gclid", "yclid", "mc_cid", "mc_eid", "igshid"}

BUILTIN_COMMERCIAL_DOMAINS = {
    "taobao.com", "tmall.com", "jd.com", "pinduoduo.com", "amazon.com", "amzn.to",
    "ebay.com", "shopee.sg", "shopee.com", "udemy.com", "skillshare.com",
    "gumroad.com", "teespring.com", "coursera.org", "kajabi.com",
}
BUILTIN_COMMERCIAL_PATTERNS = [
    "加微信", "加v", "扫码", "二维码", "优惠券", "限时优惠", "私信", "课程报名",
    "报名咨询", "带货", "佣金", "返利", "affiliate", "referral", "promo code",
    "折扣码", "购买链接", "下单", "领券", "免费领取", "训练营招生", "软文", "广告合作",
]

_LOCAL_SOURCE_RE = re.compile(r"^(sources/|packs/[A-Za-z0-9_.-]+/sources/)")


# ---------------------------------------------------------------- 策略加载

def _policy(data_root: Path | None) -> dict:
    domains = set(BUILTIN_COMMERCIAL_DOMAINS)
    patterns = list(BUILTIN_COMMERCIAL_PATTERNS)
    if data_root is None:
        return {"commercial_domains": domains, "commercial_patterns": patterns}
    root = Path(data_root)
    doc = {}
    f = root / "provenance_policy.yaml"
    if f.is_file():
        try:
            doc = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except Exception:
            doc = {}
    if not doc:
        marker = root / "learnforge.yaml"
        if marker.is_file():
            try:
                cfg = yaml.safe_load(marker.read_text(encoding="utf-8")) or {}
                doc = cfg.get("provenance") or {}
            except Exception:
                doc = {}
    if isinstance(doc, dict):
        for d in doc.get("commercial_domains") or []:
            domains.add(str(d).strip().lower().lstrip("."))
        for p in doc.get("commercial_patterns") or []:
            if str(p).strip():
                patterns.append(str(p).strip().lower())
    return {"commercial_domains": domains, "commercial_patterns": patterns}


def _domain_matches(domain: str, domains: set) -> bool:
    d = (domain or "").lower().lstrip(".")
    return any(d == x or d.endswith("." + x) for x in domains)


# ---------------------------------------------------------------- URL 规范化

def canonicalize_url(raw_url: str) -> tuple[str, str]:
    """剥离 utm_*/spm/ref/fbclid 等追踪参数，返回 (canonical_url, canonical_domain)。"""
    raw = str(raw_url or "").strip()
    if not raw:
        return "", ""
    if "://" not in raw:
        return raw, ""
    try:
        sp = urlsplit(raw)
    except ValueError:
        return raw, ""
    if sp.scheme.lower() not in ("http", "https") or not sp.hostname:
        return raw, ""
    host = sp.hostname.lower()
    if host.startswith("www."):
        host = host[4:]
    netloc = host
    try:
        port = sp.port
    except ValueError:
        port = None
    if port and port not in (80, 443):
        netloc = f"{host}:{port}"
    pairs = []
    for k, v in parse_qsl(sp.query, keep_blank_values=True):
        kl = k.lower()
        if kl.startswith("utm_") or kl in TRACKING_KEYS:
            continue
        pairs.append((k, v))
    path = sp.path or "/"
    canonical = urlunsplit((sp.scheme.lower(), netloc, path, urlencode(pairs, doseq=True), ""))
    return canonical, host


def _valid_http_url(url: str) -> bool:
    try:
        sp = urlsplit(url)
    except ValueError:
        return False
    return sp.scheme.lower() in ("http", "https") and bool(sp.hostname)


def _valid_iso8601(s: str) -> bool:
    t = str(s or "").strip()
    if not t:
        return False
    try:
        datetime.fromisoformat(t.replace("Z", "+00:00"))
        return True
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------- 本地原文核验

def _effective_len(s: str) -> int:
    return len(re.sub(r"\s+", "", str(s or "")))


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _local_source_path(raw: str, *, data_root: Path | None, pack: str | None) -> tuple[Path | None, str | None]:
    """返回 (可读路径, 拒绝原因)。路径穿越 / 绝对路径 / holdout 一律拒绝。"""
    raw = str(raw or "").strip()
    if not raw or "://" in raw or not _LOCAL_SOURCE_RE.match(raw):
        return None, "invalid_local_source"
    if raw.startswith("/") or raw.startswith("~"):
        return None, "invalid_local_source"
    parts = Path(raw).parts
    if ".." in parts or any(p in ("", ".") for p in parts):
        return None, "path_traversal"
    if "holdout" in parts:
        return None, "holdout_forbidden"
    if data_root is None:
        return None, "local_source_unverifiable"
    root = Path(data_root)
    if raw.startswith("packs/"):
        cand = root / raw
    elif pack:
        cand = root / "packs" / pack / raw
    else:
        direct = root / raw
        if direct.is_file():
            cand = direct
        else:
            matches = [p for p in sorted((root / "packs").glob(f"*/{raw}")) if p.is_file()]
            if len(matches) == 1:
                cand = matches[0]
            else:
                return None, "local_source_requires_pack"
    try:
        real = Path(cand).resolve()
        real.relative_to(root.resolve())
    except (ValueError, OSError):
        return None, "path_traversal"
    if "holdout" in real.relative_to(root.resolve()).parts:
        return None, "holdout_forbidden"
    if not real.is_file():
        return None, "local_source_missing"
    return real, None


def _commercial_hit(entry: dict, policy: dict) -> tuple[bool, list[str]]:
    reasons = []
    canonical = str(entry.get("canonical_url") or "")
    domain = str(entry.get("canonical_domain") or "")
    if domain and _domain_matches(domain, policy["commercial_domains"]):
        reasons.append("commercial_domain")
    elif canonical and "://" in canonical:
        try:
            h = urlsplit(canonical).hostname or ""
        except ValueError:
            h = ""
        if h and _domain_matches(h, policy["commercial_domains"]):
            reasons.append("commercial_domain")
    hay = " ".join(str(entry.get(k) or "") for k in
                   ("title", "summary", "source", "verbatim_quote", "raw_url")).lower()
    for pat in policy["commercial_patterns"]:
        if pat and pat.lower() in hay:
            reasons.append("commercial_pattern")
            break
    return bool(reasons), reasons


# ---------------------------------------------------------------- 核心策略

def enforce_evidence_policy(entry: dict, *, data_root: Path | None = None,
                            pack: str | None = None) -> dict:
    """返回补全审计字段并执行硬封顶的新字典；不修改入参。"""
    if not isinstance(entry, dict):
        raise LFError("经验条目必须是 JSON 对象")
    out = dict(entry)
    reasons: list[str] = []
    policy = _policy(data_root)

    st = out.get("source_type") or "personal_note"
    if st not in SOURCE_TYPES:
        raise LFError(f"source_type 只能是 {sorted(SOURCE_TYPES)}，收到 {st!r}")
    out["source_type"] = st

    raw_url = str(out.get("raw_url") or out.get("uri") or "").strip()
    canonical, domain = canonicalize_url(raw_url)
    out["raw_url"] = raw_url
    out["canonical_url"] = canonical
    out["canonical_domain"] = domain or str(out.get("canonical_domain") or "").lower()

    for k in ("verbatim_quote", "retrieved_at", "content_sha256"):
        out[k] = str(out.get(k) or "").strip()
    for k in ("applicability_conditions", "counter_evidence"):
        v = out.get(k)
        if v is None:
            out[k] = []
        elif isinstance(v, str):
            out[k] = [v.strip()] if v.strip() else []
        elif isinstance(v, list):
            out[k] = [str(x).strip() for x in v if str(x).strip()]
        else:
            raise LFError(f"{k} 必须是字符串列表")

    # 证据等级基线
    orig_level = out.get("evidence_level")
    if orig_level not in EVIDENCE_LEVELS:
        orig_level = "low"
        reasons.append("invalid_evidence_level")
    level = orig_level
    rank = EVIDENCE_RANK[level]

    # 防布尔伪造
    verified_raw = out.get("verified_original")
    verified = verified_raw is True
    if verified_raw not in (True, False, None):
        reasons.append("verified_original_not_bool")
        verified = False
    # 安全前置：任何来源（含个人笔记）的本地路径都不得穿越或指向 holdout
    if verified and _LOCAL_SOURCE_RE.match(raw_url):
        _path, _err = _local_source_path(raw_url, data_root=data_root, pack=pack)
        if _err in ("path_traversal", "holdout_forbidden"):
            reasons.append(_err)
            verified = False
    if verified and st != "personal_note":
        if not (_valid_http_url(raw_url) or _LOCAL_SOURCE_RE.match(raw_url)):
            reasons.append("invalid_raw_url")
            verified = False
        if _effective_len(out["verbatim_quote"]) < 12:
            reasons.append("quote_too_short")
            verified = False
        if not _valid_iso8601(out["retrieved_at"]):
            reasons.append("invalid_retrieved_at")
            verified = False

    # 本地原文实读校验
    if verified and st != "personal_note" and _LOCAL_SOURCE_RE.match(raw_url):
        path, err = _local_source_path(raw_url, data_root=data_root, pack=pack)
        if err:
            reasons.append(err)
            verified = False
        else:
            try:
                raw_bytes = path.read_bytes()
                text = raw_bytes.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                reasons.append("local_source_unreadable")
                verified = False
            else:
                if _norm_ws(out["verbatim_quote"]) not in _norm_ws(text):
                    reasons.append("quote_mismatch")
                    verified = False
                else:
                    out["content_sha256"] = hashlib.sha256(raw_bytes).hexdigest()
    out["verified_original"] = bool(verified)

    # 商业/软文识别：即使伪标 official 也强制降级
    commercial, creasons = _commercial_hit(out, policy)
    if commercial:
        reasons.extend(creasons)
        if "commercial_domain" in creasons:
            out["source_type"] = "commercial"
            st = "commercial"
        rank = 0
        level = "anecdotal"

    # 硬封顶
    cap = 3
    if st == "commercial":
        cap = 0
        reasons.append("commercial_cap")
    elif st == "search_summary":
        cap = min(cap, 1)
        reasons.append("search_summary_cap")
    elif st == "personal_note":
        if rank > 2:
            reasons.append("personal_note_cap")
        cap = min(cap, 2)
    elif not out["verified_original"]:
        cap = min(cap, 1)
        reasons.append("unverified_cap")
    elif st in ("primary_post", "community_consensus"):
        if not (out["raw_url"] and _effective_len(out["verbatim_quote"]) >= 12):
            cap = min(cap, 1)
            reasons.append("direct_link_quote_required")
    elif st == "official" or st == "paper":
        pass
    rank = min(rank, cap)
    out["evidence_level"] = RANK_LEVEL[rank]

    if not out["content_sha256"] and out["verified_original"] and out["verbatim_quote"]:
        out["content_sha256"] = hashlib.sha256(_norm_ws(out["verbatim_quote"]).encode("utf-8")).hexdigest()

    # 仅当证据等级真的下降或来源类型被强制改写时标记 downgraded；纯校验补全不算降级
    hard_reasons = [r for r in reasons if r not in ("invalid_evidence_level",)]
    downgraded = rank < EVIDENCE_RANK[orig_level] or bool(hard_reasons)
    if downgraded:
        out["downgraded"] = True
        out["original_evidence_level"] = orig_level
        out["downgrade_reasons"] = list(dict.fromkeys(reasons))
        out["downgrade_reason"] = ";".join(out["downgrade_reasons"])
    else:
        out.pop("downgraded", None)
        out.pop("original_evidence_level", None)
        out.pop("downgrade_reasons", None)
        out.pop("downgrade_reason", None)
    return out


# ---------------------------------------------------------------- 审计与冲突图谱

def _integrity_score(rows: list[dict], unique_sources: int) -> float:
    n = len(rows)
    if not n:
        return 0.0
    verified = sum(1 for r in rows if r.get("verified_original") or r.get("source_type") == "personal_note")
    high = sum(1 for r in rows if EVIDENCE_RANK.get(r.get("evidence_level"), 0) >= 2)
    counter = sum(1 for r in rows if r.get("counter_evidence"))
    commercial = sum(1 for r in rows if r.get("source_type") == "commercial")
    diversity = min(unique_sources / n, 1.0)
    score = (0.35 * verified / n + 0.20 * diversity + 0.20 * high / n +
             0.15 * counter / n + 0.10 * (1 - commercial / n))
    return round(max(0.0, min(1.0, score)), 4)


def audit_pack_provenance(data: Data, pack: str) -> dict:
    """独立来源计票、降级清单与按知识点的反证冲突图谱。"""
    from . import human_skill
    data.pack(pack)
    raw_rows = human_skill.experiences(data, pack)
    rows = [enforce_evidence_policy(e, data_root=data.root, pack=pack) for e in raw_rows]

    urls = {r["canonical_url"] for r in rows if r.get("canonical_url")}
    no_url = sum(1 for r in rows if not r.get("canonical_url"))
    by_type = Counter(r.get("source_type", "personal_note") for r in rows)
    downgraded = [{
        "id": r.get("id", ""), "title": r.get("title", ""),
        "original_evidence_level": r.get("original_evidence_level"),
        "evidence_level": r.get("evidence_level"),
        "downgrade_reason": r.get("downgrade_reason", ""),
        "source_type": r.get("source_type"),
    } for r in rows if r.get("downgraded")]
    unverified = sum(1 for r in rows if not r.get("verified_original")
                     and r.get("source_type") != "personal_note")
    commercial = sum(1 for r in rows if r.get("source_type") == "commercial")
    with_counter = sum(1 for r in rows if r.get("counter_evidence"))

    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        cs = r.get("concepts") or []
        for c in (cs if isinstance(cs, list) else [cs]):
            groups[str(c) or "_general"].append(r)
        if not cs:
            groups["_general"].append(r) if r not in groups["_general"] else None

    conflict_groups = []
    for concept, items in sorted(groups.items()):
        # 同一知识点下按 canonical_url 去重计票
        supports = []
        seen = set()
        for r in items:
            key = r.get("canonical_url") or f"id:{r.get('id')}"
            if key in seen:
                continue
            seen.add(key)
            supports.append({
                "id": r.get("id", ""), "title": r.get("title", ""),
                "source_type": r.get("source_type"), "evidence_level": r.get("evidence_level"),
                "claim": str(r.get("summary", ""))[:240],
                "canonical_url": r.get("canonical_url", ""),
                "verified_original": bool(r.get("verified_original")),
            })
        counters = [{
            "id": r.get("id", ""), "title": r.get("title", ""),
            "evidence_level": r.get("evidence_level"),
            "counter_evidence": list(r.get("counter_evidence") or []),
            "applicability_conditions": list(r.get("applicability_conditions") or []),
        } for r in items if r.get("counter_evidence") or r.get("applicability_conditions")]
        levels = {EVIDENCE_RANK.get(r.get("evidence_level"), 0) for r in supports}
        conflict = bool(counters) or (len(supports) >= 2 and (max(levels) - min(levels) >= 2))
        conflict_groups.append({
            "concept": concept,
            "supports": supports,
            "counters": counters,
            "applicability_conditions": sorted({c for r in items for c in (r.get("applicability_conditions") or [])}),
            "conflict": conflict,
        })

    return {
        "pack": pack,
        "total": len(rows),
        "unique_sources": len(urls) + no_url,
        "by_source_type": dict(sorted(by_type.items())),
        "unverified_count": unverified,
        "downgraded_entries": downgraded,
        "downgraded_count": len(downgraded),
        "commercial_count": commercial,
        "with_counter_evidence": with_counter,
        "integrity_score": _integrity_score(rows, len(urls) + no_url),
        "conflict_groups": conflict_groups,
        "audit_rows": rows,
    }


def audit_summary(audit: dict) -> dict:
    """精简版审计摘要（供漏斗/简报/导出复用，不含逐条正文）。"""
    keys = ("pack", "total", "unique_sources", "by_source_type", "unverified_count",
            "downgraded_count", "commercial_count", "with_counter_evidence", "integrity_score")
    return {k: audit.get(k) for k in keys}