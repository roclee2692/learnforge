"""语言语块卡（chunk_card）一等公民：持久化校验、FSRS 排期、幂等评分与语境挖空。

数据：`packs/<pack>/chunks.jsonl`（卡）与 `ledger/chunk_reviews.jsonl`（复习事件流）。
红线：不触碰 holdout/、不改判分口径；所有写入经 store 原子追加/幂等锁。
"""
from __future__ import annotations

import copy
import re
import threading
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

from . import fsrs
from .store import Data, LFError, append_jsonl, now, read_jsonl, stamp

_CACHE: dict = {}
_CACHE_LOCK = threading.RLock()


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def _sig(path: Path):
    try:
        st = Path(path).stat()
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def _map_sig(data: Data, pack: str):
    root = data.root
    return (_sig(root / "packs" / pack / "map.yaml"),
            _sig(root / "packs" / pack / "blueprint.yaml"),
            _sig(root / "packs" / pack / "pack.yaml"))

RATINGS = {1: "Again", 2: "Hard", 3: "Good", 4: "Easy"}
DE_ARTICLES = {"der", "die", "das", ""}
_DE_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def chunks_path(data: Data, pack: str) -> Path:
    return data.p("packs", pack, "chunks.jsonl")


def reviews_path(data: Data) -> Path:
    return data.p("ledger", "chunk_reviews.jsonl")


def _norm(s: str, *, fold: bool = True) -> str:
    t = unicodedata.normalize("NFKC", str(s or "")).strip().lower()
    t = re.sub(r"\s+", " ", t)
    if fold:
        t = t.translate(_DE_FOLD)
    return t


def _as_dt(value) -> datetime:
    if value is None:
        return now()
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError as e:
        raise LFError(f"时间格式非法：{value!r}") from e


def _str_list(v, field: str) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v.strip()] if v.strip() else []
    if not isinstance(v, list):
        raise LFError(f"{field} 必须是字符串列表")
    return [str(x).strip() for x in v if str(x).strip()]


def validate_chunk(data: Data, pack: str, card: dict, *, existing_ids: set | None = None,
                   known_concepts: set | None = None, skip_pack_check: bool = False) -> dict:
    if not skip_pack_check:
        data.pack(pack)
    if not isinstance(card, dict):
        raise LFError("语块卡必须是 JSON 对象")
    out = dict(card)
    for k in ("id", "sentence", "chunk", "lang"):
        if not out.get(k) or not str(out[k]).strip():
            raise LFError(f"语块卡缺少字段 {k}")
    out["id"] = str(out["id"]).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", out["id"]):
        raise LFError(f"语块 id 非法：{out['id']!r}")
    if existing_ids and out["id"] in existing_ids:
        raise LFError(f"语块 id 已存在：{out['id']}")
    out["sentence"] = str(out["sentence"]).strip()
    out["chunk"] = str(out["chunk"]).strip()
    out["lang"] = str(out["lang"]).strip().lower()
    if not re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]+)?", out["lang"]):
        raise LFError(f"lang 必须是语言码（如 de/en）：{out['lang']!r}")
    if _norm(out["chunk"]) not in _norm(out["sentence"]):
        raise LFError("sentence 必须包含 chunk（大小写/德语变音不敏感）")

    concepts = out.get("concepts") or []
    if not isinstance(concepts, list):
        raise LFError("concepts 必须是知识点 ID 列表")
    known = known_concepts if known_concepts is not None else {c["id"] for c in data.concept_map(pack)}
    unknown = [c for c in concepts if c not in known]
    if unknown:
        raise LFError(f"知识点不在能力地图里：{unknown}")
    out["concepts"] = [str(c) for c in concepts]
    out["context_note"] = str(out.get("context_note") or "").strip()
    out["source_ref"] = str(out.get("source_ref") or "").strip() or None

    audio = out.get("audio_ref")
    if audio is not None:
        if not isinstance(audio, dict):
            raise LFError("audio_ref 必须是 {uri,start_s,end_s} 对象")
        uri = str(audio.get("uri") or "").strip()
        if not uri:
            raise LFError("audio_ref.uri 不能为空")
        start, end = audio.get("start_s"), audio.get("end_s")
        for name, v in (("start_s", start), ("end_s", end)):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0:
                raise LFError(f"audio_ref.{name} 必须是 >=0 的数值")
        if not (0 <= float(start) < float(end)):
            raise LFError("audio_ref 必须满足 0 <= start_s < end_s")
        out["audio_ref"] = {"uri": uri, "start_s": float(start), "end_s": float(end)}

    if out["lang"].startswith("de"):
        art = out.get("article", "")
        art = "" if art is None else str(art).strip().lower()
        if art not in DE_ARTICLES:
            raise LFError(f"德语 article 只能是 {sorted(DE_ARTICLES)}")
        out["article"] = art
        out["plural"] = str(out.get("plural") or "").strip()
        out["case_hint"] = str(out.get("case_hint") or "").strip()
    if out["lang"].startswith("en"):
        out["paraphrases"] = _str_list(out.get("paraphrases"), "paraphrases")
        out["register"] = str(out.get("register") or "").strip()
        out["collocations"] = _str_list(out.get("collocations"), "collocations")
    out.setdefault("created", stamp())
    return out


