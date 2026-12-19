"""Human Skill 实证效用建模与通用学习规划（v0.3）。

红线：本模块只读写学科包经验/技能文件（packs/<pack>/experiences.jsonl、packs/<pack>/skills/）
与 learner/teaching-notes.md；绝不触碰 holdout/、model.CAUSES 固定错因词表、判分标准或题目难度。

效用公式（确定性，见 docs/ALGORITHM_SPEC.md）：
  utility = 0.4·accuracy + 0.2·min(retention_days/30, 1) + 0.2·transfer_ok + 0.2·min(30/duration_min, 1)
  技能综合效用 = 最近 5 次 outcome 效用的均值；>=0.7 active，>=0.4 needs_revision，否则 deprecated。
"""
from __future__ import annotations

import json
import re

from . import events, model, provenance
from .store import Data, LFError, append_jsonl, read_jsonl, stamp

KINDS = {"resource", "method", "tip", "pitfall", "insight"}
EVIDENCE_LEVELS = {"high", "medium", "low", "anecdotal"}
EVIDENCE_RANK = {"high": 3, "medium": 2, "low": 1, "anecdotal": 0}
MEDIA_TYPES = {"text", "video", "audio", "podcast", "anki", "repo", "paper", "interactive", "slides"}
STAGES = {"raw", "distilled", "verified", "archived"}
UTILITY_WEIGHTS = {"accuracy": 0.4, "retention": 0.2, "transfer": 0.2, "efficiency": 0.2}
RECENT_OUTCOMES = 5


def _pack_dir(data: Data, pack: str):
    if pack not in data.packs():
        raise LFError(f"没有学科包 {pack}；先 lf init {pack} --name <名称> --domain <general|exam|growth>")
    return data.p("packs", pack)


def _exp_path(data: Data, pack: str):
    return data.p("packs", pack, "experiences.jsonl")


def experiences(data: Data, pack: str) -> list:
    return read_jsonl(_exp_path(data, pack))


# ---------------------------------------------------------------- 经验条目

def add_experience(data: Data, pack: str, entry: dict) -> dict:
    """校验并追加一条前人经验/资源/方法/技巧/教训到 packs/<pack>/experiences.jsonl。"""
    _pack_dir(data, pack)
    if not isinstance(entry, dict):
        raise LFError("经验条目必须是 JSON 对象")
    if entry.get("kind") not in KINDS:
        raise LFError(f"kind 只能是 {sorted(KINDS)}，收到 {entry.get('kind')!r}")
    if entry.get("evidence_level") not in EVIDENCE_LEVELS:
        raise LFError(f"evidence_level 只能是 {sorted(EVIDENCE_LEVELS)}，收到 {entry.get('evidence_level')!r}")
    for k in ("title", "summary", "source", "applicability"):
        if not entry.get(k) or not str(entry[k]).strip():
            raise LFError(f"经验条目缺少字段 {k}（或为空）")
    concepts = entry.get("concepts", [])
    if not isinstance(concepts, list):
        raise LFError("concepts 必须是知识点 ID 列表（可为空，表示通用经验）")
    known = {c["id"] for c in data.concept_map(pack)}
    unknown = [c for c in concepts if c not in known]
    if unknown:
        raise LFError(f"知识点不在能力地图里：{unknown}")
    media_type = entry.get("media_type", "text")
    if media_type not in MEDIA_TYPES:
        raise LFError(f"media_type 只能是 {sorted(MEDIA_TYPES)}，收到 {media_type!r}")
    stage = entry.get("stage", "distilled")
    if stage not in STAGES:
        raise LFError(f"stage 只能是 {sorted(STAGES)}，收到 {stage!r}")
    tags = entry.get("tags", [])
    if not isinstance(tags, list):
        raise LFError("tags 必须是字符串列表")
    # 来源硬审计：商业/软文/伪核验在落账前强制降级，并补齐审计字段
    rec = provenance.enforce_evidence_policy(entry, data_root=data.root, pack=pack)
    rec["media_type"] = media_type
    rec["stage"] = stage
    rec["tags"] = [str(t).strip() for t in tags if str(t).strip()]
    if "uri" in rec and rec["uri"] is not None:
        rec["uri"] = str(rec["uri"]).strip()
    existing = experiences(data, pack)
    nums = [int(e["id"][4:]) for e in existing if str(e.get("id", "")).startswith("exp-")
            and e["id"][4:].isdigit()]
    rec["id"] = f"exp-{max(nums, default=0) + 1:04d}"
    rec["created"] = stamp()
    append_jsonl(_exp_path(data, pack), rec)
    return rec


