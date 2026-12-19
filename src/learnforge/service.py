"""工具层：MCP 服务和本地网页共用的同一组工具。

每个工具接收参数 dict，返回 {"text": 给模型/纯文字宿主看的文字, "data": 给界面用的结构化数据}。
规则写在这里而不是提示词里：答案只在提交后才返回，判分只由引擎做，错因只能选固定词表，
盲测卷 holdout/ 严禁任何非授权路径读取或泄露。
"""
from __future__ import annotations

import json
import hashlib
import os
import uuid
from .store import atomic_write_text
from importlib import resources

from datetime import date, datetime, timezone
from pathlib import Path

from . import (journeys, book, chunks as chunklib, curation, diagnostics, doctor as doctor_mod,
               funnel, grade as grading, human_skill, media_protocol, migrate as migration,
               evidence_api31, experience_api31, learning31, model, notebooklm, pipeline, projection31, provenance, sandbox, sql31, stream_api31, submissions31, sync_api31, teaching_scripts,
               ui_bridge, verifiers)
from .store import Data, LFError, append_jsonl, file_lock, now, read_jsonl, repair_jsonl, stamp

UI_URI = "ui://learnforge/app.html"


def _cases() -> dict:
    return json.loads(resources.files("learnforge").joinpath("fixtures/cases.json").read_text(encoding="utf-8"))


def _public(q: dict) -> dict:
    """出给作答者的题目：不含答案、解析、评分要点、验算配置与提示正文。"""
    out = {k: q[k] for k in ("id", "type", "score", "stem", "options", "concept") if k in q}
    if q.get("type") == "calc" and isinstance(q.get("answer"), dict):
        out["answer_keys"] = list(q["answer"])
    if q.get("type") == "fill":
        out["blanks"] = len(q["answer"]) if isinstance(q.get("answer"), list) else 1
    out["hint_levels"] = len(q.get("hints") or [])
    return out


def _quiz_text(title: str, qs: list) -> str:
    lines = [f"{title}（{len(qs)} 题，共 {sum(q.get('score', 0) for q in qs)} 分）"]
    for i, q in enumerate(qs, 1):
        lines.append(f"{i}. [{q.get('id', '?')} · {q['type']} · {q.get('score', '?')} 分] {q['stem']}")
        for k, v in (q.get("options") or {}).items():
            lines.append(f"   {k}. {v}")
        if q.get("answer_keys"):
            lines.append(f"   （依次给出：{'、'.join(q['answer_keys'])}）")
    lines.append("作答后用 lf_submit 提交；不要把答案告诉用户。")
    return "\n".join(lines)


# ---------------------------------------------------------------- 出题

def quiz(data: Data, pack: str = "os", paper: str | None = "diag", concept: str | None = None,
         count: int = 10, only_new: bool = True, ids: list | None = None) -> dict:
    bank = data.bank()
    done = {a["q"] for a in data.attempts()}
    if ids:
        qs = [bank[i] for i in ids if i in bank]
    else:
        qs = [q for q in bank.values() if data.pack_of(q) == pack]
        if paper:
            qs = [q for q in qs if paper in q.get("papers", [])]
        if concept:
            qs = [q for q in qs if any(c.startswith(concept) for c in q.get("concept", []))]
        if only_new:
            qs = [q for q in qs if q["id"] not in done]
        qs.sort(key=lambda q: q["id"])
        qs = qs[:count]
    pub = [_public(q) for q in qs]
    title = f"{data.pack(pack).get('name', pack)} · {paper or concept or '练习'}" if not ids else "练习"
    if not pub:
        return {"text": "没有符合条件的未做题目。可以换知识点，或者用 lf_gen / lf_add_question 出新题。",
                "data": {"view": "quiz", "title": title, "pack": pack, "questions": []}}
    return {"text": _quiz_text(title, pub),
            "data": {"view": "quiz", "title": title, "pack": pack, "questions": pub,
                     "causes": model.CAUSE_NAMES}}


def practice(data: Data, pack: str | None = None, minutes: int = 30) -> dict:
    """按今日建议挑题：未订正的错题和推荐的新题。"""
    r = model.today(data, minutes, pack)
    ids = []
    for it in r["plan"]:
        ids += [q for q in it["questions"] if q not in ids]
    out = quiz(data, ids=ids[:10]) if ids else quiz(data, pack or (data.packs()[0] if data.packs() else "os"))
    out["data"]["title"] = "按今日建议练习"
    return out


def hint(data: Data, q: str, level: int = 1) -> dict:
    qq = data.question(q)
    hints = qq.get("hints") or []
    if not hints:
        return {"text": "这道题没有预设提示，请按“方向 → 关键步骤 → 差一步”自己给三级提示。",
                "data": {"q": q, "level": 0, "of": 0, "hint": None}}
    lvl = max(1, min(level, len(hints)))
    return {"text": f"提示 {lvl}/{len(hints)}：{hints[lvl - 1]}",
            "data": {"q": q, "level": lvl, "of": len(hints), "hint": hints[lvl - 1]}}


# ---------------------------------------------------------------- 提交与记录

def submit(data: Data, answers: list, idempotency_key: str | None = None) -> dict:
    """Atomically submit a mixed batch and return its durable receipt.

    Objective attempts and subjective pending events share the same commit
    journal.  No client-provided score is accepted for an objective question.
    """
    if not isinstance(answers, list) or not 1 <= len(answers) <= 200:
        raise LFError("请提交 1 至 200 个作答")
    for a in answers:
        if not isinstance(a, dict) or not a.get("q") or a.get("score") is not None or a.get("correct") is not None:
            raise LFError("请提交题号和原始作答，不能指定分数")
    logged = _log_session(data, answers, idempotency_key=idempotency_key)
    out = dict(logged["data"])
    results = out["results"]
    pending = [r for r in results if r["status"] == "pending"]
    got, tot = out["total_score"], out["total_max"]
    wrong = [r["q"] for r in results if r["status"] == "wrong"]
    lines = [f"提交回执 {out['session_id']}：客观题 {got:g}/{tot:g} 分；待评 {len(pending)} 题。"]
    for r in results:
        mark = {"correct": "✓", "wrong": "✗", "pending": "待批改", "invalid": "格式不对，未记录"}[r["status"]]
        lines.append(f"- {r['q']} {mark} {r.get('feedback', '')}")
    if wrong:
        lines.append("答错的题需要标错因（lf_tag_error，固定词表：" + "、".join(model.CAUSES) + "），"
                     "拿不准时先问用户一句。")
    if pending:
        lines.append("主观题已持久化到待评队列；可按 rubric 评审：" + json.dumps(pending, ensure_ascii=False))
    out.update(view="result", got=round(got, 1), total=tot, causes=model.CAUSE_NAMES)
    return {"text": "\n".join(lines), "data": out}


def grade_answer(data: Data, q: str, given) -> dict:
    """三端统一的单题判分入口：只判分不记账，返回结构化 verdict（含沙箱明细）。"""
    qq = data.question(q)
    res = grading.grade(data, qq, given)
    return {"text": f"{q}: {'正确' if res.get('correct') else ('错误' if res.get('correct') is False else '待批改')}"
                    + (f" {res.get('feedback', '')}" if res.get("feedback") else ""),
            "data": {"q": q, "type": qq.get("type"), **res}}


