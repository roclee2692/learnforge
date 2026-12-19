"""确定性德语听写判分器：冠词、名词首字母大写、变音/ß 容错与复数校验。

纯标准库 + 复用 verifiers.general_algos.check_cloze，零外部依赖。
"""
from __future__ import annotations

import re
import unicodedata

from .verifiers.general_algos import check_cloze

DE_ARTICLES = ("der", "die", "das")
_DE_FOLD_CASE = str.maketrans({
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
    "Ä": "Ae",
    "Ö": "Oe",
    "Ü": "Ue",
})
_TRAILING_PUNCT_RE = re.compile(r"[.。!！?？,，;；]+$")


def _clean(text: str | None) -> str:
    t = unicodedata.normalize("NFKC", str(text or "")).strip()
    t = re.sub(r"\s+", " ", t)
    t = _TRAILING_PUNCT_RE.sub("", t).strip()
    return t


def _fold_preserve_case(text: str) -> str:
    return text.translate(_DE_FOLD_CASE)


def _first_alpha(text: str) -> str:
    for ch in text:
        if ch.isalpha():
            return ch
    return ""


def _has_upper(text: str) -> bool:
    return any(ch.isupper() for ch in text)


def _has_lowercased_noun_token(given: str, expected: str) -> bool:
    g_tokens = given.split(" ")
    e_tokens = expected.split(" ")
    if len(g_tokens) != len(e_tokens):
        first_g = _first_alpha(given)
        first_exp = _first_alpha(expected)
        return bool(first_exp) and first_exp.isupper() and bool(first_g) and first_g.islower()
    for gt, et in zip(g_tokens, e_tokens):
        first_exp = _first_alpha(et)
        first_g = _first_alpha(gt)
        if first_exp and first_exp.isupper() and first_g and first_g.islower():
            return True
    return False


def _strip_article_prefix(text: str) -> tuple[str, str]:
    parts = text.split(" ", 1)
    if len(parts) == 2 and parts[0].lower() in DE_ARTICLES:
        return parts[0].lower(), parts[1].strip()
    return "", text


def _check_term(
    given_raw: str,
    expected: str,
    *,
    require_capitalized: bool,
    allow_umlaut_fallback: bool,
    label: str = "拼写",
) -> dict:
    """校验单个德语词/语块：区分首字母大小写、标准变音与 ae/oe/ue/ss 容错。"""
    g = _clean(given_raw)
    exp = _clean(expected)
    if not g:
        return {
            "ok": False,
            "given": "",
            "expected": exp,
            "capitalization_error": False,
            "used_umlaut_fallback": False,
            "reason": f"未填写{label}，参考：{exp}",
        }

    # 先复用确定性 lang.check_cloze 做不区分大小写的严格与容错判分
    ci_strict = check_cloze(g, [exp], case_sensitive=False, ignore_umlaut_ascii=False)
    ci_fold = check_cloze(g, [exp], case_sensitive=False, ignore_umlaut_ascii=True)

    cap_required = require_capitalized and _has_upper(exp)

    if ci_strict["correct"]:
        if cap_required:
            if _has_lowercased_noun_token(g, exp):
                return {
                    "ok": False,
                    "given": g,
                    "expected": exp,
                    "capitalization_error": True,
                    "used_umlaut_fallback": False,
                    "reason": f"德语名词首字母必须大写（应为 {exp}）",
                }
            if g != exp:
                return {
                    "ok": False,
                    "given": g,
                    "expected": exp,
                    "capitalization_error": True,
                    "used_umlaut_fallback": False,
                    "reason": f"大小写不规范，标准拼写为 {exp}",
                }
        return {
            "ok": True,
            "given": g,
            "expected": exp,
            "capitalization_error": False,
            "used_umlaut_fallback": False,
            "reason": f"{label}完全正确",
        }

    if ci_fold["correct"]:
        if not allow_umlaut_fallback:
            if cap_required and _has_lowercased_noun_token(g, exp):
                return {
                    "ok": False,
                    "given": g,
                    "expected": exp,
                    "capitalization_error": True,
                    "used_umlaut_fallback": False,
                    "reason": f"德语名词首字母必须大写，且严格模式需使用标准变音/ß（应为 {exp}）",
                }
            return {
                "ok": False,
                "given": g,
                "expected": exp,
                "capitalization_error": False,
                "used_umlaut_fallback": False,
                "reason": f"严格模式要求使用标准变音/ß 拼写：{exp}",
            }

        # 允许 ae/oe/ue/ss 变音替代，但名词首字母仍必须大写
        if cap_required:
            if _has_lowercased_noun_token(g, exp):
                return {
                    "ok": False,
                    "given": g,
                    "expected": exp,
                    "capitalization_error": True,
                    "used_umlaut_fallback": True,
                    "reason": f"德语名词首字母必须大写（标准拼写：{exp}）",
                }
            if _fold_preserve_case(g) != _fold_preserve_case(exp):
                return {
                    "ok": False,
                    "given": g,
                    "expected": exp,
                    "capitalization_error": True,
                    "used_umlaut_fallback": True,
                    "reason": f"大小写不规范，标准拼写为 {exp}",
                }
        return {
            "ok": True,
            "given": g,
            "expected": exp,
            "capitalization_error": False,
            "used_umlaut_fallback": True,
            "reason": f"变音/ß 容错通过（标准拼写：{exp}）",
        }

    return {
        "ok": False,
        "given": g,
        "expected": exp,
        "capitalization_error": False,
        "used_umlaut_fallback": False,
        "reason": f"{label}有误，参考：{exp}",
    }