def set_concept_tier(data: Data, pack: str, concept_id: str, tier: str, *, lookup_note: str | None = None) -> dict:
    """设置知识点的长期价值分层：core（核心主干）/ exam_only（应试速通）/ lookup（现查索引）。"""
    _pack_dir(data, pack)
    if tier not in model.TIERS:
        raise LFError(f"tier 只能是 {list(model.TIERS)}，收到 {tier!r}")
    from . import yamlcompat as yaml
    mp = data.p("packs", pack, "map.yaml")
    doc = yaml.safe_load(mp.read_text(encoding="utf-8")) or {}
    found = None
    for ch in doc.get("chapters", []):
        for c in ch.get("concepts", []):
            if c.get("id") == concept_id:
                c["tier"] = tier
                if lookup_note is not None:
                    c["lookup_note"] = lookup_note
                found = c
                break
        if found:
            break
    if not found:
        raise LFError(f"{pack} 能力地图里没有知识点 {concept_id}")
    mp.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return {"pack": pack, "concept": concept_id, "tier": tier, "tier_name": model.TIER_NAMES[tier],
            "lookup_note": found.get("lookup_note", "")}


# ---------------------------------------------------------------- 技能卡封装与版本

def _skill_path(data: Data, pack: str, skill_id: str):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", skill_id or ""):
        raise LFError(f"技能 ID 非法：{skill_id!r}")
    return data.p("packs", pack, "skills", f"{skill_id}.json")


