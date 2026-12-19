"""跨学科多轮渐进教学剧本（Stage 9）。

每个场景至少 3 轮：资源策展/现象反例 -> 动态组件交互 -> 针对性拆解与变式复测 -> 迁移小结。
剧本只产出声明式组件（走 genui 白名单），不内嵌答案；真实判分仍走既有 /api/sessions。
"""
from __future__ import annotations

import json
from typing import Any

from . import curation, genui, human_skill
from .store import Data, LFError

SCENARIOS = {
    "db_sql": {
        "pack": "db", "title": "数据库 SQL + 关系代数", "task_type": "final_exam",
        "concepts": ["db.sql", "db.relational"], "bottleneck": "db.relational",
    },
    "os_algo": {
        "pack": "os", "title": "操作系统调度与页面置换", "task_type": "final_exam",
        "concepts": ["os.schedule", "os.vm"], "bottleneck": "os.vm",
    },
    "german_language": {
        "pack": "german", "title": "德语发音与语块", "task_type": "language_exam",
        "concepts": ["german.pronunciation", "german.case"], "bottleneck": "german.case",
    },
    "ielts_resource": {
        "pack": "english", "title": "雅思阅读/写作来源约束", "task_type": "language_exam",
        "concepts": ["ielts.reading", "ielts.writing"], "bottleneck": "ielts.writing",
    },
    "math_sim": {
        "pack": "os", "title": "数学/概率交互实验", "task_type": "final_exam",
        "concepts": ["math.normal", "math.derivative"], "bottleneck": "math.normal",
    },
}

PACK_SCENARIO = {"db": "db_sql", "os": "os_algo", "german": "german_language", "english": "ielts_resource"}


def _resource_components(data: Data, pack: str, task_type: str, concepts: list[str], seed: str) -> list[dict]:
    r = curation.recommend_resources(data, pack=pack, task_type=task_type, limit=4)
    items = []
    for x in r["recommendation"]:
        items.append({
            "id": x["id"], "title": x["title"], "url": x.get("url") or "/studio",
            "provider": x.get("provider") or "curated", "level": x.get("level") or "通用",
            "reason": x.get("reason") or "经策展资源", "verification": x.get("verification", "summary_only"),
            "segments": x.get("segments", [])[:4],
        })
    cards = [{
        "id": f"script-{seed}-res", "type": "resourceList",
        "props": {"title": f"{pack} · 优先原始资源（{task_type}）", "items": items},
        "meta": {"pack": pack, "source": "curated", "label": "资源策展"},
    }]
    cards.append({
        "id": f"script-{seed}-callout", "type": "callout",
        "props": {"tone": "info", "title": "先看原始材料，不先灌二手长教材",
                  "text": "资源卡已标注核查状态。只有当原始资源不足时才生成针对性解释；播放量/热度不参与优先级。"},
        "meta": {"pack": pack, "source": "curated", "label": "学习策略"},
    })
    return cards


def _schema_diagram() -> dict:
    return {
        "id": "script-db-schema", "type": "schemaDiagram",
        "props": {
            "title": "选课数据库：先看关系模式",
            "tables": [
                {"name": "Student", "x": 20, "y": 20, "columns": [{"name": "Sno", "type": "CHAR(9)", "pk": True}, {"name": "Sdept", "type": "VARCHAR"}]},
                {"name": "Course", "x": 310, "y": 20, "columns": [{"name": "Cno", "type": "CHAR(4)", "pk": True}, {"name": "Cname", "type": "VARCHAR"}]},
                {"name": "SC", "x": 165, "y": 210, "columns": [{"name": "Sno", "type": "CHAR(9)", "pk": True, "fk": True}, {"name": "Cno", "type": "CHAR(4)", "pk": True, "fk": True}, {"name": "Grade", "type": "SMALLINT"}]},
            ],
            "relations": [{"from": "Student", "to": "SC", "label": "1:N"}, {"from": "Course", "to": "SC", "label": "1:N"}],
            "focus": "SC",
        },
        "meta": {"pack": "db", "source": "curated", "label": "关系模式"},
    }