def _check_plural(
    given_plural: str,
    expected_plural: str,
    *,
    allow_umlaut_fallback: bool,
    check_plural: bool | None,
) -> dict:
    exp = _clean(expected_plural)
    g = _clean(given_plural)
    if not exp:
        return {
            "required": False,
            "skipped": True,
            "ok": True,
            "given": g,
            "expected": "",
            "capitalization_error": False,
            "used_umlaut_fallback": False,
            "reason": "该词无常用复数",
        }
    if check_plural is False or (check_plural is None and not g):
        return {
            "required": False,
            "skipped": True,
            "ok": True,
            "given": g,
            "expected": exp,
            "capitalization_error": False,
            "used_umlaut_fallback": False,
            "reason": "已跳过复数校验",
        }
    if not g:
        return {
            "required": True,
            "skipped": False,
            "ok": False,
            "given": "",
            "expected": exp,
            "capitalization_error": False,
            "used_umlaut_fallback": False,
            "reason": f"未填写复数，正确为 {exp}",
        }

    exp_art, exp_noun = _strip_article_prefix(exp)
    g_art, g_noun = _strip_article_prefix(g)

    # 若用户输入了复数冠词，但写成了 der/das（德语复数定冠词统一为 die）
    if exp_art and g_art and g_art != exp_art:
        return {
            "required": True,
            "skipped": False,
            "ok": False,
            "given": g,
            "expected": exp,
            "capitalization_error": False,
            "used_umlaut_fallback": False,
            "reason": f"复数定冠词统一为 {exp_art}（你填了 {g_art}），正确为 {exp}",
        }

    # 同时接受带 "die " 或仅填复数名词本身（如 "die Tiere" 或 "Tiere"）
    target_noun = exp_noun if exp_art else exp
    given_noun = g_noun if g_art else g
    noun_res = _check_term(
        given_noun,
        target_noun,
        require_capitalized=_has_upper(target_noun),
        allow_umlaut_fallback=allow_umlaut_fallback,
        label="复数",
    )
    reason = noun_res["reason"]
    if noun_res["ok"] and exp_art and not g_art and not noun_res["used_umlaut_fallback"]:
        reason = f"复数拼写正确（完整形式：{exp}）"
    elif noun_res["ok"] and noun_res["used_umlaut_fallback"]:
        reason = f"复数变音/ß 容错通过（标准拼写：{exp}）"
    elif not noun_res["ok"] and exp not in reason:
        reason = f"{reason}（完整复数：{exp}）"

    return {
        "required": True,
        "skipped": False,
        "ok": noun_res["ok"],
        "given": g,
        "expected": exp,
        "capitalization_error": noun_res["capitalization_error"],
        "used_umlaut_fallback": noun_res["used_umlaut_fallback"],
        "reason": reason,
    }