def _load_skill(data: Data, pack: str, skill_id: str) -> dict:
    path = _skill_path(data, pack, skill_id)
    if not path.exists():
        raise LFError(f"{pack} 没有技能 {skill_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def _save_skill(data: Data, pack: str, skill: dict) -> None:
    path = _skill_path(data, pack, skill["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(skill, ensure_ascii=False, indent=1), encoding="utf-8")


def _select_experiences(data: Data, pack: str, skill: dict) -> list:
    pool = experiences(data, pack)
    by_id = {e["id"]: e for e in pool}
    explicit_ids = skill.get("experience_ids") or skill.get("evidence_refs")
    if explicit_ids:
        missing = [i for i in explicit_ids if i not in by_id]
        if missing:
            raise LFError(f"经验条目不存在：{missing}")
        chosen = [by_id[i] for i in explicit_ids]
    else:
        min_rank = EVIDENCE_RANK.get(skill.get("min_evidence", "medium"), 2)
        cs = set(skill.get("concepts", []))
        chosen = [e for e in pool if EVIDENCE_RANK[e["evidence_level"]] >= min_rank
                  and (not cs or not e.get("concepts") or cs & set(e["concepts"]))]
    if not chosen:
        raise LFError("没有符合条件的经验可封装（提高证据等级或放宽 concepts 筛选）")
    return chosen


def compile_skill(data: Data, pack: str, skill: dict) -> dict:
    """把经证据筛选的经验封装为带递增版本号的技能卡；保留全部历史版本。"""
    _pack_dir(data, pack)
    if not isinstance(skill, dict):
        raise LFError("技能卡必须是 JSON 对象")
    title = (skill.get("title") or skill.get("name") or "").strip()
    if not title:
        raise LFError("技能卡需要 title 或 name")
    chosen = _select_experiences(data, pack, skill)
    skill_id = skill.get("id") or re.sub(r"[^A-Za-z0-9_.-]+", "-", title.lower()).strip("-")
    if not skill_id:  # 纯中文标题等无法生成 ASCII slug 时按序号编号
        skill_id = f"skill-{len(skills(data, pack)) + 1:04d}"
    path = _skill_path(data, pack, skill_id)
    card = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "id": skill_id, "status": "active", "utility_score": None, "versions": [], "outcomes": []}
    version = max((v["version"] for v in card["versions"]), default=0) + 1
    exp_ids = [e["id"] for e in chosen]
    card["versions"].append({
        "version": version, "created": stamp(), "title": title, "name": title,
        "steps": skill.get("steps", []), "concepts": skill.get("concepts", []),
        "limits": skill.get("limits", ""),
        "experience_ids": exp_ids, "evidence_refs": exp_ids,
        "evidence": {e["id"]: e["evidence_level"] for e in chosen}})
    card["current_version"] = version
    card["title"] = title
    card["name"] = title
    card["limits"] = skill.get("limits", "")
    card["status"] = "active"
    _save_skill(data, pack, card)
    return {"id": skill_id, "skill_id": skill_id, "name": title, "title": title,
            "version": version, "path": str(path),
            "experience_ids": exp_ids, "evidence_refs": exp_ids,
            "limits": card["limits"], "status": card["status"]}


def skills(data: Data, pack: str) -> list:
    d = data.p("packs", pack, "skills")
    out = []
    if d.exists():
        for f in sorted(d.glob("*.json")):
            out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


# ---------------------------------------------------------------- 实证效用

def _outcome_utility(outcome: dict) -> float:
    acc = outcome["accuracy"]
    ret = min(outcome["retention_days"] / 30.0, 1.0)
    transfer = 1.0 if outcome["transfer_ok"] else 0.0
    eff = min(30.0 / outcome["duration_min"], 1.0)
    w = UTILITY_WEIGHTS
    return round(w["accuracy"] * acc + w["retention"] * ret + w["transfer"] * transfer + w["efficiency"] * eff, 4)


def record_skill_outcome(data: Data, pack: str, skill_id: str, outcome: dict) -> dict:
    """基于真实训练指标计算确定性效用分并驱动技能状态演进。只写技能卡与教学笔记。"""
    _pack_dir(data, pack)
    card = _load_skill(data, pack, skill_id)
    if not isinstance(outcome, dict):
        raise LFError("outcome 必须是 JSON 对象")
    acc = outcome.get("accuracy")
    if not isinstance(acc, (int, float)) or isinstance(acc, bool) or not 0 <= acc <= 1:
        raise LFError("accuracy 必须是 0~1 的数值")
    dur = outcome.get("duration_min")
    if not isinstance(dur, (int, float)) or isinstance(dur, bool) or dur <= 0:
        raise LFError("duration_min 必须是正数")
    ret = outcome.get("retention_days")
    if not isinstance(ret, (int, float)) or isinstance(ret, bool) or ret < 0:
        raise LFError("retention_days 必须是非负数")
    if not isinstance(outcome.get("transfer_ok"), bool):
        raise LFError("transfer_ok 必须是布尔值（能否迁移到新题/新场景）")
    u = _outcome_utility(outcome)
    rec = {"t": stamp(), "version": card["current_version"], "accuracy": acc, "duration_min": dur,
           "retention_days": ret, "transfer_ok": outcome["transfer_ok"],
           "cost_note": str(outcome.get("cost_note", "")), "utility_score": u}
    card["outcomes"].append(rec)
    recent = card["outcomes"][-RECENT_OUTCOMES:]
    agg = round(sum(o["utility_score"] for o in recent) / len(recent), 4)
    old_status = card["status"]
    card["utility_score"] = agg
    card["status"] = "active" if agg >= 0.7 else "needs_revision" if agg >= 0.4 else "deprecated"
    _save_skill(data, pack, card)
    if card["status"] != old_status:
        notes = data.p("learner", "teaching-notes.md")
        notes.parent.mkdir(parents=True, exist_ok=True)
        with notes.open("a", encoding="utf-8") as f:
            f.write(f"\n- [{stamp()}] 技能 {pack}/{skill_id} 状态 {old_status} → {card['status']}"
                    f"（综合效用 {agg}，最近 {len(recent)} 次实测）\n")
    return {"skill_id": skill_id, "utility_score": agg, "outcome_utility": u,
            "status": card["status"], "outcomes": len(card["outcomes"])}


def rollback_skill(data: Data, pack: str, skill_id: str, version: int) -> dict:
    """无损回滚到指定历史版本：把该版本内容复制为新版本追加，不删任何历史。"""
    _pack_dir(data, pack)
    card = _load_skill(data, pack, skill_id)
    target = next((v for v in card["versions"] if v["version"] == version), None)
    if target is None:
        raise LFError(f"技能 {skill_id} 没有版本 {version}（现有：{[v['version'] for v in card['versions']]}）")
    new_version = max(v["version"] for v in card["versions"]) + 1
    restored = dict(target)
    restored.update({"version": new_version, "created": stamp(), "rolled_back_from": version})
    card["versions"].append(restored)
    card["current_version"] = new_version
    card["title"] = restored.get("title") or restored.get("name", "")
    card["name"] = card["title"]
    card["status"] = "active"
    _save_skill(data, pack, card)
    return {"skill_id": skill_id, "id": skill_id, "version": new_version,
            "restored_version": version, "rolled_back_from": version,
            "history_versions": [v["version"] for v in card["versions"]]}


# ---------------------------------------------------------------- 学习规划

def _topo_order(cmap: list) -> list:
    """知识点前置 DAG 的 Kahn 拓扑排序（平局按 ID 字典序）；有环时剩余节点按 ID 追加。"""
    ids = {c["id"] for c in cmap}
    prereq = {c["id"]: [p for p in c["prereq"] if p in ids] for c in cmap}
    indeg = {c: len(prereq[c]) for c in prereq}
    ready = sorted(c for c in indeg if indeg[c] == 0)
    order = []
    while ready:
        c = ready.pop(0)
        order.append(c)
        for other in sorted(prereq):
            if c in prereq[other]:
                indeg[other] -= 1
                if indeg[other] == 0:
                    ready.append(other)
                    ready.sort()
    order += sorted(c for c in indeg if c not in order)
    return order


def build_study_plan(data: Data, pack: str, *, minutes: int = 60) -> dict:
    """融合 FSRS-4.5 保持率、前置 DAG、错因严重度、前人经验与个人技能效用的预算内规划。"""
    _pack_dir(data, pack)
    if not isinstance(minutes, int) or minutes <= 0:
        raise LFError("minutes 必须是正整数")
    m = model.mastery(data)
    cmap = data.concept_map(pack)
    by_id = {c["id"]: c for c in cmap}
    order = _topo_order(cmap)

    def sev(cid: str) -> float:
        st = m.get(cid, {})
        return min(sum(model.CAUSES.get(k, 0.5) * n for k, n in st.get("open_errors", {}).items()), 2.0)

    def mastered(cid: str) -> bool:
        return m.get(cid, {}).get("status") in ("ok", "solid")

    # 复习任务：已学知识点（排除 lookup 现查索引）按 权重×(1-R) + 错因严重度 排序
    lookup_cards = [
        {"concept": c["id"], "name": c["name"], "chapter": c["chapter_name"], "note": c.get("lookup_note", "")}
        for c in cmap if c.get("tier") == "lookup"
    ]
    review = []
    for cid in order:
        st = m.get(cid, {})
        if st.get("status") == "unseen" or cid not in by_id or by_id[cid].get("tier") == "lookup":
            continue
        r = st.get("r_now", 1.0)
        pri = by_id[cid]["weight"] * (1 - r) + 0.15 * sev(cid) + (0.3 if st["status"] == "weak" else 0)
        cost = min(10 + 5 * sum(st.get("open_errors", {}).values()), 25)
        review.append({"concept": cid, "name": by_id[cid]["name"], "tier": by_id[cid].get("tier", "core"),
                       "kind": "fix" if st.get("open_errors") else "review",
                       "r_now": r, "priority": round(pri, 4), "minutes": cost,
                       "reason": f"记忆保持率 {r:.0%}，状态 {model.STATUS_NAMES[st['status']]}"
                                 + (f"，未订正错因严重度 {sev(cid):.2f}" if st.get("open_errors") else "")})
    review.sort(key=lambda x: (-x["priority"], x["concept"]))

    # 新学任务：按拓扑序（排除 lookup 现查索引）；前置未掌握时先安排前置
    actions = []
    for cid in order:
        st = m.get(cid, {})
        if st.get("status") != "unseen" or cid not in by_id or by_id[cid].get("tier") == "lookup":
            continue
        blocked = [p for p in by_id[cid]["prereq"] if p in by_id and not mastered(p)]
        actions.append({"concept": cid, "name": by_id[cid]["name"], "tier": by_id[cid].get("tier", "core"),
                        "kind": "learn", "minutes": 25, "prereq_first": blocked,
                        "priority": round(by_id[cid]["weight"] * (0.5 if blocked else 1.0), 4),
                        "reason": ("前置未掌握，先补前置：" + ", ".join(blocked)) if blocked
                                  else f"未学，权重 {by_id[cid]['weight']:.0%}（{model.TIER_NAMES.get(by_id[cid].get('tier', 'core'), '核心主干')}）"})

    # 预算内贪心：先按优先级排复习/订正，再按拓扑序补新学（前置未掌握且不排在前面时跳过）
    plan_review, plan_actions, used = [], [], 0
    for it in sorted(review, key=lambda x: (-x["priority"], x["concept"])):
        if used + it["minutes"] > minutes and plan_review:
            continue
        plan_review.append(it)
        used += it["minutes"]
        if used >= minutes:
            break
    planned_ids = {it["concept"] for it in plan_actions}
    for it in actions:  # actions 已按拓扑序生成
        if used >= minutes:
            break
        if any(p not in planned_ids and not mastered(p) for p in it["prereq_first"]):
            continue  # 前置没排进计划，本知识点也不排（拓扑序保证前置先被考虑）
        if used + it["minutes"] > minutes:
            continue
        plan_actions.append(it)
        planned_ids.add(it["concept"])
        used += it["minutes"]
    if not plan_review and not plan_actions:  # 预算再小也给一个最值得做的任务
        first = sorted(review, key=lambda x: (-x["priority"], x["concept"]))[:1] or actions[:1]
        if first:
            it = first[0]
            (plan_review if it["kind"] in ("review", "fix") else plan_actions).append(it)
            used = it["minutes"]
    # 新学科尚无复习记录时，review_tasks 同步呈现按前置 DAG 排好的首批学习任务，便于单列表消费
    effective_review = plan_review if plan_review else list(plan_actions)

    weak = {cid for cid in by_id if m.get(cid, {}).get("status") in ("weak", "shaky")
            or m.get(cid, {}).get("open_errors")}
    exps = [e for e in experiences(data, pack) if EVIDENCE_RANK[e["evidence_level"]] >= 2]
    exps.sort(key=lambda e: (-EVIDENCE_RANK[e["evidence_level"]],
                             0 if set(e.get("concepts", [])) & weak else 1, e["id"]))
    prior = [{"id": e["id"], "kind": e["kind"], "title": e["title"], "summary": e["summary"],
              "evidence_level": e["evidence_level"], "applicability": e["applicability"],
              "concepts": e.get("concepts", [])} for e in exps[:5]]
    rec_skills = [s for s in skills(data, pack) if s["status"] == "active"]
    rec_skills.sort(key=lambda s: (-(s.get("utility_score") or 0), s["id"]))
    recommended = [{"skill_id": s["id"], "title": s["title"], "name": s.get("name", s["title"]),
                    "version": s["current_version"], "utility_score": s.get("utility_score"),
                    "concepts": s["versions"][-1].get("concepts", [])} for s in rec_skills[:3]]
    bottlenecks = [{"concept": cid, "name": by_id[cid]["name"],
                    "status": m[cid]["status"], "open_errors": m[cid].get("open_errors", {}),
                    "severity": round(sev(cid), 2)}
                   for cid in sorted(weak, key=lambda c: (-sev(c), c)) if m.get(cid, {}).get("status") != "unseen"]
    return {"pack": pack, "minutes": minutes, "planned_minutes": used,
            "prior_experiences": prior, "bottlenecks": bottlenecks,
            "recommended_skills": recommended, "review_tasks": effective_review,
            "next_actions": plan_actions, "lookup_cards": lookup_cards}

# ---------------------------------------------------------------- v3 运行时决策（三层约束）

HARD_CONSTRAINTS = [
    {"id": "truthfulness", "layer": "hard", "enforced_by": "tools",
     "rule": "事实与来源必须可审计；不得把 AI 生成内容伪标为官方文档或真题。"},
    {"id": "data_integrity", "layer": "hard", "enforced_by": "tools",
     "rule": "判分、验算与账本写入只能走确定性引擎；不得篡改既有判分口径。"},
    {"id": "holdout_isolation", "layer": "hard", "enforced_by": "tools",
     "rule": "除 lf holdout 外零读取 holdout/；任何提示词/组件/导出不得含盲测内容。"},
    {"id": "no_fake_exam", "layer": "hard", "enforced_by": "tools",
     "rule": "is_real_exam/official 必须由来源类型与证据支撑；伪造即降级。"},
]
PREFERENCE_KEYS = {"first_try": bool, "prefer_resource": bool, "no_reminders": bool,
                   "max_minutes": int, "language": str}
METHOD_LIBRARY = {
    "retrieval_first": {"name": "先检索/先自测", "why": "先暴露真实卡点，避免把熟悉感当掌握。",
                        "best_for": ["concept", "confusion", "default"]},
    "contrastive_pairs": {"name": "最小对立/对比例子", "why": "用只差一个特征的成对例子消除混淆。",
                          "best_for": ["confusion", "reading"]},
    "worked_example": {"name": "样例—渐隐—独立练习", "why": "先看完整步骤，再逐步撤掉支架。",
                       "best_for": ["procedure", "calc", "concept"]},
    "spaced_retrieval": {"name": "间隔检索", "why": "用到期复习把记忆从短期推到长期。",
                         "best_for": ["time", "default"]},
    "self_explanation": {"name": "自我解释", "why": "让用户用自己的话解释为什么，暴露因果缺口。",
                         "best_for": ["concept", "reading"]},
    "interleaving": {"name": "交错练习", "why": "混合相近题型，训练选择和迁移而非机械重复。",
                     "best_for": ["procedure", "confusion"]},
}


def _decision_path(data: Data, pack: str):
    return data.p("learner", "decisions.jsonl")


def _validate_preferences(preferences: dict | None) -> tuple[dict, list]:
    if preferences is None:
        return {}, []
    if not isinstance(preferences, dict):
        raise LFError("preferences 必须是对象")
    out, applied = {}, []
    for k, v in preferences.items():
        if k not in PREFERENCE_KEYS:
            raise LFError(f"未知用户偏好 {k}")
        if not isinstance(v, PREFERENCE_KEYS[k]) or isinstance(v, bool) and PREFERENCE_KEYS[k] is not bool:
            raise LFError(f"用户偏好 {k} 类型不合法")
        if k == "max_minutes" and not 1 <= int(v) <= 240:
            raise LFError("max_minutes 必须在 1..240")
        if k == "language" and len(str(v)) > 20:
            raise LFError("language 过长")
        out[k] = v
        applied.append(k)
    return out, applied


def runtime_decision(data: Data, pack: str, *, bottleneck: str | None = None,
                     cause: str | None = None, task_type: str = "final_exam",
                     preferences: dict | None = None, record: bool = True) -> dict:
    """三层约束的运行时决策：硬约束不可覆盖；方法建议按瓶颈选；用户偏好可覆盖呈现顺序。"""
    _pack_dir(data, pack)
    prefs, applied = _validate_preferences(preferences)
    if cause is not None and cause not in model.CAUSES:
        raise LFError(f"cause 只能是 {sorted(model.CAUSES)}")
    if task_type not in ("final_exam", "coding", "language_exam", "study_method"):
        raise LFError("task_type 不合法")
    candidates = []
    for card in skills(data, pack):
        if card.get("status") != "active":
            continue
        version = next((v for v in card.get("versions", []) if v["version"] == card.get("current_version")), {})
        concepts = version.get("concepts", [])
        match = bool(bottleneck and (bottleneck in concepts or any(str(c).startswith(bottleneck + ".") for c in concepts)))
        if concepts and not match:
            continue
        candidates.append({"steps": version.get("steps", []), "limits": version.get("limits", ""),
                           "evidence_refs": version.get("experience_ids", []), "skill_id": card["id"], "version": card.get("current_version"),
                           "title": card.get("title", card["id"]), "utility": card.get("utility_score"),
                           "match": match, "concepts": concepts})
    candidates.sort(key=lambda c: (0 if c["match"] else 1, -(c["utility"] or 0), c["skill_id"]))
    cause_key = cause or "default"
    method_id = next((k for k, v in METHOD_LIBRARY.items() if cause_key in v["best_for"]), "retrieval_first")
    if prefs.get("first_try") is True:
        method_id = "retrieval_first"
    if prefs.get("prefer_resource") is True and method_id == "worked_example":
        method_id = "contrastive_pairs"
    chosen = candidates[0] if candidates and not prefs.get("first_try") else None
    if chosen:
        method = {"source": "skill", "skill_id": chosen["skill_id"], "version": chosen["version"],
                  "name": chosen["title"], "steps": chosen["steps"], "limits": chosen["limits"],
                  "evidence_refs": chosen["evidence_refs"], "reason": "按瓶颈/知识点匹配与真实效用排序；可回滚"}
    else:
        m = METHOD_LIBRARY[method_id]
        method = {"source": "library", "skill_id": f"method:{method_id}", "version": 1,
                  "name": m["name"], "reason": f"{m['why']}（当前无匹配的 active Skill，使用方法库）"}
    decision = {
        "pack": pack, "task_type": task_type, "bottleneck": bottleneck, "cause": cause,
        "hard_constraints": HARD_CONSTRAINTS,
        "method": method,
        "preferences": {"values": prefs, "applied_keys": applied,
                         "note": "用户偏好只影响呈现顺序与先试/先讲，不覆盖硬约束"},
        "script": {
            "turn_1": "资源策展或现象反例：先看真实材料/反例，不先灌长教材。",
            "turn_2": "动态组件交互：观察/作答/拖参数，动作回传确定性引擎。",
            "turn_3": "针对性拆解 + 变式复测；答错只拆具体一步。",
            "turn_4": "迁移小结：用一句话总结适用边界，并记录一个仍不确定的问题。",
        },
        "trace_id": f"dec-{stamp()}-{abs(hash((pack, bottleneck, task_type, method_id))) % 100000:05d}",
        "created": stamp(),
    }
    if record:
        append_jsonl(_decision_path(data, pack), {
            "t": decision["created"], "trace_id": decision["trace_id"], "pack": pack,
            "task_type": task_type, "bottleneck": bottleneck, "cause": cause,
            "method": method, "preferences": prefs,
        })
        events.publish(data.root, "human_skill_decision", {"pack": pack, "trace_id": decision["trace_id"]})
    return decision


def _proposal_dir(data: Data, pack: str):
    return data.p("packs", pack, "skill_proposals")


def propose_skill_improvement(data: Data, pack: str, skill_id: str, proposal: dict) -> dict:
    """只生成待审阅提案；不自动改技能，不做单次涨分因果断言。"""
    _pack_dir(data, pack)
    card = _load_skill(data, pack, skill_id)
    if not isinstance(proposal, dict):
        raise LFError("proposal 必须是对象")
    changes = proposal.get("changes")
    if not isinstance(changes, dict) or not changes:
        raise LFError("proposal 需要 changes 对象")
    evidence = proposal.get("evidence", [])
    if not isinstance(evidence, list):
        raise LFError("evidence 必须是列表")
    d = _proposal_dir(data, pack)
    d.mkdir(parents=True, exist_ok=True)
    nums = []
    for f in d.glob("prop-*.json"):
        try:
            nums.append(int(f.stem.split("-")[1]))
        except (IndexError, ValueError):
            pass
    pid = f"prop-{max(nums, default=0) + 1:04d}"
    rec = {
        "id": pid, "pack": pack, "skill_id": skill_id,
        "base_version": card.get("current_version"),
        "changes": changes, "evidence": evidence,
        "status": "pending_review", "requires_review": True,
        "causal_claim": False,
        "note": "基于真实账本的改进提案；单次涨分不构成因果，需人工审阅并可用 rollback 回滚。",
        "created": stamp(),
    }
    path = d / f"{pid}.json"
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    events.publish(data.root, "skill_proposal", {"pack": pack, "proposal_id": pid, "skill_id": skill_id})
    return rec


def list_skill_proposals(data: Data, pack: str) -> dict:
    d = _proposal_dir(data, pack)
    out = []
    if d.exists():
        for f in sorted(d.glob("prop-*.json")):
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
    return {"pack": pack, "count": len(out), "proposals": out}


def review_skill_proposal(data: Data, pack: str, proposal_id: str, *, accept: bool,
                          reviewer_note: str = "") -> dict:
    if not re.fullmatch(r"prop-\d{4,}", proposal_id or ""):
        raise LFError("proposal_id 非法")
    d = _proposal_dir(data, pack)
    path = d / f"{proposal_id}.json"
    if not path.exists():
        raise LFError(f"没有提案 {proposal_id}")
    rec = json.loads(path.read_text(encoding="utf-8"))
    if rec.get("status") != "pending_review":
        raise LFError("提案已审阅，不能重复处理")
    rec["status"] = "accepted" if accept else "rejected"
    rec["reviewer_note"] = str(reviewer_note)[:1000]
    rec["reviewed_at"] = stamp()
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    events.publish(data.root, "skill_proposal_review", {"pack": pack, "proposal_id": proposal_id,
                                                        "status": rec["status"]})
    return rec
