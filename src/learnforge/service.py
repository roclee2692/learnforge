"""工具层：MCP 服务和本地网页共用的同一组工具。

每个工具接收参数 dict，返回 {"text": 给模型/纯文字宿主看的文字, "data": 给界面用的结构化数据}。
规则写在这里而不是提示词里：答案只在提交后才返回，判分只由引擎做，错因只能选固定词表，
盲测卷 holdout/ 严禁任何非授权路径读取或泄露。
"""
from __future__ import annotations

import json

from . import book, funnel, grade as grading, human_skill, model, notebooklm, pipeline, verifiers
from .store import Data, LFError, append_jsonl, stamp

UI_URI = "ui://learnforge/app.html"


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

def submit(data: Data, answers: list) -> dict:
    """批量提交：客观题当场判分并记账；主观题记为待批改，返回评分要点给模型。"""
    results, pending = [], []
    open_err = data.open_errors()
    for a in answers:
        q = data.question(a["q"])
        given = a.get("given")
        item = {"q": q["id"], "type": q["type"], "score_max": q.get("score", 0)}
        try:
            if given in (None, "", {}, []):  # “不会，跳过”：记为 0 分，不进入待批改
                res = {"auto": True, "correct": False, "score": 0.0, "feedback": "未作答"}
            else:
                res = grading.grade(data, q, given)
        except LFError as e:  # 格式不对的单题不影响整组提交
            item.update({"status": "invalid", "feedback": str(e)})
            results.append(item)
            continue
        if not res["auto"]:
            pending.append({"q": q["id"], "given": given, "rubric": q.get("rubric", []),
                            "reference": q.get("answer"), "hints_used": a.get("hints", 0)})
            item.update({"status": "pending", "reference": q.get("answer"), "explain": q.get("explain"),
                         "rubric": q.get("rubric", [])})
            results.append(item)
            continue
        rec = {"t": stamp(), "q": q["id"], "mode": a.get("mode", "quiz"), "correct": bool(res["correct"]),
               "score": res["score"], "given": given, "hints_used": a.get("hints", 0),
               "seconds": a.get("seconds"), "confidence": a.get("confidence")}
        append_jsonl(data.attempts_path, rec)
        if res["correct"] and q["id"] in open_err:
            append_jsonl(data.errors_path, {"t": rec["t"], "q": q["id"], "event": "fix"})
        item.update({"status": "correct" if res["correct"] else "wrong", "score": res["score"],
                     "feedback": res.get("feedback", ""), "answer": q.get("answer"), "explain": q.get("explain")})
        results.append(item)
    got = sum(r["score"] * r["score_max"] for r in results if r.get("score") is not None)
    tot = sum(r["score_max"] for r in results if r["status"] in ("correct", "wrong"))
    wrong = [r["q"] for r in results if r["status"] == "wrong"]
    lines = [f"已判分并记入账本：客观题 {round(got, 1)}/{tot} 分。"]
    for r in results:
        mark = {"correct": "✓", "wrong": "✗", "pending": "待批改", "invalid": "格式不对，未记录"}[r["status"]]
        lines.append(f"- {r['q']} {mark} {r.get('feedback', '')}")
    if wrong:
        lines.append("答错的题需要标错因（lf_tag_error，固定词表：" + "、".join(model.CAUSES) + "），"
                     "拿不准时先问用户一句。")
    if pending:
        lines.append("主观题请按 rubric 逐条打分后调用 lf_grade_subjective：" +
                     json.dumps(pending, ensure_ascii=False))
    return {"text": "\n".join(lines),
            "data": {"view": "result", "results": results, "got": round(got, 1), "total": tot,
                     "causes": model.CAUSE_NAMES}}


def grade_subjective(data: Data, q: str, score: float, given: str = "", cause: str | None = None,
                     detail: str = "", feedback: str = "") -> dict:
    qq = data.question(q)
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1:
        raise LFError("score 是 0~1 的得分率")
    ts = stamp()
    rec = {"t": ts, "q": q, "mode": "quiz", "correct": score >= 0.999, "score": float(score), "given": given,
           "hints_used": 0, "grader": "model", "feedback": feedback}
    append_jsonl(data.attempts_path, rec)
    if score >= 0.999 and q in data.open_errors():
        append_jsonl(data.errors_path, {"t": ts, "q": q, "event": "fix"})
    if cause:
        tag_error(data, q, cause, detail)
    return {"text": f"{q} 记为得分率 {score:.0%}" + (f"，错因 {model.CAUSE_NAMES[cause]}" if cause else ""),
            "data": {"q": q, "score": float(score), "score_max": qq.get("score"), "fixed": score >= 0.999}}


def tag_error(data: Data, q: str, cause: str, detail: str = "") -> dict:
    if cause not in model.CAUSES:
        raise LFError(f"错因只能用固定词表：{', '.join(model.CAUSES)}")
    qq = data.question(q)
    e = {"t": stamp(), "q": q, "concept": qq["concept"], "cause": cause, "detail": detail, "event": "open"}
    append_jsonl(data.errors_path, e)
    return {"text": f"{q} 已记错因：{model.CAUSE_NAMES[cause]} {detail}", "data": e}


def explain_context(data: Data, q: str) -> dict:
    """讲题素材：题目、参考答案、解析、用户最近一次作答、验算器逐步过程。模型据此讲解。"""
    qq = data.question(q)
    last = next((a for a in reversed(data.attempts()) if a["q"] == q), None)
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


# ---------------------------------------------------------------- 工具清单

S = lambda **p: {"type": "object", "properties": p}  # noqa: E731
STR, INT, NUM, BOOL = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}

TOOLS = [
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
     "schema": {"type": "object", "required": ["answers"], "properties": {"answers": {"type": "array", "items": {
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
                "properties": {"q": STR, "score": NUM, "given": STR, "cause": STR, "detail": STR, "feedback": STR}}},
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
]


def call(name: str, args: dict, data: Data | None = None) -> dict:
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if not tool:
        raise LFError(f"没有工具 {name}")
    return tool["fn"](data or Data(), **(args or {}))