def check_german_dictation(
    card: dict,
    given_article: str,
    given_word: str,
    given_plural: str = "",
    allow_umlaut_fallback: bool = True,
    *,
    check_plural: bool | None = None,
    slow_mode: bool = False,
) -> dict:
    """确定性德语听写判分：冠词 + 名词大小写/变音拼写 + 可选复数，并给出 FSRS 推荐评分。"""
    if not isinstance(card, dict):
        raise ValueError("card 必须是字典")

    expected_article = _clean(card.get("article")).lower()
    expected_word = _clean(card.get("chunk"))
    expected_plural = _clean(card.get("plural"))
    if not expected_word:
        raise ValueError("语块卡缺少 chunk 字段")

    # 1. 冠词校验
    g_art = _clean(given_article).lower()
    if expected_article:
        if not g_art:
            article_res = {
                "required": True,
                "skipped": False,
                "ok": False,
                "given": "",
                "expected": expected_article,
                "reason": f"未选择冠词，正确为 {expected_article}",
            }
        elif g_art == expected_article:
            article_res = {
                "required": True,
                "skipped": False,
                "ok": True,
                "given": g_art,
                "expected": expected_article,
                "reason": "冠词正确",
            }
        else:
            article_res = {
                "required": True,
                "skipped": False,
                "ok": False,
                "given": g_art,
                "expected": expected_article,
                "reason": f"冠词错误：你填了 {g_art}，应为 {expected_article}",
            }
    else:
        article_res = {
            "required": False,
            "skipped": True,
            "ok": True,
            "given": g_art,
            "expected": "",
            "reason": "非名词无需冠词",
        }

    # 2. 词形 / 拼写校验
    # 若预期 chunk 本身不含冠词，而用户在输入框里重复写了与所选冠词一致的定冠词（如 "das Tier"），自动剥离前导冠词后再严格校名词大小写与拼写
    word_input = _clean(given_word)
    if expected_article and " " not in expected_word and word_input:
        lead_art, rest = _strip_article_prefix(word_input)
        if lead_art and lead_art == g_art and rest:
            word_input = rest

    require_cap = bool(expected_article) and _has_upper(expected_word)
    word_core = _check_term(
        word_input,
        expected_word,
        require_capitalized=require_cap,
        allow_umlaut_fallback=allow_umlaut_fallback,
        label="拼写",
    )
    word_res = {
        "required": True,
        "skipped": False,
        **word_core,
    }

    # 3. 复数校验
    plural_res = _check_plural(
        given_plural,
        expected_plural,
        allow_umlaut_fallback=allow_umlaut_fallback,
        check_plural=check_plural,
    )

    fields = {
        "article": article_res,
        "word": word_res,
        "plural": plural_res,
    }
    active = [f for f in fields.values() if not f["skipped"]]
    passed = sum(1 for f in active if f["ok"])
    score = round(passed / max(1, len(active)), 4)
    ok = all(f["ok"] for f in active)

    used_fallback = any(bool(f.get("used_umlaut_fallback")) for f in active)
    if not ok:
        suggested_rating = 1
    elif used_fallback or slow_mode or (bool(expected_plural) and plural_res["skipped"]):
        suggested_rating = 3
    else:
        suggested_rating = 4

    tips: list[str] = []
    for key in ("article", "word", "plural"):
        f = fields[key]
        if not f["skipped"] and not f["ok"]:
            tips.append(f["reason"])
    if ok and used_fallback:
        tips.append("本次通过 ae/oe/ue/ss 变音容错判对，建议尝试用软键盘输入标准变音 ä/ö/ü/ß。")
    if ok and slow_mode:
        tips.append("当前为慢速听写，下次可切回 1× 原速巩固反应速度。")
    for extra_key in ("case_hint", "context_note"):
        val = str(card.get(extra_key) or "").strip()
        if val and val not in tips:
            tips.append(val)

    return {
        "ok": ok,
        "score": score,
        "fields": fields,
        "expected": {
            "chunk_id": str(card.get("id") or ""),
            "article": expected_article,
            "word": expected_word,
            "plural": expected_plural,
            "sentence": str(card.get("sentence") or ""),
            "meaning": str(card.get("meaning") or ""),
            "ipa": str(card.get("ipa") or ""),
            "case_hint": str(card.get("case_hint") or ""),
            "context_note": str(card.get("context_note") or ""),
            "audio_file": str(card.get("audio_file") or ""),
        },
        "tips": tips,
        "suggested_rating": suggested_rating,
    }
