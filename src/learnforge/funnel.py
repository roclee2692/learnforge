"""Human Skill 前置漏斗：任意学科大纲一键导入 + 多模态资料宽收集 → 漏斗压缩筛选（v1.1）。

解决两个真实学习痛点：
1. 面对任意新课（CV / DIP / Linux / 英语 / 德语等），3 秒从 Markdown 大纲生成带
   [core / exam_only / lookup] 价值分层的学科包，无需手写 YAML。
2. 先广泛收集多模态前人经验与资源（视频/播客/音频/Anki/论文/仓库/帖子，stage="raw"），
   再按证据等级、去重聚类与实用性压缩降噪（stage="distilled"），输出精选路线、避坑清单与视听播放列表。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import human_skill, model, yamlcompat as yaml
from .store import Data, LFError, _guard, stamp

_TIER_WEIGHT = {"core": 3.0, "exam_only": 1.5, "lookup": 0.0}


def _slug(text: str, prefix: str, idx: int) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    if not s:
        h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]
        return f"{prefix}_{idx}_{h}"
    return s[:28]


def _norm_title(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(s).lower())


# ---------------------------------------------------------------- 1. 任意学科大纲一键导入

def parse_syllabus_markdown(pack: str, text: str) -> dict:
    """解析 Markdown 大纲为 chapters + blueprint weights。

    支持语法：
      # 或 ## 章节名
      - 知识点名称 [core|exam_only|lookup] (prereq: id1, id2) :: 可选速查备注
    """
    chapters: list[dict] = []
    cur_ch: dict | None = None
    seen_ids: set[str] = set()
    weights: dict[str, float] = {}
    name_to_id: dict[str, str] = {}
    raw_prereqs: list[tuple[dict, list[str]]] = []

    def ensure_ch(title: str):
        nonlocal cur_ch
        ch_id = f"{pack}.ch{len(chapters) + 1}"
        cur_ch = {"id": ch_id, "name": title.strip(), "concepts": []}
        chapters.append(cur_ch)

    for line in text.splitlines():
        ln = line.strip()
        if not ln:
            continue
        hm = re.match(r"^#{1,3}\s+(.+)$", ln)
        if hm:
            ensure_ch(hm.group(1))
            continue
        im = re.match(r"^(?:[-*]|\d+\.)\s+(.+)$", ln)
        if not im:
            continue
        if cur_ch is None:
            ensure_ch("核心主题")
        body = im.group(1).strip()

        # 提取速查备注 :: ...
        lookup_note = ""
        if "::" in body:
            body, lookup_note = [x.strip() for x in body.split("::", 1)]

        # 提取价值分层 [core] / [exam_only] / [lookup]（支持中文别名）
        tier = "core"
        tm = re.search(r"\[(core|exam_only|lookup|核心|主干|应试|速通|现查|索引)\]", body, re.I)
        if tm:
            raw_t = tm.group(1).lower()
            tier = {
                "core": "core", "核心": "core", "主干": "core",
                "exam_only": "exam_only", "应试": "exam_only", "速通": "exam_only",
                "lookup": "lookup", "现查": "lookup", "索引": "lookup",
            }[raw_t]
            body = (body[:tm.start()] + body[tm.end():]).strip()

        # 提取前置依赖 (prereq: a, b) 或 （前置：a, b）
        prereqs: list[str] = []
        pm = re.search(r"[\(（]\s*(?:prereq|前置)\s*[:：]\s*([^\)）]+)[\)）]", body, re.I)
        if pm:
            prereqs = [x.strip() for x in re.split(r"[,，、]+", pm.group(1)) if x.strip()]
            body = (body[:pm.start()] + body[pm.end():]).strip()

        # 提取显式 ID（如 `dip.filter`）
        explicit_id = None
        idm = re.search(r"`([a-zA-Z0-9_.-]+)`", body)
        if idm:
            explicit_id = idm.group(1)
            body = (body[:idm.start()] + body[idm.end():]).strip(" -—:：")

        cname = body.strip()
        if not cname:
            continue
        cid = explicit_id or f"{pack}.{_slug(cname, 'c', len(seen_ids) + 1)}"
        if cid in seen_ids:
            cid = f"{cid}_{len(seen_ids) + 1}"
        seen_ids.add(cid)
        name_to_id[cname] = cid
        cobj = {"id": cid, "name": cname, "prereq": [], "tier": tier}
        if lookup_note:
            cobj["lookup_note"] = lookup_note
        cur_ch["concepts"].append(cobj)
        weights[cid] = _TIER_WEIGHT[tier]
        if prereqs:
            raw_prereqs.append((cobj, prereqs))

    # 解析前置引用（支持填 ID 或填前面出现过的知识点中文名）
    for cobj, plist in raw_prereqs:
        resolved = []
        for p in plist:
            pid = p if p in seen_ids else name_to_id.get(p)
            if pid and pid != cobj["id"] and pid not in resolved:
                resolved.append(pid)
        cobj["prereq"] = resolved

    chapters = [ch for ch in chapters if ch["concepts"]]
    return {"chapters": chapters, "weights": weights}


def import_syllabus(
    data: Data,
    pack: str,
    text_or_path: str | Path,
    *,
    name: str | None = None,
    domain: str = "general",
    dry_run: bool = False,
) -> dict:
    """从 Markdown 文本或大纲文件一键创建/更新学科包（带 core/exam_only/lookup 分层）。"""
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", pack or ""):
        raise LFError(f"学科包 ID 非法：{pack!r}（仅允许字母/数字/下划线/短横线）")
    if domain not in ("general", "exam", "growth"):
        raise LFError("domain 只能是 general / exam / growth")
    raw_text = str(text_or_path)
    p_cand = Path(raw_text).expanduser()
    if "\n" not in raw_text and len(raw_text) < 512 and p_cand.exists() and p_cand.is_file():
        _guard(p_cand, root=data.root)
        raw_text = p_cand.read_text(encoding="utf-8")

    parsed = parse_syllabus_markdown(pack, raw_text)
    if not parsed["chapters"]:
        raise LFError("未从大纲中解析出任何知识点（请用 `- 知识点名 [core|exam_only|lookup]` 列表格式）")

    tier_counts = {"core": 0, "exam_only": 0, "lookup": 0}
    total_concepts = 0
    for ch in parsed["chapters"]:
        for c in ch["concepts"]:
            tier_counts[c["tier"]] += 1
            total_concepts += 1

    if not dry_run:
        pdir = data.p("packs", pack)
        pdir.mkdir(parents=True, exist_ok=True)
        pack_yaml = pdir / "pack.yaml"
        if pack_yaml.exists():
            info = yaml.safe_load(pack_yaml.read_text(encoding="utf-8")) or {}
        else:
            info = {}
        info["name"] = name or info.get("name") or pack
        info["domain"] = domain
        info.setdefault("mode", "exam" if domain == "exam" else "growth")
        pack_yaml.write_text(yaml.safe_dump(info, allow_unicode=True, sort_keys=False), encoding="utf-8")

        (pdir / "map.yaml").write_text(
            yaml.safe_dump({"chapters": parsed["chapters"]}, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        (pdir / "blueprint.yaml").write_text(
            yaml.safe_dump({"source": "syllabus", "weights": parsed["weights"], "types": {}},
                           allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        src_md = pdir / "sources.md"
        if not src_md.exists():
            src_md.write_text(
                f"# {info['name']} 资料与经验索引\n\n"
                "- 使用 `lf gather` 广泛收集多模态资料，使用 `lf distill --promote` 压缩提纯。\n",
                encoding="utf-8",
            )

    return {
        "pack": pack,
        "name": name or pack,
        "domain": domain,
        "dry_run": dry_run,
        "chapters": len(parsed["chapters"]),
        "concepts": total_concepts,
        "tier_counts": tier_counts,
        "map_preview": parsed["chapters"],
    }


# ---------------------------------------------------------------- 2. 多模态宽收集与漏斗压缩

def gather_resource(data: Data, pack: str, item: dict) -> dict:
    """宽收集入口：快速录入视频/音频/播客/Anki/论文/仓库/经验帖（默认 stage="raw"），自动按 URI/标题去重。"""
    data.pack(pack)
    if not isinstance(item, dict):
        raise LFError("收集条目必须是 JSON 对象")
    rec = {
        "kind": item.get("kind", "resource"),
        "title": str(item.get("title", "")).strip(),
        "summary": str(item.get("summary", "")).strip(),
        "source": str(item.get("source") or item.get("uri") or "待核实来源").strip(),
        "evidence_level": item.get("evidence_level", "medium"),
        "applicability": str(item.get("applicability", f"{pack} 广泛收集")).strip(),
        "concepts": item.get("concepts", []),
        "media_type": item.get("media_type", "text"),
        "uri": str(item.get("uri", "")).strip(),
        "stage": item.get("stage", "raw"),
        "tags": item.get("tags", []),
        "source_type": item.get("source_type", "personal_note"),
        "raw_url": str(item.get("raw_url") or item.get("uri") or "").strip(),
        "verbatim_quote": str(item.get("verbatim_quote", "")).strip(),
        "retrieved_at": str(item.get("retrieved_at", "")).strip(),
        "verified_original": item.get("verified_original") is True,
        "applicability_conditions": item.get("applicability_conditions", []),
        "counter_evidence": item.get("counter_evidence", []),
    }
    # 去重：同 pack 下相同 URI（非空）或相同归一化标题不重复写入
    existing = human_skill.experiences(data, pack)
    norm_t = _norm_title(rec["title"])
    for e in existing:
        if rec["uri"] and e.get("uri") and rec["uri"] == e.get("uri"):
            return {"duplicate": True, "existing_id": e["id"], "entry": e}
        if norm_t and _norm_title(e.get("title", "")) == norm_t and e.get("kind") == rec["kind"]:
            return {"duplicate": True, "existing_id": e["id"], "entry": e}
    saved = human_skill.add_experience(data, pack, rec)
    return {"duplicate": False, "entry": saved}


def distill_funnel(
    data: Data,
    pack: str,
    *,
    min_evidence: str = "medium",
    promote: bool = False,
) -> dict:
    """漏斗压缩筛选：把广泛收集池中的多模态资源与前人经验压缩为高信噪比精华。

    返回：
    - keep_core: 筛选保留的高/中证据核心方法、洞见与精选资源
    - pitfalls: 单独提取的必看避坑教训
    - multimodal_playlist: 精选视听/多模态学习资料队列（video/audio/podcast/anki/interactive/slides/repo/paper）
    - dropped_noise: 低于阈值或归档的噪音条目
    - compression_ratio: 压缩率（被过滤淘汰比例）
    """
    data.pack(pack)
    if min_evidence not in human_skill.EVIDENCE_RANK:
        raise LFError(f"min_evidence 只能是 {sorted(human_skill.EVIDENCE_LEVELS)}")
    threshold = human_skill.EVIDENCE_RANK[min_evidence]
    all_items = human_skill.experiences(data, pack)

    # 去重聚类（同一归一化标题合并，保留最高证据等级）
    deduped: dict[str, dict] = {}
    merged_dups = 0
    for e in all_items:
        key = _norm_title(e.get("title", "")) or e.get("id", "")
        prev = deduped.get(key)
        if prev is None:
            deduped[key] = e
        else:
            merged_dups += 1
            if human_skill.EVIDENCE_RANK.get(e.get("evidence_level", "low"), 0) > human_skill.EVIDENCE_RANK.get(prev.get("evidence_level", "low"), 0):
                deduped[key] = e

    keep_core: list[dict] = []
    pitfalls: list[dict] = []
    multimodal_playlist: list[dict] = []
    dropped_noise: list[dict] = []
    promoted_ids: list[str] = []

    for e in sorted(
        deduped.values(),
        key=lambda x: (-human_skill.EVIDENCE_RANK.get(x.get("evidence_level", "low"), 0), x.get("id", "")),
    ):
        rank = human_skill.EVIDENCE_RANK.get(e.get("evidence_level", "low"), 0)
        stage = e.get("stage", "distilled")
        if stage == "archived" or rank < threshold:
            dropped_noise.append({
                "id": e["id"], "title": e["title"], "evidence_level": e["evidence_level"],
                "media_type": e.get("media_type", "text"),
                "reason": "已归档" if stage == "archived" else f"证据等级 {e['evidence_level']} 低于阈值 {min_evidence}",
            })
            continue
        card = {
            "id": e["id"], "kind": e["kind"], "title": e["title"], "summary": e["summary"],
            "source": e["source"], "evidence_level": e["evidence_level"],
            "media_type": e.get("media_type", "text"), "uri": e.get("uri", ""),
            "stage": "distilled" if (promote and stage == "raw") else stage,
            "concepts": e.get("concepts", []), "tags": e.get("tags", []),
        }
        if e["kind"] == "pitfall":
            pitfalls.append(card)
        else:
            keep_core.append(card)
        if card["media_type"] != "text":
            multimodal_playlist.append(card)
        if promote and stage == "raw":
            promoted_ids.append(e["id"])

    if promote and promoted_ids:
        exp_path = data.p("packs", pack, "experiences.jsonl")
        promoted_set = set(promoted_ids)
        updated_lines = []
        for e in all_items:
            row = dict(e)
            if row.get("id") in promoted_set:
                row["stage"] = "distilled"
                row["distilled_at"] = stamp()
            updated_lines.append(json.dumps(row, ensure_ascii=False))
        exp_path.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")

    total = len(all_items)
    kept = len(keep_core) + len(pitfalls)
    ratio = round(1.0 - (kept / total), 4) if total else 0.0
    from . import provenance
    audit = provenance.audit_pack_provenance(data, pack)
    return {
        "pack": pack,
        "min_evidence": min_evidence,
        "total_collected": total,
        "merged_duplicates": merged_dups,
        "kept_count": kept,
        "dropped_count": len(dropped_noise),
        "compression_ratio": ratio,
        "promoted_ids": promoted_ids,
        "keep_core": keep_core,
        "pitfalls": pitfalls,
        "multimodal_playlist": multimodal_playlist,
        "dropped_noise": dropped_noise,
        "conflicts": audit["conflict_groups"],
        "audit_summary": provenance.audit_summary(audit),
    }
