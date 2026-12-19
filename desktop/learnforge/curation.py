"""v3.0 资源策展与核查引擎（Stage 9）。

设计原则：
- 学习效果优先：有经核查的原始资源时，推荐原始资源，不用 AI 二手长教材替代。
- 三级核查不可伪造：`verified_original` 只接受带 URL/本地路径、≥12 有效字符原文摘录、
  合法 retrieved_at 的记录；否则强制降级。`is_real_exam` / `official` 也按来源类型封顶。
- 播放量、商业热度不进入高优先级评分；commercial / search_summary 会被降权。
- 仅写 packs/<pack>/curated.jsonl 与拒绝审计；绝不读 holdout/。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import events, provenance
from .store import Data, LFError, append_jsonl, read_jsonl, stamp

VERIFICATION = ("verified_original", "summary_only", "unverified")
VER_RANK = {"verified_original": 3, "summary_only": 2, "unverified": 1}
TASK_TYPES = ("final_exam", "coding", "language_exam", "study_method")
LEVELS = ("入门", "进阶", "冲刺", "通用")
MEDIA_TYPES = ("docs", "course", "video", "audio", "practice", "paper", "book", "interactive", "repo")
SOURCE_TYPES = {"official", "paper", "primary_post", "community_consensus", "commercial",
                "search_summary", "personal_note"}
_TASK_RANK = {
    "final_exam": {"official": 30, "paper": 28, "book": 22, "docs": 20, "practice": 18,
                   "course": 14, "interactive": 12, "video": 8, "audio": 4, "repo": 6},
    "coding": {"official": 30, "docs": 29, "repo": 26, "interactive": 22, "course": 15,
               "book": 12, "paper": 10, "practice": 8, "video": 6, "audio": 2},
    "language_exam": {"official": 32, "practice": 26, "book": 22, "course": 18, "audio": 15,
                      "docs": 12, "video": 6, "community_consensus": 4, "paper": 2},
    "study_method": {"paper": 32, "official": 22, "book": 16, "course": 12, "docs": 10,
                     "community_consensus": 6, "video": 4, "practice": 2},
}
_LOCAL_RE = re.compile(r"^(packs/[^/]+/sources/[^/]+|sources/[^/]+)$")
_SECRET_KEYS = {"api_key", "apikey", "authorization", "password", "secret", "bearer_token", "access_token"}


def _reject_secret(value, path="resource"):
    if isinstance(value, dict):
        for k, v in value.items():
            if str(k).strip().lower() in _SECRET_KEYS:
                raise LFError(f"{path} 不得包含明文密钥字段 {k}")
            _reject_secret(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _reject_secret(v, f"{path}[{i}]")



def _eff(s: str) -> int:
    return len(re.sub(r"\s+", "", str(s or "")))


def _iso(s: str) -> bool:
    try:
        datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return True
    except (ValueError, TypeError):
        return False


def _sha(s: str) -> str:
    return hashlib.sha256(str(s).encode("utf-8")).hexdigest()


def _builtin() -> list[dict]:
    """经策展的种子目录。seed 记录是代码内可信数据，不会被用户提交路径伪标。"""

    def r(**kw):
        rec = {
            "id": kw["id"], "pack": kw["pack"], "title": kw["title"], "url": kw["url"],
            "provider": kw["provider"], "media_type": kw["media_type"], "level": kw["level"],
            "task_types": kw["task_types"], "concepts": kw.get("concepts", []),
            "reason": kw["reason"], "verification": kw.get("verification", "summary_only"),
            "source_type": kw.get("source_type", "official"), "segments": kw.get("segments", []),
            "curator_seed": True, "official": kw.get("official", True),
            "is_real_exam": kw.get("is_real_exam", False),
            "retrieved_at": "2026-12-11T00:00:00+08:00",
            "created": "2026-12-11T00:00:00+08:00",
        }
        if rec["verification"] == "verified_original":
            rec["verbatim_quote"] = kw.get("quote", "经策展核查的官方原始页面内容（seed）")
            rec["content_sha256"] = _sha(rec["verbatim_quote"])
        return rec

    return [
        r(id="cur-db-pg", pack="db", title="PostgreSQL 官方文档：SQL 语法与查询",
          url="https://www.postgresql.org/docs/current/", provider="PostgreSQL Global Development Group",
          media_type="docs", level="通用", task_types=["final_exam", "coding"], concepts=["db.sql", "db.query"],
          reason="一手官方文档，覆盖 SELECT/JOIN/聚合/执行计划；语法争议以此为准。",
          verification="verified_original", source_type="official",
          quote="PostgreSQL is a powerful, open source object-relational database system",
          segments=[{"label": "SQL 查询基础", "at": "Part II"}, {"label": "EXPLAIN", "at": "Chapter 14"}]),
        r(id="cur-db-movie", pack="db", title="CMU 15-445 数据库系统导论", url="https://15445.courses.cs.cmu.edu/",
          provider="Carnegie Mellon University", media_type="course", level="进阶",
          task_types=["final_exam", "coding"], concepts=["db.index", "db.transaction"],
          reason="存储、索引、查询执行与并发控制；原理课优先于二手总结。", verification="summary_only",
          source_type="official", segments=[{"label": "Query Execution", "at": "Lecture 12–14"}]),
        r(id="cur-db-algebra", pack="db", title="关系代数速查（维基百科）", url="https://en.wikipedia.org/wiki/Relational_algebra",
          provider="Wikipedia", media_type="docs", level="通用", task_types=["final_exam"],
          concepts=["db.relational"], reason="核对 π/σ/⋈/ρ 符号；考试定义仍以教材为准。",
          verification="summary_only", source_type="community_consensus", official=False),
        r(id="cur-os-ostep", pack="os", title="Operating Systems: Three Easy Pieces（免费全文）",
          url="https://pages.cs.wisc.edu/~remzi/OSTEP/", provider="UW-Madison", media_type="book",
          level="通用", task_types=["final_exam", "study_method"], concepts=["os.schedule", "os.vm", "os.concurrency"],
          reason="进程、调度、虚拟内存、并发与持久化讲得最透的免费教材。", verification="verified_original",
          source_type="official", quote="Operating Systems: Three Easy Pieces",
          segments=[{"label": "CPU 调度", "at": "Chapter 7"}, {"label": "页面置换", "at": "Chapter 21"}]),
        r(id="cur-os-mit", pack="os", title="MIT 6.1810 Operating System Engineering",
          url="https://pdos.csail.mit.edu/6.828/2023/schedule.html", provider="MIT PDOS",
          media_type="course", level="进阶", task_types=["coding", "final_exam"],
          concepts=["os.kernel", "os.vm"], reason="用 xv6 实现内核子系统，适合概念后的 lab。",
          verification="verified_original", source_type="official", quote="6.1810 Operating System Engineering"),
        r(id="cur-os-linux", pack="os", title="Linux 内核文档：调度与内存",
          url="https://docs.kernel.org/scheduler/index.html", provider="Linux Kernel Community",
          media_type="docs", level="进阶", task_types=["coding", "final_exam"],
          concepts=["os.schedule", "os.vm"], reason="CFS/EEVDF 与内存管理官方说明。",
          verification="summary_only", source_type="official"),
        r(id="cur-de-dw", pack="german", title="DW Learn German：分级课程与慢速新闻",
          url="https://learngerman.dw.com/en/overview", provider="Deutsche Welle", media_type="course",
          level="入门", task_types=["language_exam"], concepts=["german.listening", "german.article"],
          reason="免费分级课程，配真实语速音频；优先做精听。", verification="verified_original",
          source_type="official", quote="Learn German with free online courses",
          segments=[{"label": "A1 入门", "at": "Nicos Weg"}, {"label": "慢速新闻", "at": "Langsam gesprochene Nachrichten"}]),
        r(id="cur-de-goethe", pack="german", title="Goethe-Institut：歌德证书考试与模拟题",
          url="https://www.goethe.de/en/spr/kup/prf.html", provider="Goethe-Institut", media_type="practice",
          level="通用", task_types=["language_exam"], concepts=["german.case", "german.writing"],
          reason="官方考试机构；题型、评分与口语流程以此为准。", verification="summary_only", source_type="official"),
        r(id="cur-de-dwds", pack="german", title="DWDS 德语词典与语料库", url="https://www.dwds.de/",
          provider="Berlin-Brandenburg Academy", media_type="docs", level="进阶",
          task_types=["language_exam"], concepts=["german.case"], reason="查格、搭配与真实语料例句。",
          verification="summary_only", source_type="official"),
        r(id="cur-de-forvo", pack="german", title="Forvo 德语发音词典", url="https://forvo.com/languages/de/",
          provider="Forvo", media_type="audio", level="通用", task_types=["language_exam"],
          concepts=["german.pronunciation"], reason="真人录音核对长短元音；发音卡优先词典录音。",
          verification="summary_only", source_type="community_consensus", official=False),
        r(id="cur-de-anki", pack="german", title="Anki 社区德语牌组（需自行抽查）",
          url="https://ankiweb.net/shared/decks/german", provider="AnkiWeb 社区", media_type="practice",
          level="通用", task_types=["language_exam"], concepts=["german.vocab"],
          reason="可作间隔重复补充；内容与考试范围无法充分验证，使用前抽查。",
          verification="unverified", source_type="community_consensus", official=False),
        r(id="cur-en-ielts", pack="english", title="IELTS 官方考试格式与评分说明",
          url="https://ielts.org/take-a-test/test-types/ielts-academic-test", provider="IELTS",
          media_type="docs", level="通用", task_types=["language_exam"], concepts=["ielts.writing", "ielts.reading"],
          reason="听说读写时长、题型与 band descriptors 的官方入口；备考先对齐这里。",
          verification="verified_original", source_type="official", quote="IELTS Academic test"),
        r(id="cur-en-bc", pack="english", title="British Council 免费 IELTS 练习题",
          url="https://takeielts.britishcouncil.org/take-ielts/prepare/free-ielts-practice-tests",
          provider="British Council", media_type="practice", level="通用", task_types=["language_exam"],
          concepts=["ielts.reading", "ielts.listening"], reason="官方免费机考样题与听力音频；每周一次限时模考。",
          verification="verified_original", source_type="official", quote="Free IELTS practice tests"),
        r(id="cur-en-cam", pack="english", title="Cambridge English 备考资源",
          url="https://www.cambridgeenglish.org/exams-and-tests/ielts/", provider="Cambridge University Press & Assessment",
          media_type="course", level="通用", task_types=["language_exam"], concepts=["ielts.writing"],
          reason="官方出版社的题型说明与备考建议。", verification="summary_only", source_type="official"),
        r(id="cur-en-ted", pack="english", title="TED-Ed：学术听力与演讲结构",
          url="https://ed.ted.com/", provider="TED-Ed", media_type="video", level="进阶",
          task_types=["language_exam", "study_method"], concepts=["ielts.listening"],
          reason="短动画配字幕，练听力中的转折与例证结构；不能替代雅思题型训练。",
          verification="summary_only", source_type="community_consensus", official=False),
        r(id="cur-math-3b1b", pack="math", title="3Blue1Brown：微积分的本质",
          url="https://www.3blue1brown.com/topics/calculus", provider="3Blue1Brown", media_type="video",
          level="入门", task_types=["final_exam", "study_method"], concepts=["math.derivative", "math.integral"],
          reason="几何动画建立导数/积分直觉；看完必须回到纸笔推导。", verification="summary_only",
          source_type="community_consensus", official=False),
        r(id="cur-math-khan", pack="math", title="Khan Academy：统计与概率",
          url="https://www.khanacademy.org/math/statistics-probability", provider="Khan Academy",
          media_type="course", level="入门", task_types=["final_exam", "study_method"],
          concepts=["math.normal", "math.binomial"], reason="正态/二项分布分级练习，配合参数模拟器验证。",
          verification="summary_only", source_type="community_consensus", official=False),
        r(id="cur-linux-man", pack="linux", title="man7.org：Linux 手册页在线索引",
          url="https://man7.org/linux/man-pages/", provider="Michael Kerrisk", media_type="docs",
          level="通用", task_types=["coding", "final_exam"], concepts=["linux.shell", "linux.process"],
          reason="查命令选项与系统调用语义的第一手资料。", verification="verified_original",
          source_type="official", quote="Linux man pages online"),
        r(id="cur-linux-journey", pack="linux", title="Linux Journey：命令行分级练习",
          url="https://linuxjourney.com/", provider="Linux Journey", media_type="course", level="入门",
          task_types=["coding"], concepts=["linux.shell"], reason="短课+自测，建立命令地图。",
          verification="summary_only", source_type="community_consensus", official=False),
        r(id="cur-dip-opencv", pack="dip", title="OpenCV 官方教程：图像处理基础",
          url="https://docs.opencv.org/4.x/d2/d96/tutorial_py_table_of_contents_imgproc.html", provider="OpenCV",
          media_type="docs", level="通用", task_types=["coding", "final_exam"],
          concepts=["dip.filter", "dip.edge"], reason="滤波、边缘、形态学与直方图官方示例。",
          verification="verified_original", source_type="official", quote="Image Processing in OpenCV"),
        r(id="cur-dip-gonzalez", pack="dip", title="Digital Image Processing 配套资源",
          url="https://www.imageprocessingplace.com/", provider="Gonzalez & Woods", media_type="book",
          level="进阶", task_types=["final_exam"], concepts=["dip.filter"], reason="教材官方站点，含章节图与习题。",
          verification="summary_only", source_type="official"),
        r(id="cur-study-retrieval", pack="os", title="Retrieval Practice 研究综述",
          url="https://www.retrievalpractice.org/", provider="Retrieval Practice", media_type="paper",
          level="通用", task_types=["study_method"], concepts=["os.memory"], reason="主动回忆优于重复阅读的实证研究入口。",
          verification="summary_only", source_type="primary_post", official=False),
    ]


def _path(data: Data, pack: str) -> Path:
    return data.p("packs", pack, "curated.jsonl")


def _reject_path(data: Data, pack: str, record: dict) -> None:
    vals = [str(record.get("url") or record.get("local_path") or ""), str(record.get("uri") or "")]
    for raw in vals:
        if "holdout" in raw.replace("\\", "/").split("/"):
            raise LFError("策展资源不得引用 holdout/")
        if raw.startswith("/") or raw.startswith("~") or ".." in Path(raw).parts:
            raise LFError("策展资源只允许站内相对路径或 http(s) 链接，拒绝绝对路径/穿越")


def _canonical(record: dict) -> dict:
    out = dict(record)
    url = str(out.get("url") or out.get("raw_url") or "").strip()
    local = str(out.get("local_path") or "").strip()
    if url and not local:
        canon, domain = provenance.canonicalize_url(url)
        out["canonical_url"] = canon
        out["canonical_domain"] = domain
    elif local:
        out["canonical_url"] = ""
        out["canonical_domain"] = ""
    out["url"] = url
    out["local_path"] = local
    return out


def verify_resource(data: Data | None, record: dict, *, pack: str | None = None) -> dict:
    """核查一条资源；返回补全后的记录与拒绝/降级原因。绝不信任调用方自报的 verified 布尔。"""
    if not isinstance(record, dict):
        raise LFError("资源必须是 JSON 对象")
    _reject_secret(record)
    _reject_path(data, pack or str(record.get("pack") or ""), record)
    out = _canonical(record)
    pack = pack or str(out.get("pack") or "")
    reasons: list[str] = []
    claimed = str(out.get("verification") or "unverified")
    if claimed not in VERIFICATION:
        reasons.append("invalid_verification")
        claimed = "unverified"
    st = str(out.get("source_type") or "personal_note")
    if st not in SOURCE_TYPES:
        reasons.append("invalid_source_type")
        st = "personal_note"
    out["source_type"] = st
    out.setdefault("is_real_exam", False)
    out.setdefault("official", False)
    # Built-ins are loaded separately. Public records cannot confer trust on themselves.
    out.pop("curator_seed", None)
    generated = bool(out.get("ai_generated")) or any(
        str(record.get(key, "")).strip().lower().replace("-", "_") in {"ai", "ai_generated", "generated", "synthetic"}
        for key in ("kind", "source", "source_type", "origin", "media_type"))
    if generated:
        claimed = "unverified"
        out["source_type"] = st = "personal_note"
        out["ai_generated"] = True
        reasons.append("ai_generated")
    out["official"] = out["is_real_exam"] = False
    url = str(out.get("url") or "")
    local = str(out.get("local_path") or "")
    if not url and not local:
        raise LFError("资源必须有 http(s) url 或 packs/<pack>/sources/... 本地路径")
    if url and not provenance._valid_http_url(url):
        raise LFError("资源 url 必须是 http(s)")
    if local and not _LOCAL_RE.match(local):
        raise LFError("本地资源只允许 packs/<pack>/sources/ 或 sources/")
    verified = claimed == "verified_original"
    if verified:
        if _eff(out.get("verbatim_quote", "")) < 12:
            reasons.append("quote_too_short")
            verified = False
        if not _iso(out.get("retrieved_at", "")):
            reasons.append("invalid_retrieved_at")
            verified = False
        if local:
            try:
                path = data.p(*Path(local).parts) if data else None
                text = path.read_text(encoding="utf-8") if path and path.exists() else ""
            except (OSError, UnicodeDecodeError, AttributeError):
                text = ""
            if not text:
                reasons.append("local_source_unreadable")
                verified = False
            elif re.sub(r"\s+", " ", str(out.get("verbatim_quote"))).strip() not in re.sub(r"\s+", " ", text):
                reasons.append("quote_mismatch")
                verified = False
            else:
                out["content_sha256"] = _sha(text)
        elif url:
            # 当前离线引擎没有网络抓取能力：网络资源即使自报摘录也不能升级为“已核查原件”
            reasons.append("network_original_unverified_offline")
            verified = False
    if verified:
        out["verification"] = "verified_original"
    else:
        out["verification"] = "summary_only" if url or local else "unverified"
    if generated or claimed == "unverified":
        out["verification"] = "unverified"
    if st == "commercial":
        out["verification"] = "unverified"
        reasons.append("commercial_source")
    out["verification_reason"] = ";".join(reasons) if reasons else "evidence_checked"
    if "content_sha256" not in out:
        out["content_sha256"] = _sha(out.get("verbatim_quote", "")) if out.get("verbatim_quote") else ""
    return out


def register_resource(data: Data, pack: str, record: dict) -> dict:
    data.pack(pack)
    if not isinstance(record, dict):
        raise LFError("资源必须是 JSON 对象")
    for k in ("title", "provider", "reason", "media_type", "level"):
        if not str(record.get(k) or "").strip():
            raise LFError(f"资源缺少字段 {k}")
    if record["media_type"] not in MEDIA_TYPES:
        raise LFError(f"media_type 只能是 {sorted(MEDIA_TYPES)}")
    if record["level"] not in LEVELS:
        raise LFError(f"level 只能是 {sorted(LEVELS)}")
    if record.get("task_types") is not None and not isinstance(record["task_types"], list):
        raise LFError("task_types 必须是列表")
    rec = verify_resource(data, {**record, "pack": pack}, pack=pack)
    path = _path(data, pack)
    rec["id"] = f"cur-{uuid.uuid4().hex[:10]}"
    rec["created"] = stamp()
    append_jsonl(path, rec)
    events.publish(data.root, "curation", {"pack": pack, "resource_id": rec["id"],
                                           "verification": rec["verification"]})
    return rec


def _user_resources(data: Data, pack: str | None) -> list[dict]:
    packs = [pack] if pack else [p for p in data.packs() if _path(data, p).exists()]
    out = []
    for p in packs:
        try:
            out.extend(read_jsonl(_path(data, p)))
        except (OSError, LFError):
            continue
    return out


def _all_resources(data: Data, pack: str | None = None) -> list[dict]:
    builtins = [r for r in _builtin() if not pack or r["pack"] == pack]
    seen = {r["id"] for r in builtins}
    for row in _user_resources(data, pack):
        if row.get("id") not in seen:
            builtins.append(verify_resource(data, row, pack=pack))
            seen.add(row.get("id"))
    return builtins


def _source_rank(task_type: str, rec: dict) -> int:
    table = _TASK_RANK.get(task_type, _TASK_RANK["final_exam"])
    return table.get(str(rec.get("source_type") or "personal_note"), 4)


def search_resources(data: Data, *, pack: str | None = None, concept: str | None = None,
                     task_type: str = "final_exam", goal: str | None = None,
                     level: str | None = None, limit: int = 10) -> dict:
    if task_type not in TASK_TYPES:
        raise LFError(f"task_type 只能是 {TASK_TYPES}")
    if limit < 1 or limit > 50:
        raise LFError("limit 必须在 1..50")
    needle = (goal or "").strip().lower()
    rows = []
    for rec in _all_resources(data, pack):
        if level and rec.get("level") != level:
            continue
        concepts = [str(c) for c in rec.get("concepts", [])]
        if concept and not any(c == concept or c.startswith(concept + ".") for c in concepts):
            continue
        hay = f"{rec.get('title', '')} {rec.get('reason', '')} {rec.get('provider', '')} {' '.join(concepts)}".lower()
        if needle and needle not in hay:
            continue
        score = VER_RANK.get(str(rec.get("verification")), 1) * 100 + _source_rank(task_type, rec)
        if concept and any(c == concept for c in concepts):
            score += 15
        if rec.get("source_type") == "commercial":
            score -= 35
        rec = dict(rec)
        rec["priority_score"] = score
        rec["why"] = (f"核查状态：{rec.get('verification')}；来源类型：{rec.get('source_type')}；"
                      f"按 {task_type} 任务优先级排序，播放量/热度不参与加分。")
        rows.append(rec)
    rows.sort(key=lambda r: (-r["priority_score"], str(r.get("id"))))
    return {"pack": pack, "task_type": task_type, "concept": concept, "goal": goal,
            "count": len(rows[:limit]), "total": len(rows), "items": rows[:limit],
            "policy": "verified_original > summary_only > unverified；官方/原论文优先，商业软文降权，holdout 零读取"}


def recommend_resources(data: Data, **kwargs) -> dict:
    r = search_resources(data, **kwargs)
    r["recommendation"] = [
        {"id": x["id"], "title": x["title"], "url": x.get("url"), "reason": x["reason"],
         "verification": x["verification"], "segments": x.get("segments", []),
         "priority": x["priority_score"]}
        for x in r["items"]
    ]
    return r


def audit_curation(data: Data, pack: str | None = None) -> dict:
    rows = _all_resources(data, pack)
    counts = {k: 0 for k in VERIFICATION}
    for r in rows:
        v = r.get("verification")
        if v in counts:
            counts[v] += 1
    return {"pack": pack, "total": len(rows), "by_verification": counts,
            "unverified": [r["id"] for r in rows if r.get("verification") == "unverified"],
            "policy": "三级核查状态由 verify_resource 计算，用户不可伪标"}