def _quiz_demo(stem: str, options: list[dict], concept: str, seed: str) -> dict:
    return {"id": f"script-{seed}-quiz", "type": "quiz", "props": {
        "kind": "single", "stem": stem, "options": options, "concept": concept,
        "score": 2, "hintCount": 1,
    }, "meta": {"pack": "", "source": "ai", "label": "AI 动态题"}}


def _algorithm() -> dict:
    return {
        "id": "script-os-algo", "type": "algorithmPlayer",
        "props": {
            "title": "SJF 调度：先预测，再单步核对",
            "subtitle": "P1(0,7) P2(2,4) P3(4,1) P4(5,4)，括号为到达/运行时间",
            "steps": [
                {"title": "t=0", "state": ["就绪：P1", "运行：P1", "完成：—"], "note": "只有 P1 到达。"},
                {"title": "t=2", "state": ["就绪：P2", "运行：P1", "完成：—"], "note": "SJF 非抢占，不打断 P1。"},
                {"title": "t=7", "state": ["就绪：P2,P3,P4", "运行：P3", "完成：P1"], "note": "P3 最短，先运行 P3。"},
                {"title": "t=12", "state": ["就绪：P4", "运行：P4", "完成：P1,P3,P2"], "note": "继续单步核对。"},
            ],
        },
        "meta": {"pack": "os", "source": "curated", "label": "算法演示"},
    }


def _simulator() -> dict:
    return {
        "id": "script-math-sim", "type": "functionSimulator",
        "props": {
            "mode": "normal", "title": "正态分布：先预测，再拖动 μ / σ",
            "params": [
                {"key": "mu", "label": "均值 μ", "min": -4, "max": 4, "step": 0.1, "value": 0},
                {"key": "sigma", "label": "标准差 σ", "min": 0.3, "max": 3, "step": 0.1, "value": 1},
            ],
            "question": "只增大 σ 时，峰值与尾部如何变化？为什么总面积仍为 1？",
        },
        "meta": {"pack": "os", "source": "curated", "label": "参数模拟器"},
    }


