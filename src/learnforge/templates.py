"""通用声明式 YAML 题目模板引擎（v1.1）。

任意新学科（CV / DIP / Linux / 英语 / 德语 / 任意自定义领域）只需在
`packs/<pack>/templates.yaml` 中声明词表、语境填空或情景排障条目，无需写 Python 代码，
即可接入 `pipeline.generate_questions`，自动享有蓝图最大余数槽位分配、同构查重、
盲测零读取防撞与三级提示生成。

支持 3 类声明式模板：
1. `pair_drill`：从配对条目池生成多选项选择题（自动从同池抽取干扰项）或主动回忆填空题。
2. `cloze`：语境挖空题（支持语言学习变音容错 `lang.check_cloze` 与多模态参考标记）。
3. `scenario`：实践排障 / 命令实操 / 翻译造句题（支持确定性 `check`/`verify` 或带 `rubric` 的简答题）。
"""
from __future__ import annotations

from . import yamlcompat as yaml
from .store import Data


def _build_pair_drill(tpl: dict, rng) -> dict | None:
    items = tpl.get("items") or []
    if not items:
        return None
    item = rng.choice(items)
    mode = tpl.get("mode", "choice")
    if mode == "both":
        mode = rng.choice(["choice", "fill"])
    concept = tpl["concept"]
    score = int(tpl.get("score", 4))
    prompt_tpl = tpl.get("stem", "{prompt}")
    stem = prompt_tpl.format(**item)
    explain = str(tpl.get("explain", "")).format(**item) if tpl.get("explain") else f"正确答案：{item['answer']}。"
    if item.get("note"):
        explain = f"{explain} {item['note']}".strip()
    hints = [str(h).format(**item) for h in (tpl.get("hints") or [])] or [
        f"先回忆 {concept} 对应的核心对应关系或使用场景。",
        f"注意区分相近条目，结合提示词「{item.get('clue', item.get('prompt', ''))}」判断。",
    ]

    if mode == "fill" or len(items) < 4:
        q = {
            "concept": [concept], "type": "fill", "score": score,
            "stem": stem, "answer": item["answer"], "explain": explain,
            "hints": hints, "difficulty": {"est": float(tpl.get("difficulty", 0.45))},
        }
        if tpl.get("check_fn"):
            q["type"] = "calc"
            q["answer"] = {"ans": item["answer"]}
            q["check"] = {"ans": {"fn": tpl["check_fn"], "args": {"expected": item["answer"]}}}
        return q

    # choice 模式：从同池随机抽 3 个不同答案作为干扰项
    distractors = [str(x["answer"]) for x in items if str(x["answer"]) != str(item["answer"])]
    unique_d = list(dict.fromkeys(distractors))
    rng.shuffle(unique_d)
    choices = [str(item["answer"])] + unique_d[:3]
    rng.shuffle(choices)
    letters = ["A", "B", "C", "D"][:len(choices)]
    options = dict(zip(letters, choices))
    ans_letter = next(k for k, v in options.items() if v == str(item["answer"]))
    return {
        "concept": [concept], "type": "choice", "score": score,
        "stem": stem, "options": options, "answer": ans_letter,
        "explain": explain, "hints": hints,
        "difficulty": {"est": float(tpl.get("difficulty", 0.4))},
    }


def _build_cloze(tpl: dict, rng) -> dict | None:
    items = tpl.get("items") or []
    if not items:
        return None
    item = rng.choice(items)
    concept = tpl["concept"]
    score = int(tpl.get("score", 5))
    stem = str(item.get("stem") or tpl.get("stem", "")).format(**item)
    if item.get("media_ref"):
        stem += f"\n（多模态参考：{item['media_ref']}）"
    ans = item["answer"]
    explain = str(item.get("explain") or tpl.get("explain", f"标准答案：{ans}")).format(**item)
    hints = list(item.get("hints") or tpl.get("hints") or [
        f"先判断语境中缺失成分的词性、格变化或语法角色（{concept}）。",
        "确认前后搭配词与语义一致后再作答。",
    ])
    if tpl.get("lang_check", False):
        return {
            "concept": [concept], "type": "calc", "score": score,
            "stem": stem,
            "answer": {"blank": ans[0] if isinstance(ans, list) else ans},
            "check": {"blank": {"fn": "lang.check_cloze", "args": {"expected": ans}}},
            "explain": explain, "hints": hints,
            "difficulty": {"est": float(tpl.get("difficulty", 0.5))},
        }
    return {
        "concept": [concept], "type": "fill", "score": score,
        "stem": stem, "answer": ans, "explain": explain, "hints": hints,
        "difficulty": {"est": float(tpl.get("difficulty", 0.5))},
    }


def _build_scenario(tpl: dict, rng) -> dict | None:
    items = tpl.get("items") or []
    if not items:
        return None
    item = rng.choice(items)
    concept = tpl["concept"]
    score = int(tpl.get("score", 8))
    qtype = item.get("type") or tpl.get("qtype", "short")
    q = {
        "concept": [concept], "type": qtype, "score": score,
        "stem": str(item["stem"]),
        "answer": item["answer"],
        "explain": str(item.get("explain", "")),
        "hints": list(item.get("hints") or tpl.get("hints") or [
            "先拆解场景目标与约束条件，再确定核心步骤。",
            "对照常见避坑点检查边界情况。",
        ]),
        "difficulty": {"est": float(item.get("difficulty", tpl.get("difficulty", 0.55)))},
    }
    if item.get("rubric"):
        q["rubric"] = item["rubric"]
    if item.get("check"):
        q["check"] = item["check"]
    if item.get("verify"):
        q["verify"] = item["verify"]
    return q


def load_pack_templates(data: Data, pack: str) -> list[dict]:
    """读取 packs/<pack>/templates.yaml 并返回与 pipeline.TEMPLATES 同构的模板项列表。"""
    p = data.p("packs", pack, "templates.yaml")
    if not p.exists():
        return []
    doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    out: list[dict] = []
    for tpl in doc.get("templates", []):
        if not isinstance(tpl, dict) or not tpl.get("concept"):
            continue
        kind = tpl.get("kind", "pair_drill")
        if kind == "pair_drill":
            mode = tpl.get("mode", "choice")
            qtype = "calc" if (mode == "fill" and tpl.get("check_fn")) else ("fill" if mode == "fill" else "choice")
            fn = (lambda t: lambda rng: _build_pair_drill(t, rng))(tpl)
        elif kind == "cloze":
            qtype = "calc" if tpl.get("lang_check") else "fill"
            fn = (lambda t: lambda rng: _build_cloze(t, rng))(tpl)
        elif kind == "scenario":
            qtype = tpl.get("qtype", "short")
            fn = (lambda t: lambda rng: _build_scenario(t, rng))(tpl)
        else:
            continue
        out.append({"concept": tpl["concept"], "type": qtype, "fn": fn})
    return out