def list_chunks(data: Data, pack: str, *, validate: bool = True) -> list[dict]:
    data.pack(pack)
    p = chunks_path(data, pack)
    key = ("list", str(data.root.resolve()), pack, validate, _sig(p), _map_sig(data, pack))
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return [dict(c) for c in hit]
    cards = read_jsonl(p) if p.exists() else []
    if not validate:
        return cards
    out, seen = [], set()
    known = {c["id"] for c in data.concept_map(pack)} if validate else None
    for i, card in enumerate(cards, 1):
        try:
            out.append(validate_chunk(data, pack, card, existing_ids=seen,
                                      known_concepts=known, skip_pack_check=True))
        except LFError as e:
            raise LFError(f"{p} 第 {i} 张语块卡非法：{e}") from e
        seen.add(str(card.get("id")))
    result = sorted(out, key=lambda c: c["id"])
    with _CACHE_LOCK:
        _CACHE[key] = [dict(c) for c in result]
    return result


def add_chunk(data: Data, pack: str, card: dict) -> dict:
    data.pack(pack)
    existing = list_chunks(data, pack)
    rec = validate_chunk(data, pack, card, existing_ids={c["id"] for c in existing})
    rec["created"] = stamp()
    append_jsonl(chunks_path(data, pack), rec)
    return rec


def _events(data: Data, pack: str) -> dict[str, list[dict]]:
    rp = reviews_path(data)
    key = ("events", str(data.root.resolve()), pack, _sig(rp),
           tuple((c["id"],) for c in list_chunks(data, pack)))
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    ids = {c["id"] for c in list_chunks(data, pack)}
    out: dict[str, list[dict]] = {}
    for e in read_jsonl(rp):
        if not isinstance(e, dict) or e.get("chunk_id") not in ids:
            continue
        out.setdefault(e["chunk_id"], []).append(e)
    for k in out:
        out[k].sort(key=lambda e: str(e.get("t", "")))
    with _CACHE_LOCK:
        _CACHE[key] = out
    return out


def _state_from_events(events: list[dict]) -> dict:
    """FSRS-4.5 事件回放：稳定度/难度/到期日。"""
    s = d = None
    last = None
    reps = 0
    for e in events:
        try:
            rating = int(e.get("rating"))
            t = _as_dt(e.get("t"))
        except (TypeError, ValueError, LFError):
            continue
        if rating not in RATINGS:
            continue
        if s is None:
            s, d = fsrs.init(rating)
        else:
            elapsed = max(0, int((t - last).days))
            s, d = fsrs.review(s, d, elapsed, rating)
        last = t
        reps += 1
    if s is None:
        return {"stability": None, "difficulty": None, "reps": 0, "last_review": None, "due": None,
                "interval_days": 0}
    interval = max(1, int(round(s)))
    due = (last + timedelta(days=interval)).date()
    return {"stability": round(s, 3), "difficulty": round(d, 3), "reps": reps,
            "last_review": last.isoformat(timespec="seconds"), "due": due.isoformat(),
            "interval_days": interval}


def due_count(data: Data, pack: str, *, now=None) -> int:
    """只计算到期数量，不做全量排序/深拷贝；供 overview 热路径使用。"""
    at = _as_dt(now)
    cards = list_chunks(data, pack)
    evs = _events(data, pack)
    n = 0
    for card in cards:
        st = _state_from_events(evs.get(card["id"], []))
        created = _as_dt(card.get("created") or at)
        due = date.fromisoformat(st["due"]) if st["due"] else created.date()
        if due <= at.date() or st["reps"] == 0:
            n += 1
    return n


def review_chunks(data: Data, pack: str, *, count: int = 10, now=None) -> dict:
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise LFError("count 必须是正整数")
    at = _as_dt(now)
    ckey = ("review", str(data.root.resolve()), pack, count, at.date().isoformat(),
            _sig(chunks_path(data, pack)), _sig(reviews_path(data)))
    with _CACHE_LOCK:
        hit = _CACHE.get(ckey)
    if hit is not None:
        return copy.deepcopy(hit)
    cards = list_chunks(data, pack)
    evs = _events(data, pack)
    items = []
    for card in cards:
        st = _state_from_events(evs.get(card["id"], []))
        created = _as_dt(card.get("created") or at)
        due = date.fromisoformat(st["due"]) if st["due"] else created.date()
        overdue = (at.date() - due).days
        item = dict(card)
        item["review_state"] = st
        item["due"] = due.isoformat()
        item["overdue_days"] = max(0, overdue)
        if due <= at.date() or st["reps"] == 0:
            items.append(item)
    items.sort(key=lambda x: (x["due"], -(x["review_state"]["difficulty"] or 5.0), x["id"]))
    selected = items[:count]
    result = {"pack": pack, "now": at.isoformat(timespec="seconds"), "due_count": len(items),
              "count": len(selected), "chunks": selected}
    with _CACHE_LOCK:
        _CACHE[ckey] = copy.deepcopy(result)
    return result