def build_script(data: Data, pack: str, scenario: str | None = None, *,
                 task_type: str | None = None, preferences: dict | None = None) -> dict:
    if scenario is None:
        if pack == "os":
            scenario = "os_algo"
        elif pack in PACK_SCENARIO:
            scenario = PACK_SCENARIO[pack]
        else:
            raise LFError(f"学科 {pack} 没有内置教学剧本；请显式指定 scenario")
    if scenario not in SCENARIOS:
        raise LFError(f"未知剧本 {scenario}；可选 {sorted(SCENARIOS)}")
    s = SCENARIOS[scenario]
    task_type = task_type or s["task_type"]
    decision_pack = pack if pack in data.packs() else (data.packs()[0] if data.packs() else pack)
    decision = human_skill.runtime_decision(
        data, decision_pack, bottleneck=s["bottleneck"], task_type=task_type,
        preferences=preferences, record=True)
    seed = f"{scenario}-{pack}"
    turns: list[dict[str, Any]] = []
    turns.append({
        "index": 1, "title": "资源策展 / 现象反例",
        "goal": "先看经核查的原始资源或反例，建立问题边界；不先灌长教材。",
        "components": _resource_components(data, pack, task_type, s["concepts"], seed),
        "expected_action": "resource.ack / observation.answer",
    })
    if scenario == "db_sql":
        comps = [_schema_diagram(), _quiz_demo("关系代数中 π 的作用是？", [
            {"key": "A", "label": "选行"}, {"key": "B", "label": "选列"}, {"key": "C", "label": "连接"}],
            "db.relational", seed + "-2")]
    elif scenario == "os_algo":
        comps = [_algorithm(), {"id": f"script-{seed}-obs", "type": "observation", "props": {
            "title": "先预测再单步", "prompt": "第三次替换发生时哪个页面被换出？换成 FIFO 会不同吗？",
            "placeholder": "写下判断与理由……"}, "meta": {"pack": pack, "source": "curated", "label": "观察题"}}]
    elif scenario == "german_language":
        comps = [{"id": f"script-{seed}-pron", "type": "pronunciation", "props": {
            "word": "die Entscheidung", "ipa": "[dɪ ˈɛntʃaɪdʊŋ]", "meaning": "决定；裁决（阴性）",
            "example": "Die Entscheidung fällt mir schwer.", "speechText": "Die Entscheidung",
            "lang": "de-DE", "source": "tts", "note": "无词典录音时明确降级浏览器合成语音。"},
            "meta": {"pack": pack, "source": "curated", "label": "语言卡"}},
            {"id": f"script-{seed}-contrast", "type": "errorContrast", "props": {
                "title": "冠词与格", "wrong": "Ich helfe der Mann.", "right": "Ich helfe dem Mann.",
                "notes": ["helfen 接第三格：der → dem。"]}, "meta": {"pack": pack, "source": "curated", "label": "错因对照"}}]
    elif scenario == "ielts_resource":
        comps = [{"id": f"script-{seed}-obs", "type": "observation", "props": {
            "title": "先核对来源", "prompt": "这条雅思建议来自官方评分标准、机构营销页，还是个人经验？写一句判断依据。",
            "placeholder": "例如：来自官方 band descriptors，因为……"}, "meta": {"pack": pack, "source": "curated", "label": "来源约束"}}]
    else:
        comps = [_simulator(), {"id": f"script-{seed}-obs", "type": "observation", "props": {
            "title": "拖动前先预测", "prompt": "σ 增大时峰值与尾部如何变化？用一句话写下预测再拖动。",
            "placeholder": "当 σ 增大时……"}, "meta": {"pack": pack, "source": "curated", "label": "观察题"}}]
    turns.append({"index": 2, "title": "动态组件交互", "goal": "先预测，再操作组件；动作回传确定性引擎或会话。",
                  "components": comps, "expected_action": "quiz.submit / simulator.observe / chunk.rate"})
    turns.append({
        "index": 3, "title": "针对性拆解与变式复测",
        "goal": "只看具体错的那一步；用变式题验证迁移，不用固定话术复读。",
        "components": [
            {"id": f"script-{seed}-contrast3", "type": "errorContrast", "props": {
                "title": "可能的错因（不是答案）", "wrong": "把“记住定义”当成“会判断”",
                "right": "先写出判断条件，再找一个边界反例",
                "notes": ["如果答错，先标一个主因；再换同知识点的变式题。"]},
             "meta": {"pack": pack, "source": "curated", "label": "错因对照"}},
            {"id": f"script-{seed}-plan", "type": "studyPlan", "props": {"items": [
                {"id": "p1", "title": "回看资源卡的一个章节", "why": "补一手概念，不重复刷题。", "minutes": 15, "action": "resource"},
                {"id": "p2", "title": "做一道同知识点变式题", "why": "验证迁移而非记住原题。", "minutes": 8, "action": "quiz"},
                {"id": "p3", "title": "写一句适用边界", "why": "迁移小结，暴露仍不确定处。", "minutes": 3, "action": "diagnostics"},
            ]}, "meta": {"pack": pack, "source": "curated", "label": "学习建议"}},
        ],
        "expected_action": "quiz.submit / plan.ack",
    })
    turns.append({
        "index": 4, "title": "迁移小结",
        "goal": "用一句话说清适用边界，并记录一个仍不确定的问题；不催学。",
        "components": [{"id": f"script-{seed}-summary", "type": "text",
                        "props": {"text": "**小结不是结束**：把“什么时候适用 / 什么时候失效”写下来，下一次遇到新题先检查这个边界。"},
                        "meta": {"pack": pack, "source": "curated", "label": "迁移"}}],
        "expected_action": "observation.answer",
    })
    for t in turns:
        checked = genui.validate_envelope({"version": "1.0", "components": t["components"]})
        if not checked["ok"]:
            raise LFError(f"剧本 {scenario} 第 {t['index']} 轮组件未通过 GenUI 校验：{checked['issues']}")
        t["components"] = checked["components"]
    return {"scenario": scenario, "pack": pack, "title": s["title"], "task_type": task_type,
            "turns": turns, "turn_count": len(turns), "human_skill": decision,
            "source_policy": "资源优先；答案/评分细则不进入组件；holdout 零读取"}


def next_turn(script: dict, index: int) -> dict:
    turns = script.get("turns") or []
    if not isinstance(index, int) or index < 1:
        raise LFError("index 必须从 1 开始")
    for t in turns:
        if t.get("index") == index:
            return t
    raise LFError(f"剧本没有第 {index} 轮")