def grade_subjective(data: Data, q: str, score: float, given: str = "", cause: str | None = None,
                     detail: str = "", feedback: str = "", pending_id: str = "",
                     idempotency_key: str | None = None) -> dict:
    qq = data.question(q)
    if _objective(qq):
        raise LFError("客观题不允许外部评分")
    if cause and cause not in model.CAUSES:
        raise LFError("错因无效")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
        raise LFError("score 是 0~1 的得分率")
    pending = next((r for r in reversed(review_queue(data))
                    if r["q"] == q and (not pending_id or r["pending_id"] == pending_id)), None)
    if pending_id and not pending:
        raise LFError("待评记录不存在或已处理")
    if pending and not given:
        given = pending.get("given") or ""
    review_id = "review:" + uuid.uuid4().hex
    review = {"event": "graded", "review_id": review_id, "q": q, "score": float(score),
              "source": "model", "feedback": feedback, "basis": {"detail": detail},
              "pending_id": pending.get("pending_id") if pending else None, "status": "active",
              "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    extra, links = [("reviews", review)], {q: {"review": review}}
    if pending:
        extra.insert(0, ("review_queue", {"event": "graded", "pending_id": pending["pending_id"],
                                         "review_id": review_id, "q": q}))
        links[q].update(pending_id=pending["pending_id"], question_version=pending["question_version"])
    logged = _log_session(data, [dict(q=q, mode="model", score=score, given=given, cause=cause,
                                      detail=detail, feedback=feedback)],
                          idempotency_key=idempotency_key, extra_writes=extra, review_links=links)
    actual_review_id = review_id
    if logged["data"].get("idempotent"):
        attempt_id = next((r.get("attempt_id") for r in logged["data"].get("results", []) if r.get("q") == q), None)
        original = next((a for a in read_jsonl(data.p("ledger", "attempts.jsonl"))
                         if a.get("attempt_id") == attempt_id), None)
        actual_review_id = (original or {}).get("review", {}).get("review_id", review_id)
    return {"text": f"{q} 记为得分率 {score:.0%}" + (f"，错因 {model.CAUSE_NAMES[cause]}" if cause else ""),
            "data": {"q": q, "score": float(score), "score_max": qq.get("score"),
                     "fixed": score >= 0.999, "review_id": actual_review_id,
                     "pending_id": pending.get("pending_id") if pending else None,
                     "receipt": logged["data"].get("receipt")}}


def tag_error(data: Data, q: str, cause: str, detail: str = "") -> dict:
    if cause not in model.CAUSES:
        raise LFError(f"错因只能用固定词表：{', '.join(model.CAUSES)}")
    qq = data.question(q)
    e = {"t": stamp(), "q": q, "concept": qq["concept"], "cause": cause, "detail": detail, "event": "open"}
    append_jsonl(data.errors_path, e)
    return {"text": f"{q} 已记错因：{model.CAUSE_NAMES[cause]} {detail}", "data": e}


def explain_context(data: Data, q: str) -> dict:
    """Post-submission teaching material; never a pre-answer side channel."""
    qq = data.question(q)
    last = next((a for a in reversed(data.attempts()) if a["q"] == q), None)
    pending = next((p for p in reversed(review_queue(data)) if p["q"] == q), None)
    if last is None and pending is None:
        raise LFError("提交本题后才能查看答案、评分依据或讲题上下文")
    traces = []
    specs = qq.get("verify") or []
    for sp in specs if isinstance(specs, list) else [specs]:
        try:
            r = verifiers.get(sp["fn"])(**sp.get("args", {}))
            traces.append({"fn": sp["fn"], "args": sp.get("args"), "result": r})
        except Exception as e:  # 讲题时验算失败不阻断
            traces.append({"fn": sp["fn"], "error": str(e)})
    ctx = {"question": {k: qq.get(k) for k in ("id", "type", "stem", "options", "answer", "explain", "rubric")},
           "last_attempt": last, "open_error": data.open_errors().get(q), "verifier_traces": traces}
    return {"text": "讲题规则：先说错在哪一步，再讲为什么，最后给一道同类题；计算过程以 verifier_traces 为准，"
                    "不要自己心算。\n" + json.dumps(ctx, ensure_ascii=False, default=str), "data": ctx}


# ---------------------------------------------------------------- 复习与统计

def dashboard(data: Data, pack: str | None = None, minutes: int | None = None) -> dict:
    t = model.today(data, minutes, pack)
    s = model.stats(data, pack)
    pack_meta = {p: {"name": data.pack(p).get("name", p),
                     "domain": data.pack(p).get("domain", data.pack(p).get("mode", "exam"))}
                 for p in data.packs()}
    lines = [f"今天 {t['minutes']} 分钟的建议："]
    for i, it in enumerate(t["plan"], 1):
        lines.append(f"{i}. [{it['kind']}] {it['name']}：" + "；".join(it["reasons"]) +
                     (f"（题目 {' '.join(it['questions'])}）" if it["questions"] else ""))
    for p, st in s.items():
        lines.append(f"{p}：预测分（粗估）{st['predicted_score']}，" +
                     "，".join(f"{model.STATUS_NAMES[k]} {v}" for k, v in st["status_count"].items()))
    return {"text": "\n".join(lines),
            "data": {"view": "dashboard", "today": t, "stats": s, "pack_meta": pack_meta,
                     "status_names": model.STATUS_NAMES, "cause_names": model.CAUSE_NAMES}}


def list_packs(data: Data) -> dict:
    bank = data.bank()
    items = []
    for p in data.packs():
        info = data.pack(p)
        cmap = data.concept_map(p)
        qs = [q for q in bank.values() if data.pack_of(q) == p]
        items.append({
            "pack": p,
            "name": info.get("name", p),
            "domain": info.get("domain", info.get("mode", "exam")),
            "concepts": len(cmap),
            "questions": len(qs),
            "experiences": len(human_skill.experiences(data, p)),
            "skills": len(human_skill.skills(data, p)),
        })
    txt = "\n".join(f"- {it['pack']} ({it['name']}): {it['concepts']} 知识点, {it['questions']} 题" for it in items)
    return {"text": txt or "暂无已安装学科包。", "data": {"packs": items}}


def calc(data: Data, name: str, args: dict | None = None) -> dict:
    r = verifiers.get(name)(**(args or {}))
    return {"text": json.dumps(r, ensure_ascii=False), "data": r}


def add_question(data: Data, question: dict) -> dict:
    q = dict(question)
    pack = q.get("pack") or (q.get("concept") or ["?"])[0].split(".")[0]
    if pack in data.packs():
        status, verified, _ = pipeline.holdout_status(data, pack)
        if not verified:
            raise LFError(f"盲测索引状态为 {status}，写盘已阻断；请先运行 lf holdout reindex {pack}")
        dup = pipeline.check_duplicate(data, q)
        if dup["holdout_collision"]:
            raise LFError("与盲测卷摘要索引碰撞，拒绝入库")
    saved = data.add_question(q)
    v = grading.verify(data, saved) if (saved.get("verify") or saved["type"] == "sql") else {"ok": None}
    return {"text": f"已入库 {saved['id']}；验算：{v['reason'] if v['ok'] is not None else '无'}",
            "data": {"id": saved["id"], "verify": v}}


def book_find(data: Data, pack: str, query: str, k: int = 5) -> dict:
    hits = book.find(data, pack, query, k)
    return {"text": "\n".join(f"[{h['book']} p.{h['page']}] {h['snippet']}" for h in hits), "data": {"hits": hits}}


# ---------------------------------------------------------------- v0.3 / v1.0 管道、Human Skill 与 NotebookLM 工具

def ingest_tool(data: Data, records: list, pack: str | None = None, source: str = "real",
                paper: str | None = None, dry_run: bool = True, allow_near_dup: bool = False,
                atomic: bool = True) -> dict:
    r = pipeline.ingest_questions(data, records, pack=pack, source=source, paper=paper,
                                  dry_run=dry_run, allow_near_dup=allow_near_dup, atomic=atomic)
    mode = "预检（未写盘）" if r["dry_run"] else "入库"
    txt = (f"真题{mode}：接收 {len(r['accepted'])}，拒绝 {len(r['rejected'])}，"
           f"落盘 {len(r['saved_ids'])}；盲测索引 {r['holdout_index_status']}")
    return {"text": txt, "data": r}


def dedup_tool(data: Data, question: dict, threshold: float = 0.82) -> dict:
    r = pipeline.check_duplicate(data, question, threshold=threshold)
    txt = f"查重结果：duplicate={r['duplicate']}，{r['reason']}（相似度 {r['similarity']}）"
    return {"text": txt, "data": r}


def blueprint_tool(data: Data, pack: str, include_seed: bool = False, write: bool = False) -> dict:
    r = pipeline.build_blueprint(data, pack, include_seed=include_seed, write=write)
    top = sorted(r["weights"].items(), key=lambda x: -x[1])[:5]
    top_txt = "、".join(f"{c}({w:.0%})" for c, w in top if w) or "无"
    txt = (f"{pack} 蓝图（样本 {r['sample_size']}，来源 {r['source']}）："
           f"主要权重 {top_txt}；覆盖缺口 {len(r['coverage_gaps'])} 个")
    return {"text": txt, "data": r}


def gen_tool(data: Data, pack: str, count: int = 10, concepts: list | None = None,
             types: list | None = None, seed: int | None = None, save: bool = False,
             paper: str | None = None) -> dict:
    r = pipeline.generate_questions(data, pack, count=count, concepts=concepts, types=types,
                                    seed=seed, save=save, paper=paper)
    # 红线：作答前剥离答案、解析、提示正文与验算配置
    pub_qs = [_public(q) for q in r["generated"]]
    out = dict(r)
    out["generated"] = pub_qs
    out["questions"] = pub_qs
    out["view"] = "quiz" if (save and pub_qs) else "generated"
    out["title"] = f"{data.pack(pack).get('name', pack)} · 智能出题"
    out["causes"] = model.CAUSE_NAMES
    txt = (f"已为 {pack} 生成 {len(pub_qs)} 题（少出 {r['skipped']}，seed={r['seed']}，"
           f"盲测索引 {r['holdout_index_status']}，已保存 {len(r['saved_ids'])} 题）。\n"
           + _quiz_text(out["title"], pub_qs)) if pub_qs else f"{pack} 未能生成符合条件的新题（少出 {r['skipped']}）。"
    return {"text": txt, "data": out}


def study_plan_tool(data: Data, pack: str, minutes: int = 60) -> dict:
    r = human_skill.build_study_plan(data, pack, minutes=minutes)
    r["all_experiences"] = human_skill.experiences(data, pack)
    r["all_skills"] = human_skill.skills(data, pack)
    lines = [f"{pack} · {minutes} 分钟学习规划（已安排 {r['planned_minutes']} 分钟）："]
    for it in r["review_tasks"]:
        lines.append(f"- [{it['kind']}] {it['name']}（{it['minutes']} 分钟）：{it['reason']}")
    if r["prior_experiences"]:
        lines.append(f"参考前人高/中证据经验 {len(r['prior_experiences'])} 条；推荐个人技能 {len(r['recommended_skills'])} 个。")
    return {"text": "\n".join(lines), "data": r}


def skill_add_exp_tool(data: Data, pack: str, entry: dict) -> dict:
    r = human_skill.add_experience(data, pack, entry)
    return {"text": f"已添加经验 {r['id']}：{r['title']}（{r['kind']}/{r['evidence_level']}）", "data": r}


def skill_compile_tool(data: Data, pack: str, skill: dict) -> dict:
    r = human_skill.compile_skill(data, pack, skill)
    return {"text": f"已封装技能 {r['skill_id']} v{r['version']}（基于 {len(r['experience_ids'])} 条经验）", "data": r}


def skill_feedback_tool(data: Data, pack: str, skill_id: str, outcome: dict) -> dict:
    r = human_skill.record_skill_outcome(data, pack, skill_id, outcome)
    return {"text": f"已记录技能 {skill_id} 实测反馈：效用 {r['utility_score']}，状态 {r['status']}", "data": r}


def skill_rollback_tool(data: Data, pack: str, skill_id: str, version: int) -> dict:
    r = human_skill.rollback_skill(data, pack, skill_id, version)
    return {"text": f"已将技能 {skill_id} 无损回滚至 v{version}（新版本 v{r['version']}）", "data": r}


def notebooklm_export_tool(data: Data, pack: str, out_dir: str | None = None,
                           include_experiences: bool = True, include_book_toc: bool = True,
                           include_error_summary: bool = True) -> dict:
    target = out_dir or str(data.p("exports", "notebooklm", pack))
    r = notebooklm.export_notebook_bundle(
        data, pack, target,
        include_experiences=include_experiences,
        include_book_toc=include_book_toc,
        include_error_summary=include_error_summary,
    )
    txt = f"已导出 {pack} 的 NotebookLM 离线知识包至 {r['out_dir']}（{len(r['files'])} 份 Markdown + manifest.json，零盲测泄露）。"
    return {"text": txt, "data": r}


def notebooklm_import_tool(data: Data, pack: str, bundle_path: str, dry_run: bool = True) -> dict:
    r = notebooklm.import_notebook_insights(data, pack, bundle_path, dry_run=dry_run)
    mode = "预检" if r["dry_run"] else "导入"
    txt = f"NotebookLM 研读洞见{mode}：接收 {len(r['accepted'])}，重复 {len(r['duplicates'])}，拒绝 {len(r['rejected'])}。"
    return {"text": txt, "data": r}


def notebooklm_status_tool(data: Data, mode: str = "offline") -> dict:
    r = notebooklm.notebooklm_status(data, mode=mode)
    return {"text": f"NotebookLM [{r['mode']}] 可用={r['available']}：{r['reason']}", "data": r}


def gather_tool(data: Data, pack: str, item: dict) -> dict:
    r = funnel.gather_resource(data, pack, item)
    txt = f"已去重跳过（已有 {r['existing_id']}）" if r["duplicate"] else f"已收集 {r['entry']['id']} [{r['entry']['media_type']}] {r['entry']['title']}"
    return {"text": txt, "data": r}


def distill_tool(data: Data, pack: str, min_evidence: str = "medium", promote: bool = False) -> dict:
    r = funnel.distill_funnel(data, pack, min_evidence=min_evidence, promote=promote)
    txt = (f"{pack} 漏斗压缩：收集 {r['total_collected']} → 保留 {r['kept_count']}（核心 {len(r['keep_core'])} + 避坑 {len(r['pitfalls'])}），"
           f"精选多模态 {len(r['multimodal_playlist'])} 条，淘汰噪音 {r['dropped_count']} 条（降噪率 {r['compression_ratio']:.0%}）。")
    return {"text": txt, "data": r}


def import_syllabus_tool(data: Data, pack: str, syllabus_text: str, name: str | None = None,
                         domain: str = "general", dry_run: bool = False) -> dict:
    r = funnel.import_syllabus(data, pack, syllabus_text, name=name, domain=domain, dry_run=dry_run)
    txt = (f"{'预检' if dry_run else '已导入'}学科包 {r['pack']}（{r['name']}）：{r['chapters']} 章 {r['concepts']} 知识点"
           f"（核心 {r['tier_counts']['core']} / 应试 {r['tier_counts']['exam_only']} / 现查 {r['tier_counts']['lookup']}）。")
    return {"text": txt, "data": r}


def set_tier_tool(data: Data, pack: str, concept_id: str, tier: str, lookup_note: str | None = None) -> dict:
    r = human_skill.set_concept_tier(data, pack, concept_id, tier, lookup_note=lookup_note)
    return {"text": f"已将 {pack}/{concept_id} 设为 {r['tier_name']}（{tier}）", "data": r}



# ---------------------------------------------------------------- v2.0 三端共享工具

def _packs_for(data: Data, pack: str | None) -> list[str]:
    if pack:
        data.pack(pack)
        return [pack]
    return list(data.packs())


def _primary_pack(data: Data, packs: list[str], pack: str | None) -> str | None:
    if pack:
        return pack
    if not packs:
        return None
    try:
        counts = {}
        for p in packs:
            counts[p] = len([a for a in data.attempts()
                             if str(a.get("q", "")).startswith(p + "-")])
        if any(counts.values()):
            return max(counts, key=lambda k: (counts[k], k))
    except (LFError, OSError):
        pass
    return packs[0]


def briefing(data: Data, pack: str | None = None, max_chars: int = 300) -> dict:
    """≤ max_chars 字符的紧凑快照；只含汇总，不含任何 holdout 明细。"""
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars < 50:
        raise LFError("max_chars 必须是 >=50 的整数")
    packs = _packs_for(data, pack)
    if not packs:
        text = "尚无学科包：先 lf init-data 或 lf init 创建学习领域。"
        return {"text": text[:max_chars],
                "data": {"packs": [], "exams": [], "causes": [], "chunks_due": 0,
                         "skills": {"active": 0, "winner": 0},
                         "provenance": {"unverified": 0, "downgraded": 0, "commercial": 0},
                         "trajectory": None, "calibration": None}}

    primary = _primary_pack(data, packs, pack)
    exams = []
    for p in packs:
        info = data.pack(p)
        ed = info.get("exam_date")
        if ed:
            try:
                days = (date.fromisoformat(str(ed)) - now().date()).days
                exams.append({"pack": p, "name": info.get("name", p), "exam_date": str(ed),
                              "days_left": days})
            except ValueError:
                pass
    exams.sort(key=lambda x: (x["days_left"], x["pack"]))

    # 未订正错因 Top3（跨选定学科包）
    open_err = data.open_errors()
    cause_count: dict[str, int] = {}
    for e in open_err.values():
        c = e.get("cause")
        if c in model.CAUSES:
            cause_count[c] = cause_count.get(c, 0) + 1
    hard = {"concept", "confusion", "procedure"}
    causes = [{"cause": c, "name": model.CAUSE_NAMES.get(c, c), "count": n,
               "class": "hard_gap" if c in hard else "execution"}
              for c, n in sorted(cause_count.items(), key=lambda kv: (-kv[1], kv[0]))][:3]

    # 待复习语块
    chunks_due = 0
    for p in packs:
        try:
            if chunklib.chunks_path(data, p).exists():
                chunks_due += chunklib.review_chunks(data, p, count=100000)["due_count"]
        except LFError:
            continue

    # 技能状态
    active = winners = 0
    ab_summary = None
    if primary:
        try:
            active = sum(1 for s in human_skill.skills(data, primary) if s.get("status") != "deprecated")
            ab = diagnostics.evaluate_skills_from_ledger(data, primary, seed=42)
            winners = sum(1 for r in ab["skills"].values()
                          if r.get("ab", {}).get("conclusion") == "winner"
                          or r.get("lifecycle") == "promote")
            ab_summary = {"tested": len(ab["skills"]), "winners": winners}
        except LFError:
            pass

    # 来源告警
    prov = {"unverified": 0, "downgraded": 0, "commercial": 0}
    for p in packs:
        try:
            a = provenance.audit_pack_provenance(data, p)
            prov["unverified"] += a["unverified_count"]
            prov["downgraded"] += a["downgraded_count"]
            prov["commercial"] += a["commercial_count"]
        except LFError:
            continue

    # 主学科轨迹
    traj = None
    if primary:
        try:
            traj = diagnostics.compute_trajectory(data, primary, window=5)
        except LFError:
            traj = None
    calib = traj.get("calibration_alert") if traj else None

    parts = []
    if exams:
        e = exams[0]
        parts.append(f"目标：{e['name']}距考 {e['days_left']} 天")
    if traj:
        bias = traj["topic_mix_bias"]["direction"]
        bias_txt = {"fake_rise": "虚高", "fake_drop": "表面下滑", "balanced": "平衡"}.get(bias, "")
        parts.append(f"底线：近窗 {traj['rolling_median']:.0%}（末窗底线 {traj['rolling_floor']:.0%}"
                     + (f"，{bias_txt}" if bias_txt else "") + "）")
        conv = traj["error_convergence"]["status"]
        conv_txt = {"hidden_progress": "隐进步", "improving": "收敛中", "plateau": "平台期",
                    "volatile": "波动"}.get(conv, "")
        if conv_txt:
            parts.append(f"错因{conv_txt}")
    if causes:
        parts.append("Top错因：" + "、".join(
            f"{c['name']}×{c['count']}（{'硬缺口' if c['class'] == 'hard_gap' else '执行'}）"
            for c in causes))
    parts.append(f"技能 {active} 张活跃" + (f"（{winners} 个 winner）" if winners else ""))
    parts.append(f"待复习语块 {chunks_due}")
    if prov["unverified"] or prov["downgraded"]:
        parts.append(f"来源：未核验 {prov['unverified']} / 降级 {prov['downgraded']}")
    if calib and calib.get("status") in ("overconfident", "underconfident"):
        parts.append("校准：" + ("预测偏高" if calib["status"] == "overconfident" else "预测偏低")
                     + f" {abs(calib.get('diff') or 0):.0f} 分")
    text = "；".join(parts) + "。"
    if len(text) > max_chars:
        text = text[:max_chars - 1] + "…"
    return {"text": text, "data": {
        "pack": primary, "packs": packs, "exams": exams, "causes": causes,
        "chunks_due": chunks_due, "skills": {"active": active, "winner": winners, "ab": ab_summary},
        "provenance": prov, "trajectory": {
            "rolling_floor": traj["rolling_floor"], "rolling_median": traj["rolling_median"],
            "band_spread": traj["band_spread"], "topic_mix_bias": traj["topic_mix_bias"],
            "error_convergence": traj["error_convergence"],
            "adjusted_accuracy": traj["adjusted_accuracy"],
            "observed_accuracy": traj["observed_accuracy"]} if traj else None,
        "calibration": calib, "generated_at": now().isoformat(timespec="seconds")}}


def _norm_rubric(rubric) -> dict:
    if rubric is None:
        return {}
    if not isinstance(rubric, dict):
        raise LFError("rubric_scores 必须是 {维度: 0~9 分数} 对象")
    out = {}
    for k, v in rubric.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= float(v) <= 9:
            raise LFError(f"rubric_scores[{k!r}] 必须是 0~9 的数值")
        out[str(k)] = float(v)
    return out


def _project_commit(data, journal):
    """The atomic journal is the commit point. Projections can be replayed after interruption."""
    if not journal.exists():
        return
    batch = json.loads(journal.read_text(encoding="utf-8"))
    for i, (stream, row) in enumerate(batch["writes"]):
        path = data.p("ledger", stream + ".jsonl")
        projection_key = row.get("_idempotency_key") or f"lf31:{batch['id']}:{i}"
        append_jsonl(path, row, idempotency_key=projection_key)
        _crash("after_projection")
    projection31.refresh(data, batch["writes"])
    journal.unlink()


def _crash(point: str):
    """Opt-in real process death used only by the local fault contract tests."""
    if os.environ.get("LF_BETA_CRASH_POINT") == point:
        os._exit(87)


def recover_session(data):
    journal = data.p("ledger", ".committed-session.json")
    if journal.exists():
        with file_lock(data.p("ledger", "sessions.sessionlock")):
            _project_commit(data, journal)


def _objective(q):
    return q["type"] in {"choice", "judge", "fill", "calc", "sandbox", "sql"}


def _question_version(q: dict) -> str:
    clean = {k: v for k, v in q.items() if not str(k).startswith("_")}
    raw = json.dumps(clean, sort_keys=True, ensure_ascii=False, allow_nan=False, default=str).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def review_queue(data: Data) -> list:
    """Current unresolved queue, including reviews reopened by revocation."""
    return submissions31.pending(data)


def recover_submissions_tool(data: Data) -> dict:
    journal = data.p("ledger", ".committed-session.json")
    with file_lock(data.p("ledger", "sessions.sessionlock")):
        existed = journal.exists()
        _project_commit(data, journal)
        snap = submissions31.snapshot(data)
    return {"text": "已恢复提交投影。" if existed else "没有待恢复提交；当前事实已核对。",
            "data": {"recovered": existed, **snap}}


def submission_snapshot_tool(data: Data, session_id: str = "", idempotency_key: str = "") -> dict:
    # Recovery and all related reads share the writer lock. A response cannot
    # combine new attempts with old errors or an old pending queue.
    with file_lock(data.p("ledger", "sessions.sessionlock")):
        _project_commit(data, data.p("ledger", ".committed-session.json"))
        snap = submissions31.snapshot(data, session_id, idempotency_key)
    return {"text": json.dumps(snap["progress"], ensure_ascii=False), "data": snap}


def _event_transaction(data: Data, writes: list, key: str, digest_value, result: dict) -> dict:
    """Commit review/lifecycle events without manufacturing an attempt."""
    lock_target = data.p("ledger", "sessions.sessionlock")
    journal = data.p("ledger", ".committed-session.json")
    digest = submissions31.request_digest(digest_value)
    with file_lock(lock_target):
        _project_commit(data, journal)
        if key:
            for row in read_jsonl(data.p("ledger", "reviews.jsonl")):
                if row.get("_idempotency_key") == key:
                    if row.get("request_digest") != digest:
                        raise LFError("评审操作编号已用于不同内容")
                    return {**row.get("operation_result", result), "idempotent": True}
        for stream, row in writes:
            if stream == "reviews" and key:
                row["_idempotency_key"] = key
                row["request_digest"] = digest
                row["operation_result"] = result
        _crash("before_journal")
        atomic_write_text(journal, json.dumps({"id": uuid.uuid4().hex, "writes": writes},
                                              ensure_ascii=False, allow_nan=False))
        _crash("after_journal")
        _project_commit(data, journal)
        _crash("after_commit")
    return result


def _find_review_attempt(data: Data, review_id: str) -> dict:
    return next((a for a in reversed(read_jsonl(data.p("ledger", "attempts.jsonl")))
                 if isinstance(a.get("review"), dict) and a["review"].get("review_id") == review_id), None)


def review_revision(data: Data, review_id: str, action: str, score: float | None = None,
                    feedback: str = "", basis: dict | None = None,
                    reason: str = "", idempotency_key: str = "") -> dict:
    if action not in ("revise", "revoke", "dispute"):
        raise LFError("未知评审操作")
    current = submissions31.current_reviews(data).get(review_id)
    attempt = _find_review_attempt(data, review_id)
    if not current or not attempt:
        raise LFError("找不到评审或其原始作答")
    if action == "revise":
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
            raise LFError("改判 score 必须是 0~1")
        if not isinstance(basis, dict) or not basis:
            raise LFError("改判必须提供新的评审依据 basis")
    at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    event = {"review_id": review_id, "q": attempt["q"], "at": at,
             "question_version": attempt.get("question_version"),
             "pending_id": attempt.get("pending_id"), "source": current.get("source", "external")}
    writes = []
    if action == "revise":
        event.update(event="revised", status="active", score=float(score), feedback=feedback,
                     basis=basis, disputed=False, revision=int(current.get("revision", 0) or 0) + 1)
        result = {"ok": True, "action": action, "review_id": review_id,
                  "score": float(score), "revision": event["revision"]}
        open_pending = next((p for p in review_queue(data) if p.get("pending_id") == attempt.get("pending_id")), None)
        if open_pending:
            writes.append(("review_queue", {"event": "graded", "pending_id": open_pending["pending_id"],
                                           "review_id": review_id, "q": attempt["q"], "at": at}))
    elif action == "revoke":
        event.update(event="revoked", status="revoked", reason=reason or "评审依据被撤回")
        pid = attempt.get("pending_id") or "pending:" + review_id
        event["pending_id"] = pid
        writes.append(("review_queue", {"event": "pending", "pending_id": pid, "q": attempt["q"],
                                       "question_version": attempt.get("question_version"),
                                       "given": attempt.get("given"), "hints_used": attempt.get("hints_used", 0),
                                       "reason": event["reason"], "at": at}))
        result = {"ok": True, "action": action, "review_id": review_id,
                  "status": "unknown", "pending_id": pid}
    else:
        if not reason.strip():
            raise LFError("争议复核必须说明理由")
        event.update(event="disputed", status="active", disputed=True, reason=reason)
        result = {"ok": True, "action": action, "review_id": review_id, "disputed": True}
    writes.append(("reviews", event))
    out = _event_transaction(data, writes, idempotency_key,
                             [review_id, action, score, feedback, basis, reason], result)
    return {"text": f"评审 {review_id} 已{ {'revise':'改判','revoke':'撤销','dispute':'标记争议'}[action] }。",
            "data": out}


def review_history_tool(data: Data, review_id: str = "") -> dict:
    rows = submissions31.review_history(data, review_id)
    return {"text": f"评审历史 {len(rows)} 条。", "data": {"count": len(rows), "history": rows}}


def rebuild_derived_tool(data: Data) -> dict:
    from .index_store import IndexStore
    with file_lock(data.p("ledger", "sessions.sessionlock")):
        _project_commit(data, data.p("ledger", ".committed-session.json"))
        before = submissions31.snapshot(data)
        idx = IndexStore(data.root)
        idx.reset()
        sync = idx.sync()
        comparisons = {}
        for rel in idx.candidate_files():
            disk = read_jsonl(data.root / rel)
            stored = idx.records(rel, sync=False)
            comparisons[rel] = {"records": len(disk), "equal": disk == stored}
        after = submissions31.snapshot(data)
        equivalent = before == after and all(v["equal"] for v in comparisons.values())
    return {"text": "派生数据已重建并逐值核对。" if equivalent else "派生重建存在差异，请查看报告。",
            "data": {"ok": equivalent, "sync": sync, "files": comparisons,
                     "effective_snapshot_equal": before == after}}


def log_session(data: Data, answers: list, pack: str | None = None, skill_id: str | None = None,
                rubric_scores: dict | None = None, idempotency_key: str | None = None) -> dict:
    return _log_session(data, answers, pack, skill_id, rubric_scores, idempotency_key)


def _log_session(data, answers, pack=None, skill_id=None, rubric_scores=None, idempotency_key=None,
                 *, grades=None, original=None, extra_writes=None, review_links=None):
    """一次提交多题：确定性判分、记账、错因校验；同 Idempotency-Key 跨进程只落一次。"""
    if not isinstance(answers, list) or not answers:
        raise LFError("answers 必须是非空列表")
    if len(answers) > 200:
        raise LFError("单次会话最多 200 题")
    top_rubric = _norm_rubric(rubric_scores)
    sessions_path = data.p("ledger", "sessions.jsonl")
    lock_target = data.p("ledger", "sessions.sessionlock")
    key = str(idempotency_key).strip() if idempotency_key else None
    digest = hashlib.sha256(json.dumps([pack, original if original is not None else answers, skill_id, top_rubric],
        sort_keys=True, allow_nan=False, ensure_ascii=False).encode()).hexdigest()
    journal = data.p("ledger", ".committed-session.json")
    with file_lock(lock_target):
        _project_commit(data, journal)
        writes = []
        sessions = read_jsonl(sessions_path)
        if key:
            for rec in sessions:
                if rec.get("_idempotency_key") == key or rec.get("idempotency_key") == key:
                    if rec.get("request_digest") != digest:
                        raise LFError("提交编号已用于不同内容或历史记录，请先核对原回执")
                    result = dict(rec.get("result") or {})
                    result["idempotent"] = True
                    return {"text": f"会话 {result.get('session_id', '?')} 已存在（幂等返回，未重复落账）。",
                            "data": result}
        session_id = f"sess-{len(sessions) + 1:04d}"
        ts = now().isoformat(timespec="seconds")
        open_err = data.open_errors()
        results = []
        counts: dict[str, int] = {}
        total_score = total_max = 0.0
        recorded = 0
        pending_count = 0
        for i, a in enumerate(answers):
            if not isinstance(a, dict) or not a.get("q"):
                raise LFError(f"第 {i} 个作答缺少题号 q")
            qid = str(a["q"])
            q = data.question(qid)
            qp = data.pack_of(q)
            if pack and qp != pack:
                raise LFError(f"{qid} 不属于学科包 {pack}")
            given = a.get("given")
            cause = a.get("cause")
            if cause is not None and cause not in model.CAUSES:
                raise LFError(f"错因只能用固定词表：{', '.join(model.CAUSES)}")
            if _objective(q) and (a.get("score") is not None or a.get("correct") is not None):
                raise LFError("客观题必须提交原始作答，由引擎判分")
            is_pending = False
            score_source = "external" if a.get("score") is not None or a.get("correct") is not None else "deterministic"
            if a.get("score") is not None:
                score = a.get("score")
                if not isinstance(score, (int, float)) or isinstance(score, bool) or not 0 <= score <= 1:
                    raise LFError(f"{qid} 的 score 必须是 0~1")
                score = float(score)
                correct = score >= 0.999
                feedback = "人工/主观评分"
            elif a.get("correct") is not None:
                if not isinstance(a["correct"], bool):
                    raise LFError(f"{qid} 的 correct 必须是布尔值")
                score = 1.0 if a["correct"] else 0.0
                correct = a["correct"]
                feedback = ""
            else:
                if given in (None, "", {}, []):
                    score, correct, feedback = 0.0, False, "未作答"
                else:
                    r = grades[i] if grades is not None else grading.grade(data, q, given)
                    if not r.get("auto"):
                        is_pending = True
                        score, correct, feedback = None, None, "已保存，等待有依据的评审"
                        score_source = "pending"
                    else:
                        score, correct, feedback = float(r["score"]), bool(r["correct"]), r.get("feedback", "")
            rubric = {**top_rubric, **_norm_rubric(a.get("rubric_scores"))}
            sec = a.get("seconds")
            conf = a.get("confidence")
            qversion = _question_version(q)
            attempt_id = f"{session_id}:{i}"
            if is_pending:
                pending_count += 1
                recorded += 1
                pending_id = "pending:" + attempt_id
                event = {"event": "pending", "pending_id": pending_id, "attempt_id": attempt_id,
                         "t": ts, "q": qid, "question_version": qversion, "given": given,
                         "hints_used": int(a.get("hints", 0) or 0), "session_id": session_id,
                         "mode": a.get("mode", "session"), "rubric": q.get("rubric", []),
                         "reference": q.get("answer"), "request_digest": digest}
                writes.append(("review_queue", event))
                results.append({"q": qid, "status": "pending", "score": None,
                                "score_max": q.get("score", 0), "feedback": feedback,
                                "pending_id": pending_id, "question_version": qversion,
                                "given": given, "hints_used": event["hints_used"],
                                "reference": q.get("answer"), "explain": q.get("explain"),
                                "rubric": q.get("rubric", [])})
                continue
            rec = {"t": ts, "attempt_id": attempt_id, "q": qid, "mode": a.get("mode", "session"),
                   "correct": correct, "score": score, "given": given,
                   "question_version": qversion, "score_source": score_source,
                   "hints_used": int(a.get("hints", 0) or 0),
                   "seconds": sec if isinstance(sec, (int, float)) and not isinstance(sec, bool) else None,
                   "confidence": conf if isinstance(conf, (int, float)) and not isinstance(conf, bool) else None,
                   "session_id": session_id}
            if key:
                # Keep the caller key visible on each fact. The projection uses
                # this key as well, making duplicate notifications/order harmless.
                rec["_idempotency_key"] = f"{key}:{session_id}:{i}"
            link = (review_links or {}).get(qid) or {}
            rec.update(link)
            if skill_id:
                rec["skill_id"] = str(skill_id)
            if rubric:
                rec["rubric_scores"] = rubric
            if not _objective(q):
                legacy_review = {"version": 1, "feedback": a.get("feedback", ""),
                                 "breakdown": a.get("breakdown", []), "source": rec["mode"]}
                legacy_review.update(rec.get("review") or {})
                rec["review"] = legacy_review
            writes.append(("attempts", rec))
            if not correct:
                einfo = {"t": ts, "q": qid, "concept": q.get("concept", []),
                         "cause": cause or "pending", "detail": str(a.get("detail", "")),
                         "event": "open", "session_id": session_id}
                writes.append(("errors", einfo))
                open_err[qid] = einfo
                if cause:
                    counts[cause] = counts.get(cause, 0) + 1
            elif qid in open_err:
                writes.append(("errors", {"t": ts, "q": qid, "event": "fix", "session_id": session_id}))
                open_err.pop(qid)
            recorded += 1
            total_score += score * float(q.get("score", 0) or 0)
            total_max += float(q.get("score", 0) or 0)
            results.append({"q": qid, "status": "correct" if correct else "wrong",
                            "score": round(score, 3), "score_max": q.get("score", 0),
                            "feedback": feedback, "cause": cause, "attempt_id": attempt_id,
                            "question_version": qversion, "score_source": score_source,
                            "answer": q.get("answer"), "explain": q.get("explain")})
        receipt = {"receipt_id": session_id, "request_digest": digest, "committed": True,
                   "query": "lf_submission_receipt", "graded": recorded - pending_count,
                   "pending": pending_count}
        result = {"view": "session", "session_id": session_id, "receipt": receipt, "t": ts, "pack": pack,
                  "recorded": recorded, "graded": recorded - pending_count,
                  "pending": pending_count, "results": results,
                  "total_score": round(total_score, 2), "total_max": round(total_max, 2),
                  "causes": counts, "skill_id": skill_id, "rubric_scores": top_rubric or None,
                  "idempotent": False}
        summary = {"t": ts, "session_id": session_id, "pack": pack, "answers": recorded,
                   "total_score": result["total_score"], "total_max": result["total_max"],
                   "causes": counts, "skill_id": skill_id, "result": result,
                   "pending": pending_count}
        if key:
            summary["idempotency_key"] = key
        summary["request_digest"] = digest
        writes.extend(list(extra_writes or []))
        writes.append(("sessions", summary))
        _crash("before_journal")
        atomic_write_text(journal, json.dumps({"id": uuid.uuid4().hex, "writes": writes},
                                              ensure_ascii=False, allow_nan=False))
        _crash("after_journal")
        _project_commit(data, journal)
        _crash("after_commit")
    cause_txt = "；错因 " + "、".join(f"{model.CAUSE_NAMES.get(k, k)}×{v}" for k, v in counts.items()) if counts else ""
    text = (f"会话 {session_id} 已记录 {recorded} 题：{result['total_score']:g}/"
            f"{result['total_max']:g} 分" + cause_txt + "。")
    return {"text": text, "data": result}


def chunk_add(data: Data, pack: str, card: dict) -> dict:
    r = chunklib.add_chunk(data, pack, card)
    return {"text": f"已添加语块卡 {r['id']}（{r['lang']}）：{r['chunk']}", "data": r}


def chunk_review(data: Data, pack: str, count: int = 10) -> dict:
    r = chunklib.review_chunks(data, pack, count=count)
    lines = [f"{pack} 待复习语块 {r['due_count']} 张，本次取 {r['count']} 张："]
    for c in r["chunks"]:
        lines.append(f"- {c['id']} [{c['lang']}] {c['chunk']}（due {c['due']}，难度 {c['review_state']['difficulty']}）")
    return {"text": "\n".join(lines), "data": r}


def chunk_grade(data: Data, pack: str, chunk_id: str, rating: int,
                idempotency_key: str | None = None) -> dict:
    r = chunklib.grade_chunk_review(data, pack, chunk_id, rating, idempotency_key=idempotency_key)
    return {"text": f"语块 {chunk_id} 评分 {r['rating_name']}：稳定度 {r['stability']} 天，"
                    f"{r['due']} 到期。", "data": r}


def diagnostics_tool(data: Data, pack: str, window: int = 5) -> dict:
    traj = diagnostics.compute_trajectory(data, pack, window=window)
    rubric = diagnostics.rubric_profile(data, pack, window=window)
    ab = diagnostics.evaluate_skills_from_ledger(data, pack, seed=42)
    text = (f"{pack} 去偏体检：原始 {traj['observed_accuracy']:.0%} / 标准化 {traj['adjusted_accuracy']:.0%}，"
            f"底线 {traj['rolling_floor']:.0%}，题材偏差 {traj['topic_mix_bias']['direction']}；"
            f"错因 {traj['error_convergence']['status']}；技能 {len(ab['skills'])} 项（"
            f"{sum(1 for x in ab['skills'].values() if x['ab']['conclusion'] == 'winner')} winner）。")
    return {"text": text, "data": {"trajectory": traj, "rubric": rubric, "skills_ab": ab}}


def provenance_audit_tool(data: Data, pack: str) -> dict:
    a = provenance.audit_pack_provenance(data, pack)
    text = (f"{pack} 来源审计：{a['total']} 条 / {a['unique_sources']} 独立来源，"
            f"完整性 {a['integrity_score']:.2f}；未核验 {a['unverified_count']}，"
            f"降级 {a['downgraded_count']}，商业 {a['commercial_count']}。")
    return {"text": text, "data": {
        "pack": pack, "total": a["total"], "unique_sources": a["unique_sources"],
        "by_source_type": a["by_source_type"], "unverified_count": a["unverified_count"],
        "downgraded_entries": a["downgraded_entries"], "commercial_count": a["commercial_count"],
        "with_counter_evidence": a["with_counter_evidence"], "integrity_score": a["integrity_score"],
        "conflict_groups": a["conflict_groups"]}}


def skill_ab_tool(data: Data, pack: str, seed: int = 42) -> dict:
    r = diagnostics.evaluate_skills_from_ledger(data, pack, seed=seed)
    winners = [k for k, v in r["skills"].items() if v["ab"]["conclusion"] == "winner"]
    text = (f"{pack} 技能 A/B：{len(r['skills'])} 项，winner {len(winners)} 项"
            + (f"（{', '.join(winners)}）" if winners else "") + "；Holm 校正 alpha=0.05。")
    return {"text": text, "data": r}


def sandbox_verify_tool(data: Data, kind: str, code: str | None = None, command: str | None = None,
                        test_cases: list | None = None, fixture_files=None,
                        expected_stdout: str = "", timeout_s: float = 2.0,
                        max_output_bytes: int = 8192, max_mem_mb: int = 128) -> dict:
    if kind == "python":
        r = sandbox.run_python_check(code or "", test_cases or [], timeout_s=timeout_s,
                                     max_output_bytes=max_output_bytes, max_mem_mb=max_mem_mb)
    elif kind == "shell":
        r = sandbox.run_shell_check(command or "", fixture_files or {}, expected_stdout,
                                    timeout_s=timeout_s, max_output_bytes=max_output_bytes)
    else:
        raise LFError("kind 只能是 python / shell")
    text = (f"沙箱 {kind}：{'通过' if r['correct'] else '未通过'} "
            f"{r['passed_cases']}/{r['total_cases']}"
            + (f"（拦截：{r['blocked_reason']}）" if r.get("blocked_reason") else "")
            + (f"（错误：{r['error']}）" if r.get("error") else ""))
    return {"text": text, "data": r}


def doctor_tool(data: Data, pack: str | None = None) -> dict:
    return doctor_mod.doctor_tool(data, pack)


def migrate_tool(data: Data, dry_run: bool = True, backup: bool = False) -> dict:
    r = migration.migrate(data.root, dry_run=dry_run, backup=backup)
    return {"text": (f"迁移{'预检' if dry_run else '完成'}：v{r['from_version']} → v{r['to_version']}，"
                     f"补齐经验 {r['experiences_updated']} 条。"), "data": r}


def repair_jsonl_tool(data: Data, path: str, dry_run: bool = True) -> dict:
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = data.root / p
    real = p.resolve()
    try:
        real.relative_to(data.root.resolve())
    except ValueError as e:
        raise LFError("repair-jsonl 只允许数据仓库内的路径") from e
    r = repair_jsonl(real, dry_run=dry_run)
    return {"text": (f"JSONL {'预检' if dry_run else '修复'}：合法 {r['valid_lines']} / "
                     f"隔离 {r['invalid_lines']} 行。"), "data": r}


# ---------------------------------------------------------------- v3 Round2 工具

def curation_search_tool(data: Data, pack: str | None = None, concept: str | None = None,
                         task_type: str = "final_exam", goal: str | None = None,
                         level: str | None = None, limit: int = 10) -> dict:
    r = curation.search_resources(data, pack=pack, concept=concept, task_type=task_type,
                                  goal=goal, level=level, limit=limit)
    return {"text": f"策展检索：{r['count']}/{r['total']} 条（{task_type}）；三级核查与来源优先级已生效。", "data": r}


def curation_register_tool(data: Data, pack: str, resource: dict) -> dict:
    r = curation.register_resource(data, pack, resource)
    return {"text": f"资源已登记：{r['id']}（{r['verification']}）", "data": r}


def curation_verify_tool(data: Data, resource: dict, pack: str | None = None) -> dict:
    r = curation.verify_resource(data, resource, pack=pack)
    return {"text": f"核查结果：{r['verification']}；{r.get('verification_reason', '')}", "data": r}


def curation_recommend_tool(data: Data, pack: str | None = None, concept: str | None = None,
                            task_type: str = "final_exam", limit: int = 5) -> dict:
    r = curation.recommend_resources(data, pack=pack, concept=concept, task_type=task_type, limit=limit)
    return {"text": f"推荐 {len(r['recommendation'])} 条原始资源；不使用播放量作为优先级。", "data": r}


def media_capabilities_tool(data: Data) -> dict:
    r = media_protocol.list_capabilities()
    return {"text": f"教学媒介能力 {r['count']} 项；适配器均为可选/桩，不伪造产物。", "data": r}


def media_invoke_tool(data: Data, capability: str, params: dict | None = None, approved: bool = False) -> dict:
    r = media_protocol.invoke(data, capability, params or {}, approved=approved)
    return {"text": f"媒介能力 {capability} 已执行；结果见 data。", "data": r}


def render_interactive_tool(data: Data, session_id: str, pack: str | None = None,
                            envelope: dict | None = None) -> dict:
    if not isinstance(envelope, dict):
        raise LFError("envelope 必须是对象")
    r = ui_bridge.publish_component(data, session_id, envelope, pack=pack)
    return {"text": f"声明式组件已下发到会话 {session_id}（{r['event_id']}）。", "data": r}


def ui_action_tool(data: Data, session_id: str, action: dict, idempotency_key: str | None = None) -> dict:
    r = ui_bridge.submit_action(data, session_id, action, idempotency_key=idempotency_key)
    return {"text": f"用户动作已回传：{r['action']['type']}（{r['action']['id']}）。", "data": r}


def ui_poll_tool(data: Data, session_id: str, after: int | None = None, limit: int = 50) -> dict:
    r = ui_bridge.poll_actions(data, session_id, after=after, limit=limit)
    return {"text": f"会话 {session_id} 有 {r['count']} 个待处理动作。", "data": r}


def ui_state_tool(data: Data, session_id: str) -> dict:
    r = ui_bridge.session_state(data, session_id)
    return {"text": f"会话 {session_id}：组件 {len(r['components'])} 个、动作 {len(r['actions'])} 个。", "data": r}


def human_skill_decision_tool(data: Data, pack: str, bottleneck: str | None = None,
                              cause: str | None = None, task_type: str = "final_exam",
                              preferences: dict | None = None) -> dict:
    r = human_skill.runtime_decision(data, pack, bottleneck=bottleneck, cause=cause,
                                     task_type=task_type, preferences=preferences)
    return {"text": f"Human Skill 决策：{r['method']['name']}（{r['method']['skill_id']} v{r['method']['version']}）。", "data": r}


def skill_proposal_tool(data: Data, pack: str, skill_id: str, proposal: dict) -> dict:
    r = human_skill.propose_skill_improvement(data, pack, skill_id, proposal)
    return {"text": f"改进提案 {r['id']} 已生成（待审阅，不自动应用）。", "data": r}


def skill_proposals_tool(data: Data, pack: str) -> dict:
    r = human_skill.list_skill_proposals(data, pack)
    return {"text": f"{pack} 有 {r['count']} 个 Skill 改进提案。", "data": r}


def skill_proposal_review_tool(data: Data, pack: str, proposal_id: str, accept: bool,
                               reviewer_note: str = "") -> dict:
    r = human_skill.review_skill_proposal(data, pack, proposal_id, accept=accept,
                                          reviewer_note=reviewer_note)
    return {"text": f"提案 {proposal_id} 已{('接受' if accept else '拒绝')}（历史保留，可回滚）。", "data": r}


def script_tool(data: Data, pack: str, scenario: str | None = None,
                task_type: str | None = None, preferences: dict | None = None) -> dict:
    r = teaching_scripts.build_script(data, pack, scenario, task_type=task_type, preferences=preferences)
    return {"text": f"{r['title']}：{r['turn_count']} 轮渐进剧本（含资源策展/交互/变式/迁移）。", "data": r}


def external_grade_tool(data: Data, q: str, score: float, given: str = "",
                        cause: str | None = None, feedback: str = "",
                        breakdown: list | None = None, idempotency_key: str | None = None,
                        pending_id: str = "") -> dict:
    if not isinstance(score, (int, float)) or isinstance(score, bool) or not 0 <= score <= 1:
        raise LFError("score 必须是 0~1 的得分率")
    candidates = [row for row in review_queue(data) if row["q"] == q]
    if pending_id:
        pending = next((row for row in candidates if row["pending_id"] == pending_id), None)
        if pending is None:
            raise LFError("指定待评记录不存在、已处理或不属于当前题目")
    else:
        if len(candidates) > 1:
            raise LFError("同一题目有多条待评记录，必须指定 pending_id，避免批错作答")
        pending = candidates[-1] if candidates else None
    if pending and not given:
        given = pending.get("given") or ""
    review_id = "review:" + uuid.uuid4().hex
    review = {"event": "graded", "review_id": review_id, "q": q, "score": float(score),
              "source": "external-ai", "feedback": feedback, "basis": {"breakdown": breakdown or []},
              "pending_id": pending.get("pending_id") if pending else None, "status": "active",
              "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    extra, links = [("reviews", review)], {q: {"review": review}}
    if pending:
        extra.insert(0, ("review_queue", {"event": "graded", "pending_id": pending["pending_id"],
                                         "review_id": review_id, "q": q}))
        links[q].update(pending_id=pending["pending_id"], question_version=pending["question_version"])
    r = _log_session(data, [{"q": q, "score": float(score), "given": given, "mode": "external-ai",
                             "cause": cause, "feedback": feedback, "breakdown": breakdown or []}],
                     idempotency_key=idempotency_key, extra_writes=extra, review_links=links)
    data_out = dict(r["data"])
    data_out["breakdown"] = breakdown or []
    actual_review_id = review_id
    if data_out.get("idempotent"):
        attempt_id = next((x.get("attempt_id") for x in data_out.get("results", []) if x.get("q") == q), None)
        original = next((a for a in read_jsonl(data.p("ledger", "attempts.jsonl"))
                         if a.get("attempt_id") == attempt_id), None)
        actual_review_id = (original or {}).get("review", {}).get("review_id", review_id)
    data_out["review_id"] = actual_review_id
    actual_pending_id = pending.get("pending_id") if pending else None
    if data_out.get("idempotent") and original:
        actual_pending_id = original.get("pending_id", actual_pending_id)
    data_out["pending_id"] = actual_pending_id
    return {"text": f"外部 AI 批改已入账：{q} 得分率 {score:.0%}。" + r["text"], "data": data_out}


def acp_status_tool(data: Data) -> dict:
    from . import acp_bridge
    return {"text": "ACP 本地桥可用（stdio / HTTP /acp）；MCP 配置可注入外部宿主。",
            "data": {"protocolVersion": acp_bridge.PROTOCOL_VERSION,
                     "mcpServers": {"learnforge": acp_bridge._mcp_config(data)}}}

# ---------------------------------------------------------------- 工具清单

S = lambda **p: {"type": "object", "properties": p}  # noqa: E731
STR, INT, NUM, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}

TOOLS = journeys.tools() + [
    {"name": "lf_sync", "fn": sync_api31.sync,
     "description": "离线草稿、发送待确认、保存、冲突差异、选择/另存、游标与存储恢复。",
     "schema": {"type": "object", "required": ["client_id", "workspace_id", "learner_id", "goal_id", "action"],
                "properties": {"client_id": STR, "workspace_id": STR, "learner_id": STR, "goal_id": STR,
                               "action": STR, "value": {}}}},
    {"name": "lf_sync_link", "fn": sync_api31.link,
     "description": "创建、解析或续期绑定仓库/学习者/目标/任务版本的安全文本链接。",
     "schema": {"type": "object", "required": ["client_id", "workspace_id", "learner_id", "goal_id", "action"],
                "properties": {"client_id": STR, "workspace_id": STR, "learner_id": STR, "goal_id": STR,
                               "action": STR, "value": {}}}},
    {"name": "lf_model_context", "fn": stream_api31.context,
     "description": "构建有界、脱敏、当前问题仅出现一次的模型上下文与发送清单。",
     "schema": {"type": "object", "required": ["goal", "question"], "properties": {
         "goal": {}, "question": {}, "history": {"type": "array", "items": {"type": "object"}},
         "materials": {"type": "array", "items": {}}, "submitted": BOOL,
         "grading_receipt": {"type": "object"}, "session_id": STR, "request_id": STR, "turn_id": STR}}},
    {"name": "lf_model_validate", "fn": stream_api31.validate,
     "description": "完整组件批次或用户动作白名单校验；半截组件不产生副作用。",
     "schema": {"type": "object", "required": ["kind", "payload"], "properties": {
         "kind": STR, "payload": {}, "submitted": BOOL}}},
    {"name": "lf_artifact", "fn": evidence_api31.artifact,
     "description": "拥有者隔离的作品版本、预览、替换、评审、引用、撤回、导出和再导入。",
     "schema": {"type": "object", "required": ["owner", "action"], "properties": {
         "owner": STR, "action": STR, "artifact_id": STR, "value": {}}}},
    {"name": "lf_evidence", "fn": evidence_api31.evidence,
     "description": "即时订正、延迟独立复测、陌生迁移、提交和撤回；提前/提示/逾期不伪造独立成功。",
     "schema": {"type": "object", "required": ["owner", "action", "task_id"], "properties": {
         "owner": STR, "action": STR, "task_id": STR, "value": {}}}},
    {"name": "lf_photography", "fn": evidence_api31.photography,
     "description": "摄影预测、对照、反光边界和下次条件；不声称读取未读取的图片。",
     "schema": {"type": "object", "required": ["owner", "workflow_id", "action"], "properties": {
         "owner": STR, "workflow_id": STR, "action": STR, "value": {}}}},
    {"name": "lf_german_evidence", "fn": evidence_api31.german,
     "description": "分别记录德语拼写、听辨、表达和发音证据；无声/仅合成不补造发音成绩。",
     "schema": {"type": "object", "required": ["owner", "action"], "properties": {"owner": STR, "action": STR, "value": {}}}},
    {"name": "lf_timing", "fn": evidence_api31.timing,
     "description": "找资料、等待和实际练习分段计时；暂停/后台/离线/多端重叠可核对。",
     "schema": {"type": "object", "required": ["owner", "action"], "properties": {"owner": STR, "action": STR, "value": {}}}},
    {"name": "lf_evidence_timeline", "fn": evidence_api31.timeline,
     "description": "作品、方法证据、复测、领域表现和计时的统一时间线与可比分母。",
     "schema": S(owner=STR)},
    {"name": "lf_sql_task", "fn": lambda data: {"text": "SQL 真实双数据集练习", "data": sql31.task(_cases())},
     "description": "返回 SQL 练习与边界规则，不泄露参考查询。", "schema": S()},
    {"name": "lf_sql_evaluate", "fn": lambda data, given, request_id, instruction_budget=200000: {"text": "SQL 已执行", "data": sql31.evaluate(data, _cases(), given, request_id, instruction_budget)},
     "description": "真实 SQLite 双数据集评估只读 SQL，返回最小反例和超时恢复；不同等价写法可接受。",
     "schema": {"type": "object", "required": ["given", "request_id"], "properties": {
         "given": STR, "request_id": STR, "instruction_budget": INT}}},
    {"name": "lf_experience_material", "fn": experience_api31.material,
     "description": "从本地材料建立带来源哈希和段落/时间定位的资料图；资料指令只作文本。",
     "schema": {"type": "object", "required": ["material"], "properties": {"material": {}, "root": STR}}},
    {"name": "lf_experience_claim", "fn": experience_api31.claim,
     "description": "登记/审阅主张、记录失败复盘、查询独立支持或来源报告。action=add/review/failure/support/report。",
     "schema": {"type": "object", "required": ["action", "value"], "properties": {"action": STR, "value": {"type": "object"}}}},
    {"name": "lf_experience_method", "fn": experience_api31.method,
     "description": "Human Skill 草案、人工审阅、发布、撤回、回滚和列表。",
     "schema": {"type": "object", "required": ["action"], "properties": {"action": STR, "method_id": STR, "value": {"type": "object"}}}},
    {"name": "lf_experience_recommend", "fn": experience_api31.recommend,
     "description": "按当前学习者、卡点、材料和预算推荐可执行方法，返回 impression_id；展示不算采用。",
     "schema": {"type": "object", "required": ["learner", "task"], "properties": {
         "learner": {"type": "object"}, "task": {}, "budget_minutes": NUM, "bottleneck": STR,
         "method_id": STR, "record": BOOL}}},
    {"name": "lf_experience_compare", "fn": experience_api31.compare,
     "description": "同一学习者/题目/预算比较先自己试与示例渐隐的首步、提示顺序和后续动作，不做效果推断。",
     "schema": {"type": "object", "required": ["learner", "task"], "properties": {
         "learner": {"type": "object"}, "task": {}, "budget_minutes": NUM, "bottleneck": STR}}},
    {"name": "lf_experience_override", "fn": experience_api31.override,
     "description": "手动改选或撤销方法选择；被撤回方法不会继续生效。",
     "schema": {"type": "object", "required": ["action", "value"], "properties": {"action": STR, "value": {"type": "object"}}}},
    {"name": "lf_experience_step", "fn": experience_api31.step,
     "description": "记录真实完成/失败/通过的步骤；独立检查需要新证据，重复 request_id 不重复采用。",
     "schema": {"type": "object", "required": ["impression_id", "step_id", "outcome", "request_id"], "properties": {
         "impression_id": STR, "step_id": STR, "outcome": STR, "request_id": STR, "learner_id": STR,
         "hints_used": INT, "minutes": NUM, "evidence": {}, "note": STR}}},
    {"name": "lf_experience_adoption", "fn": experience_api31.adoption,
     "description": "区分推荐展示、实际采用和独立验证；单个学习者结果不推广为普遍结论。",
     "schema": S(learner_id=STR)},
    {"name": "lf_capability_start", "fn": learning31.start,
     "description": "无学科包目标生成动态能力地图和立即可做任务；可给 known_parts/minutes/materials/success_criterion/capabilities/goal_id。",
     "schema": {"type": "object", "required": ["goal"], "properties": {
         "goal": STR, "known_parts": {"type": "array", "items": {}}, "minutes": INT,
         "materials": {"type": "array", "items": {}}, "success_criterion": STR,
         "capabilities": {"type": "array", "items": {}}, "goal_id": STR,
         "preferences": {"type": "object"}}}},
    {"name": "lf_capability_status", "fn": learning31.status,
     "description": "读取能力地图、分支证据和下一步。", "schema": S(goal_id=STR)},
    {"name": "lf_capability_edit", "fn": learning31.edit,
     "description": "局部调整能力地图：revise_criterion/skip_known/split/merge/add_prerequisite/pause/resume/revise_budget/material_loss/record_result/failed_retest/counterexample。",
     "schema": {"type": "object", "required": ["goal_id", "action"], "properties": {
         "goal_id": STR, "action": STR, "capability_id": STR, "value": {}}}},
    {"name": "lf_capability_pack", "fn": learning31.pack,
     "description": "实际练习后提升临时目标为可复用包：preview/promote/import/rollback/export；公开导出排除个人作答与偏好。",
     "schema": {"type": "object", "required": ["goal_id", "action", "pack_id"], "properties": {
         "goal_id": STR, "action": STR, "pack_id": STR, "value": {}}}},
    {"name": "lf_quiz", "fn": quiz, "ui": True,
     "description": "出一组题（默认是诊断卷里还没做的前 10 题），在界面里显示为可作答的题卡。答案不会下发，提交后由引擎判分。"
                    "pack：os / db / cn / co / compiler / ds 或任意自定义学科包；paper：试卷名，默认 diag。",
     "schema": S(pack=STR, paper=STR, concept=STR, count=INT, only_new=BOOL,
                 ids={"type": "array", "items": STR})},
    {"name": "lf_practice", "fn": practice, "ui": True,
     "description": "按今日复习建议挑一组题（未订正的错题优先），显示为题卡。",
     "schema": S(pack=STR, minutes=INT)},
    {"name": "lf_dashboard", "fn": dashboard, "ui": True,
     "description": "今日复习建议 + 各章掌握度 + 错因分布，显示为面板。用户问“今天学什么”“我准备得怎么样”时调用。"
                    "不催促、不设提醒。",
     "schema": S(pack=STR, minutes=INT)},
    {"name": "lf_submit", "fn": submit, "visibility": ["model", "app"],
     "description": "提交作答并判分、记账。answers：[{q: 题号, given: 作答, hints: 用了几级提示, seconds, confidence}]。"
                    "计算题的 given 用对象，键名照题目的 answer_keys；多空填空用 | 分隔。主观题会返回 rubric 待你批改。",
     "schema": {"type": "object", "required": ["answers"], "properties": {"idempotency_key": STR, "answers": {"type": "array", "items": {
         "type": "object", "required": ["q"], "properties": {"q": STR, "given": {}, "hints": INT,
                                                              "seconds": INT, "confidence": NUM}}}}}},
    {"name": "lf_hint", "fn": hint, "visibility": ["model", "app"],
     "description": "取某题的第 level 级提示（1~3）。三级提示用完才给答案。",
     "schema": {"type": "object", "required": ["q"], "properties": {"q": STR, "level": INT}}},
    {"name": "lf_tag_error", "fn": tag_error, "visibility": ["model", "app"],
     "description": "给答错的题记错因。cause 只能是 concept / confusion / reading / calc / procedure / time / format；"
                    "detail 写一句具体到步骤的话。",
     "schema": {"type": "object", "required": ["q", "cause"], "properties": {"q": STR, "cause": STR, "detail": STR}}},
    {"name": "lf_grade_subjective", "fn": grade_subjective,
     "description": "记录你按 rubric 批改主观题的结果。score 是 0~1 的得分率；满分自动关闭未订正错题，没满分时给 cause 和 detail。",
     "schema": {"type": "object", "required": ["q", "score"],
                "properties": {"q": STR, "score": NUM, "given": STR, "cause": STR, "detail": STR, "feedback": STR,
                               "pending_id": STR, "idempotency_key": STR}}},
    {"name": "lf_submission_snapshot", "fn": submission_snapshot_tool,
     "description": "在同一提交锁内恢复并查询回执、有效成绩、待评、错题与进度；可按 session_id 或幂等键核账。",
     "schema": S(session_id=STR, idempotency_key=STR)},
    {"name": "lf_recover_submissions", "fn": recover_submissions_tool,
     "description": "重放未完成的提交日志；重复恢复和乱序通知不会二次计分。", "schema": S()},
    {"name": "lf_review_update", "fn": review_revision,
     "description": "追加评审改判、撤销或争议事件，不重写原始作答。action=revise/revoke/dispute。",
     "schema": {"type": "object", "required": ["review_id", "action"],
                "properties": {"review_id": STR, "action": STR, "score": NUM, "feedback": STR,
                               "basis": {"type": "object"}, "reason": STR, "idempotency_key": STR}}},
    {"name": "lf_review_history", "fn": review_history_tool,
     "description": "查询初次评审、改判、撤销和争议的完整历史。", "schema": S(review_id=STR)},
    {"name": "lf_rebuild_derived", "fn": rebuild_derived_tool,
     "description": "从 JSONL 持久事实重建派生索引，并核对有效成绩、错题、进度及每文件逐值等价。",
     "schema": S()},
    {"name": "lf_explain_context", "fn": explain_context,
     "description": "讲题前调用：返回题目、参考答案、解析、用户的作答和验算器的逐步过程。讲解以它为准，不要心算。",
     "schema": {"type": "object", "required": ["q"], "properties": {"q": STR}}},
    {"name": "lf_calc", "fn": calc,
     "description": "调用确定性验算器（OS/DB/CN/CO/Compiler/DS 共 60+ 算子），返回精确结果和逐步过程。",
     "schema": {"type": "object", "required": ["name"], "properties": {"name": STR, "args": {"type": "object"}}}},
    {"name": "lf_add_question", "fn": add_question,
     "description": "把一道新题入库（需先通过验算与盲测防撞校验）。计算题带 verify 字段会自动验算。",
     "schema": {"type": "object", "required": ["question"], "properties": {"question": {"type": "object"}}}},
    {"name": "lf_book_find", "fn": book_find,
     "description": "在已导入的教材里按关键词检索，返回页码和片段。",
     "schema": {"type": "object", "required": ["pack", "query"], "properties": {"pack": STR, "query": STR, "k": INT}}},
    # ---- v0.3 / v1.0 新增三端共享工具 ----
    {"name": "lf_packs", "fn": list_packs, "visibility": ["model", "app"],
     "description": "列出当前数据仓库已安装的所有学科包及知识点/题库/经验/技能数量。",
     "schema": S()},
    {"name": "lf_ingest", "fn": ingest_tool, "visibility": ["model", "app"],
     "description": "真题批量校验与原子入库（默认 dry_run=True 只预检不写盘；严禁读 holdout 原文）。",
     "schema": {"type": "object", "required": ["records"],
                "properties": {"records": {"type": "array", "items": {"type": "object"}},
                               "pack": STR, "source": STR, "paper": STR,
                               "dry_run": BOOL, "allow_near_dup": BOOL, "atomic": BOOL}}},
    {"name": "lf_dedup", "fn": dedup_tool, "visibility": ["model", "app"],
     "description": "对单道候选题目做同构指纹查重与盲测单向索引防撞检查。",
     "schema": {"type": "object", "required": ["question"],
                "properties": {"question": {"type": "object"}, "threshold": NUM}}},
    {"name": "lf_blueprint", "fn": blueprint_tool, "visibility": ["model", "app"],
     "description": "统计学科包分值权重、题量权重与覆盖缺口（排除生成题与盲测卷）。",
     "schema": {"type": "object", "required": ["pack"],
                "properties": {"pack": STR, "include_seed": BOOL, "write": BOOL}}},
    {"name": "lf_gen", "fn": gen_tool, "ui": True, "visibility": ["model", "app"],
     "description": "按蓝图最大余数槽位参数化生成可验算新题（返回前自动剥离答案与提示正文）。",
     "schema": {"type": "object", "required": ["pack"],
                "properties": {"pack": STR, "count": INT, "concepts": {"type": "array", "items": STR},
                               "types": {"type": "array", "items": STR}, "seed": INT,
                               "save": BOOL, "paper": STR}}},
    {"name": "lf_study_plan", "fn": study_plan_tool, "visibility": ["model", "app"],
     "description": "Human Skill 通用学习规划：融合前人高证据经验、瓶颈诊断、个人技能与 FSRS+DAG 拓扑学习序列。",
     "schema": {"type": "object", "required": ["pack"],
                "properties": {"pack": STR, "minutes": INT}}},
    {"name": "lf_skill_add_exp", "fn": skill_add_exp_tool, "visibility": ["model", "app"],
     "description": "录入一条前人经验/资源/方法/技巧/避坑教训到 packs/<pack>/experiences.jsonl。",
     "schema": {"type": "object", "required": ["pack", "entry"],
                "properties": {"pack": STR, "entry": {"type": "object"}}}},
    {"name": "lf_skill_compile", "fn": skill_compile_tool, "visibility": ["model", "app"],
     "description": "将筛选后的经验封装为带递增版本号的可执行个人技能卡。",
     "schema": {"type": "object", "required": ["pack", "skill"],
                "properties": {"pack": STR, "skill": {"type": "object"}}}},
    {"name": "lf_skill_feedback", "fn": skill_feedback_tool, "visibility": ["model", "app"],
     "description": "记录个人技能实测结果，计算 0~1 效用分并更新技能状态。",
     "schema": {"type": "object", "required": ["pack", "skill_id", "outcome"],
                "properties": {"pack": STR, "skill_id": STR, "outcome": {"type": "object"}}}},
    {"name": "lf_skill_rollback", "fn": skill_rollback_tool, "visibility": ["model", "app"],
     "description": "无损回滚技能卡到指定历史版本。",
     "schema": {"type": "object", "required": ["pack", "skill_id", "version"],
                "properties": {"pack": STR, "skill_id": STR, "version": INT}}},
    {"name": "lf_notebooklm_export", "fn": notebooklm_export_tool, "visibility": ["model", "app"],
     "description": "导出指定学科包的 Google NotebookLM 离线知识包（Markdown 源文档 + manifest.json，零盲测泄露）。",
     "schema": {"type": "object", "required": ["pack"],
                "properties": {"pack": STR, "out_dir": STR, "include_experiences": BOOL,
                               "include_book_toc": BOOL, "include_error_summary": BOOL}}},
    {"name": "lf_notebooklm_import", "fn": notebooklm_import_tool, "visibility": ["model", "app"],
     "description": "解析 NotebookLM 导出的研读摘要/学习指南/FAQ 并校验去重回流至 experiences.jsonl（默认 dry_run=True）。",
     "schema": {"type": "object", "required": ["pack", "bundle_path"],
                "properties": {"pack": STR, "bundle_path": STR, "dry_run": BOOL}}},
    {"name": "lf_notebooklm_status", "fn": notebooklm_status_tool, "visibility": ["model", "app"],
     "description": "检查 Google NotebookLM 适配层状态（offline / cli，离线优先优雅回退）。",
     "schema": S(mode=STR)},
    {"name": "lf_gather", "fn": gather_tool, "visibility": ["model", "app"],
     "description": "Human Skill 宽收集：录入多模态资料（video/audio/podcast/anki/repo/paper/text）与前人经验到 raw 池。",
     "schema": {"type": "object", "required": ["pack", "item"],
                "properties": {"pack": STR, "item": {"type": "object"}}}},
    {"name": "lf_distill", "fn": distill_tool, "visibility": ["model", "app"],
     "description": "Human Skill 漏斗压缩：去重聚类、过滤低证据噪音并产出核心方法、避坑清单与多模态播放列表。",
     "schema": {"type": "object", "required": ["pack"],
                "properties": {"pack": STR, "min_evidence": STR, "promote": BOOL}}},
    {"name": "lf_import_syllabus", "fn": import_syllabus_tool, "visibility": ["model", "app"],
     "description": "从 Markdown 大纲一键新建或更新任意学科包（自动解析 [core|exam_only|lookup] 价值分层与前置依赖）。",
     "schema": {"type": "object", "required": ["pack", "syllabus_text"],
                "properties": {"pack": STR, "syllabus_text": STR, "name": STR, "domain": STR, "dry_run": BOOL}}},
    {"name": "lf_set_tier", "fn": set_tier_tool, "visibility": ["model", "app"],
     "description": "设置指定知识点的长期价值分层：core（核心主干）/ exam_only（应试速通）/ lookup（现查索引）。",
     "schema": {"type": "object", "required": ["pack", "concept_id", "tier"],
                "properties": {"pack": STR, "concept_id": STR, "tier": STR, "lookup_note": STR}}},
    # ---- v2.0 MCP-first 工具 ----
    {"name": "lf_briefing", "fn": briefing, "visibility": ["model", "app"],
     "description": "≤300 字零上下文交接简报：目标倒计时、滚动底线与去偏提示、Top3 错因、技能 A/B、待复习语块与来源告警。严禁 holdout 明细。",
     "schema": S(pack=STR, max_chars=INT)},
    {"name": "lf_log_session", "fn": log_session, "visibility": ["model", "app"],
     "description": "一次提交多题并确定性判分记账；支持 idempotency_key、skill_id、rubric_scores 与固定错因词表校验。",
     "schema": {"type": "object", "required": ["answers"],
                "properties": {"answers": {"type": "array", "items": {"type": "object"}},
                               "pack": STR, "skill_id": STR,
                               "rubric_scores": {"type": "object"},
                               "idempotency_key": STR}}},
    {"name": "lf_chunk_add", "fn": chunk_add, "visibility": ["model", "app"],
     "description": "新增语言语块卡（德语 article/plural/case_hint，英语 paraphrases/register/collocations，audio_ref 时间戳校验）。",
     "schema": {"type": "object", "required": ["pack", "card"],
                "properties": {"pack": STR, "card": {"type": "object"}}}},
    {"name": "lf_chunk_review", "fn": chunk_review, "visibility": ["model", "app"],
     "description": "按 FSRS-4.5 到期排期返回待复习语块卡（难度排序）。",
     "schema": {"type": "object", "required": ["pack"], "properties": {"pack": STR, "count": INT}}},
    {"name": "lf_chunk_grade", "fn": chunk_grade, "visibility": ["model", "app"],
     "description": "给语块卡评分 1~4（Again/Hard/Good/Easy）；支持 idempotency_key 幂等落账。",
     "schema": {"type": "object", "required": ["pack", "chunk_id", "rating"],
                "properties": {"pack": STR, "chunk_id": STR, "rating": INT,
                               "idempotency_key": STR}}},
    {"name": "lf_diagnostics", "fn": diagnostics_tool, "visibility": ["model", "app"],
     "description": "去偏波动体检 + 多维 Rubric + 技能分层 A/B（只读汇总，不读 holdout 原文）。",
     "schema": {"type": "object", "required": ["pack"], "properties": {"pack": STR, "window": INT}}},
    {"name": "lf_provenance_audit", "fn": provenance_audit_tool, "visibility": ["model", "app"],
     "description": "来源硬审计：独立来源计票、降级原因、商业来源、完整性评分与反证冲突图谱。",
     "schema": {"type": "object", "required": ["pack"], "properties": {"pack": STR}}},
    {"name": "lf_skill_ab", "fn": skill_ab_tool, "visibility": ["model", "app"],
     "description": "从真实账本反算技能效用，分层 Bootstrap + Holm-Bonferroni 给出 winner/inconclusive 与生命周期建议。",
     "schema": {"type": "object", "required": ["pack"], "properties": {"pack": STR, "seed": INT}}},
    {"name": "lf_sandbox_verify", "fn": sandbox_verify_tool, "visibility": ["model", "app"],
     "description": "运行受限 Python 代码或 Shell 管道（AST+OS 隔离），返回 correct/blocked_reason/results。",
     "schema": {"type": "object", "required": ["kind"],
                "properties": {"kind": STR, "code": STR, "command": STR,
                               "test_cases": {"type": "array", "items": {"type": "object"}},
                               "fixture_files": {"type": "object"}, "expected_stdout": STR,
                               "timeout_s": NUM, "max_output_bytes": INT, "max_mem_mb": INT}}},
    {"name": "lf_doctor", "fn": doctor_tool, "visibility": ["model", "app"],
     "description": "数据仓库运行体检：schema、索引与 JSONL 一致性、本地来源 SHA-256、沙箱自检、语块校验、holdout 零触碰。",
     "schema": S(pack=STR)},
    {"name": "lf_migrate", "fn": migrate_tool, "visibility": ["model", "app"],
     "description": "v1.1→v2.0 无损幂等迁移（写入版本、补齐审计字段、初始化索引）；绝不读 holdout。",
     "schema": S(dry_run=BOOL, backup=BOOL)},
    {"name": "lf_repair_jsonl", "fn": repair_jsonl_tool, "visibility": ["model", "app"],
     "description": "修复损坏 JSONL：BOM/NUL/截断/非法行隔离到 ledger/quarantine，合法记录零丢失；dry_run 严格只读。",
     "schema": {"type": "object", "required": ["path"],
                "properties": {"path": STR, "dry_run": BOOL}}},
]

V3_TOOLS = [
    # ---- v3 Round2：策展 / 媒介 / 会话 / ACP / Human Skill ----
    {"name": "lf_curation_search", "fn": curation_search_tool, "visibility": ["model", "app"],
     "description": "按学科/知识点/任务类型检索优质外部与本地资源；三级核查状态不可伪造，播放量不参与优先级。",
     "schema": S(pack=STR, concept=STR, task_type=STR, goal=STR, level=STR, limit=INT)},
    {"name": "lf_curation_register", "fn": curation_register_tool, "visibility": ["model", "app"],
     "description": "登记一条资源；verified_original 必须有原文摘录/时间戳或本地原文，网络资源离线不可伪造原件。",
     "schema": {"type": "object", "required": ["pack", "resource"],
                "properties": {"pack": STR, "resource": {"type": "object"}}}},
    {"name": "lf_curation_verify", "fn": curation_verify_tool, "visibility": ["model", "app"],
     "description": "核查资源证据并返回三级状态、拒绝/降级原因；不信任调用方自报布尔。",
     "schema": {"type": "object", "required": ["resource"],
                "properties": {"resource": {"type": "object"}, "pack": STR}}},
    {"name": "lf_curation_recommend", "fn": curation_recommend_tool, "visibility": ["model", "app"],
     "description": "按任务来源优先级推荐原始资源，优先官方/论文/真题，商业软文降权。",
     "schema": S(pack=STR, concept=STR, task_type=STR, limit=INT)},
    {"name": "lf_media_capabilities", "fn": media_capabilities_tool, "visibility": ["model", "app"],
     "description": "发现 8 项教学媒介能力及可选适配器状态（stub/optional，不伪造产物）。",
     "schema": S()},
    {"name": "lf_media_invoke", "fn": media_invoke_tool, "visibility": ["model", "app"],
     "description": "调用教学媒介能力（find/verify/recommend/render/generate/register），含参数 Schema 与权限声明。",
     "schema": {"type": "object", "required": ["capability"],
                "properties": {"capability": STR, "params": {"type": "object"}, "approved": BOOL}}},
    {"name": "lf_render_interactive", "fn": render_interactive_tool, "visibility": ["model", "app"],
     "description": "向本地会话/独立工作台下发声明式 GenUI 组件；外部宿主可用 SSE ui_component 事件同步展示。",
     "schema": {"type": "object", "required": ["session_id", "envelope"],
                "properties": {"session_id": STR, "pack": STR, "envelope": {"type": "object"}}}},
    {"name": "lf_ui_action", "fn": ui_action_tool, "visibility": ["model", "app"],
     "description": "外部宿主把用户真实操作回传本地 UI 会话（幂等键防重放）。",
     "schema": {"type": "object", "required": ["session_id", "action"],
                "properties": {"session_id": STR, "action": {"type": "object"}, "idempotency_key": STR}}},
    {"name": "lf_ui_poll", "fn": ui_poll_tool, "visibility": ["model", "app"],
     "description": "读取本地 UI 会话待处理动作队列。",
     "schema": {"type": "object", "required": ["session_id"],
                "properties": {"session_id": STR, "after": INT, "limit": INT}}},
    {"name": "lf_ui_state", "fn": ui_state_tool, "visibility": ["model", "app"],
     "description": "读取本地 UI 会话的组件与动作状态（跨宿主共享）。",
     "schema": {"type": "object", "required": ["session_id"], "properties": {"session_id": STR}}},
    {"name": "lf_human_skill_decision", "fn": human_skill_decision_tool, "visibility": ["model", "app"],
     "description": "三层约束运行时决策：硬约束不可覆盖，方法建议按瓶颈选择，用户偏好可配置；返回 Skill ID/版本/理由。",
     "schema": {"type": "object", "required": ["pack"],
                "properties": {"pack": STR, "bottleneck": STR, "cause": STR,
                               "task_type": STR, "preferences": {"type": "object"}}}},
    {"name": "lf_skill_proposal", "fn": skill_proposal_tool, "visibility": ["model", "app"],
     "description": "基于真实账本生成待审阅、可回滚的 Skill 改进提案；不自动应用、不做单次涨分因果断言。",
     "schema": {"type": "object", "required": ["pack", "skill_id", "proposal"],
                "properties": {"pack": STR, "skill_id": STR, "proposal": {"type": "object"}}}},
    {"name": "lf_skill_proposals", "fn": skill_proposals_tool, "visibility": ["model", "app"],
     "description": "列出 Skill 改进提案。",
     "schema": {"type": "object", "required": ["pack"], "properties": {"pack": STR}}},
    {"name": "lf_skill_proposal_review", "fn": skill_proposal_review_tool, "visibility": ["model", "app"],
     "description": "人工审阅接受/拒绝 Skill 提案；历史保留，可用 lf_skill_rollback 回滚。",
     "schema": {"type": "object", "required": ["pack", "proposal_id", "accept"],
                "properties": {"pack": STR, "proposal_id": STR, "accept": BOOL, "reviewer_note": STR}}},
    {"name": "lf_script", "fn": script_tool, "visibility": ["model", "app"],
     "description": "获取 5 类跨学科至少 3 轮渐进教学剧本（资源 -> 交互 -> 变式 -> 迁移）。",
     "schema": {"type": "object", "required": ["pack"],
                "properties": {"pack": STR, "scenario": STR, "task_type": STR, "preferences": {"type": "object"}}}},
    {"name": "lf_external_grade", "fn": external_grade_tool, "visibility": ["model", "app"],
     "description": "把外部免费 AI 的主观题批改结果写入真实账本（score 0~1、逐条 breakdown），不要求用户手填分数。",
     "schema": {"type": "object", "required": ["q", "score"],
                "properties": {"q": STR, "score": NUM, "given": STR, "cause": STR,
                               "feedback": STR, "breakdown": {"type": "array", "items": {"type": "object"}},
                               "pending_id": STR, "idempotency_key": STR}}},
    {"name": "lf_acp_status", "fn": acp_status_tool, "visibility": ["model", "app"],
     "description": "返回 ACP 本地桥状态与可注入外部 Harness 的 LearnForge MCP Server 配置。",
     "schema": S()},
]


def all_tools() -> list:
    return TOOLS + V3_TOOLS


def call(name: str, args: dict, data: Data | None = None) -> dict:
    tool = next((t for t in all_tools() if t["name"] == name), None)
    if not tool:
        raise LFError(f"没有工具 {name}")
    return tool["fn"](data or Data(), **(args or {}))