def grade_chunk_review(data: Data, pack: str, chunk_id: str, rating: int, *,
                       idempotency_key: str | None = None, now=None) -> dict:
    data.pack(pack)
    if isinstance(rating, bool) or not isinstance(rating, int) or rating not in RATINGS:
        raise LFError("rating 只能是 1/2/3/4（Again/Hard/Good/Easy）")
    cards = {c["id"]: c for c in list_chunks(data, pack)}
    if chunk_id not in cards:
        raise LFError(f"{pack} 没有语块卡 {chunk_id}")
    at = _as_dt(now)
    prior = _state_from_events(_events(data, pack).get(chunk_id, []))
    if prior["reps"] == 0:
        s, d = fsrs.init(rating)
    else:
        last = _as_dt(prior["last_review"])
        s, d = fsrs.review(float(prior["stability"]), float(prior["difficulty"]),
                           max(0, int((at - last).days)), rating)
    interval = max(1, int(round(s)))
    due = (at + timedelta(days=interval)).date()
    event = {
        "t": at.isoformat(timespec="seconds"), "chunk_id": chunk_id, "pack": pack,
        "rating": rating, "rating_name": RATINGS[rating],
        "stability": round(s, 3), "difficulty": round(d, 3),
        "interval_days": interval, "due": due.isoformat(),
        "reviews": prior["reps"] + 1,
    }
    if idempotency_key:
        event["idempotency_key"] = str(idempotency_key)
    stored = append_jsonl(reviews_path(data), event, idempotency_key=idempotency_key)
    stored = stored or event
    return {"pack": pack, "chunk_id": chunk_id, "rating": rating,
            "rating_name": RATINGS[rating], "stability": stored.get("stability", round(s, 3)),
            "difficulty": stored.get("difficulty", round(d, 3)),
            "interval_days": stored.get("interval_days", interval),
            "due": stored.get("due", due.isoformat()),
            "reviews": stored.get("reviews", prior["reps"] + 1), "idempotency_key": idempotency_key}


def _blank_out(sentence: str, chunk: str) -> str:
    m = re.search(re.escape(chunk), sentence, flags=re.IGNORECASE)
    if m:
        return sentence[:m.start()] + "____" + sentence[m.end():]
    # 变音/大小写差异：按空白词块做归一化匹配
    want = _norm(chunk)
    parts = list(re.finditer(r"\S+", sentence))
    for i, mt in enumerate(parts):
        for j in range(i + 1, min(i + 6, len(parts) + 1)):
            span = sentence[parts[i].start():parts[j - 1].end()]
            if _norm(span) == want:
                return sentence[:parts[i].start()] + "____" + sentence[parts[j - 1].end():]
    return sentence + "（____）"


def chunk_to_cloze_question(card: dict) -> dict:
    """生成由 lang.check_cloze 确定性验算的语境挖空题。"""
    for k in ("id", "sentence", "chunk", "lang"):
        if not card.get(k):
            raise LFError(f"语块卡缺少字段 {k}")
    lang = str(card["lang"]).lower()
    chunk = str(card["chunk"])
    sentence = str(card["sentence"])
    stem = _blank_out(sentence, chunk)
    expected = [chunk]
    instructions = ["补全句中被挖掉的语块（原形或同义改写均可）。"]
    if lang.startswith("de"):
        art = str(card.get("article") or "")
        plural = str(card.get("plural") or "")
        if art and not _norm(chunk).startswith(_norm(art) + " "):
            instructions.append("另请给出该名词的定冠词（der/die/das）。")
        if plural:
            instructions.append("另请给出该名词的复数形式。")
    if lang.startswith("en"):
        paras = card.get("paraphrases") or []
        if paras:
            expected += [str(p) for p in paras if str(p).strip()]
            instructions.append("可填原语块或任一同义改写。")
    answer = {"blank": chunk}
    check = {"blank": {"fn": "lang.check_cloze", "args": {"expected": expected}}}
    keys = list(answer)
    if lang.startswith("de"):
        art = str(card.get("article") or "")
        if art and not _norm(chunk).startswith(_norm(art) + " "):
            answer["article"] = art
            check["article"] = {"fn": "lang.check_cloze", "args": {"expected": [art]}}
            keys.append("article")
        plural = str(card.get("plural") or "")
        if plural:
            answer["plural"] = plural
            check["plural"] = {"fn": "lang.check_cloze", "args": {"expected": [plural]}}
            keys.append("plural")
    q = {
        "id": f"chunk-{card['id']}",
        "type": "calc",
        "score": 1,
        "stem": stem + "\n" + " ".join(instructions),
        "answer": answer,
        "answer_keys": keys,
        "check": check,
        "concepts": list(card.get("concepts") or []),
        "source": "chunk",
        "explain": str(card.get("context_note") or ""),
    }
    if card.get("audio_ref"):
        q["audio_ref"] = card["audio_ref"]
    if card.get("case_hint"):
        q["hints"] = [str(card["case_hint"])]
    return q