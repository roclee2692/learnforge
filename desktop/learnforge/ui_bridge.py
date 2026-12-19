"""本地 UI 会话桥：外部 ACP/MCP 宿主与独立 Web 工作台之间共享声明式组件与用户动作。

真相：`ledger/ui_components.jsonl` 与 `ledger/ui_actions.jsonl`（纯文本、可审计）。
只允许安全 GenUI envelope；动作队列按 session_id 分区，幂等键防止重复发送。
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from . import events, genui, stream31
from .store import Data, LFError, append_jsonl, read_jsonl, stamp

SESSION_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
ALLOWED_ACTIONS = set(stream31.ALLOWED_ACTIONS) | {
    "chunk.rate", "resource.ack", "observation.answer", "simulator.observe", "code.run", "sql.run",
    "quiz.hint", "quiz.dispute", "pronunciation.selfRate", "contrast.ack", "algorithm.step",
    "resource.open", "plan.ack", "diagnostics.refresh",
}


def _components_path(data: Data) -> Path:
    return data.p("ledger", "ui_components.jsonl")


def _actions_path(data: Data) -> Path:
    return data.p("ledger", "ui_actions.jsonl")


def _acks_path(data: Data) -> Path:
    return data.p("ledger", "ui_action_acks.jsonl")


def _check_session(session_id: str) -> str:
    if not isinstance(session_id, str) or not SESSION_RE.match(session_id):
        raise LFError("session_id 必须是 1..80 位安全标识")
    return session_id


def publish_component(data: Data, session_id: str, envelope: dict, *, pack: str | None = None) -> dict:
    sid = _check_session(session_id)
    checked = genui.validate_envelope(envelope)
    if not checked["ok"]:
        raise LFError("组件未通过安全校验：" + "；".join(i["message"] for i in checked["issues"]))
    path = _components_path(data)
    rec = {
        "id": f"uic-{uuid.uuid4().hex[:12]}", "session_id": sid, "pack": pack,
        "t": stamp(), "envelope": {"version": "1.0", "components": checked["components"]},
    }
    append_jsonl(path, rec)
    events.publish(data.root, "ui_component", {
        "session_id": sid, "event_id": rec["id"], "pack": pack,
        "envelope": rec["envelope"],
    })
    return {"session_id": sid, "event_id": rec["id"], "components": checked["components"]}


def list_components(data: Data, session_id: str | None = None, *, after: str | None = None) -> dict:
    rows = read_jsonl(_components_path(data))
    if session_id:
        _check_session(session_id)
        rows = [r for r in rows if r.get("session_id") == session_id]
    if after:
        try:
            start = int(str(after).replace("uic-", ""))
        except ValueError:
            start = 0
        rows = [r for r in rows if int(str(r.get("id", "uic-0")).replace("uic-", "") or 0) > start]
    return {"count": len(rows), "components": rows[-50:]}


def submit_action(data: Data, session_id: str, action: dict, *, idempotency_key: str | None = None) -> dict:
    sid = _check_session(session_id)
    if not isinstance(action, dict):
        raise LFError("action 必须是 JSON 对象")
    atype = action.get("type")
    if not isinstance(atype, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,80}", atype):
        raise LFError("action.type 非法")
    if atype not in ALLOWED_ACTIONS:
        raise LFError("action.type 未获授权")
    payload = action.get("payload")
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise LFError("action.payload 必须是对象")
    try:
        size = len(json.dumps(action, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError) as e:
        raise LFError("action 无法序列化") from e
    if size > 256 * 1024:
        raise LFError("action 超过 256 KiB")
    path = _actions_path(data)
    rows = read_jsonl(path)
    key = str(idempotency_key).strip() if idempotency_key else ""
    if key:
        for r in rows:
            if r.get("idempotency_key") == key:
                old = json.dumps([r.get("session_id"), r.get("type"), r.get("payload")],
                                 ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                new = json.dumps([sid, atype, payload], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                if old != new:
                    raise LFError("同一动作编号对应不同内容或会话")
                return {"action": r, "idempotent": True}
    rec = {
        "id": f"uia-{uuid.uuid4().hex[:12]}", "session_id": sid, "type": atype,
        "payload": payload, "t": stamp(),
    }
    if key:
        rec["idempotency_key"] = key
        stored = append_jsonl(path, rec, idempotency_key=key)
        return {"action": stored, "idempotent": False}
    append_jsonl(path, rec)
    events.publish(data.root, "ui_action", {"session_id": sid, "action_id": rec["id"], "type": atype})
    return {"action": rec, "idempotent": False}


def poll_actions(data: Data, session_id: str, *, after: int | None = None, limit: int = 50) -> dict:
    sid = _check_session(session_id)
    if not isinstance(limit, int) or not 1 <= limit <= 200:
        raise LFError("limit 必须在 1..200")
    acked = {r.get("action_id") for r in read_jsonl(_acks_path(data)) if r.get("session_id") == sid}
    rows = [r for r in read_jsonl(_actions_path(data)) if r.get("session_id") == sid and r.get("id") not in acked]
    if after is not None:
        def _num(r):
            tail = str(r.get("id", "uia-0")).replace("uia-", "")
            try:
                return int(tail, 16) if any(c in "abcdef" for c in tail.lower()) else int(tail or 0)
            except ValueError:
                return 0
        rows = [r for r in rows if _num(r) > after]
    return {"session_id": sid, "count": len(rows[:limit]), "actions": rows[:limit]}


def ack_action(data: Data, session_id: str, action_id: str) -> dict:
    sid = _check_session(session_id)
    rows = read_jsonl(_actions_path(data))
    found = None
    for r in rows:
        if r.get("session_id") == sid and r.get("id") == action_id:
            found = r
            break
    if not found:
        raise LFError("动作不存在")
    found["acked"] = True
    append_jsonl(_acks_path(data), {"session_id": sid, "action_id": action_id, "t": stamp()})
    # 只追加 ack 事件，不重写历史文件
    events.publish(data.root, "ui_action_ack", {"session_id": sid, "action_id": action_id})
    return {"session_id": sid, "action_id": action_id, "acked": True}


def session_state(data: Data, session_id: str) -> dict:
    sid = _check_session(session_id)
    comps = [r for r in read_jsonl(_components_path(data)) if r.get("session_id") == sid]
    acts = [r for r in read_jsonl(_actions_path(data)) if r.get("session_id") == sid]
    return {"session_id": sid, "components": comps[-50:], "actions": acts[-100:],
            "latest_component": comps[-1]["id"] if comps else None,
            "latest_action": acts[-1]["id"] if acts else None}
