"""Shared model-context and validation tools for hosts and the standalone window."""
from __future__ import annotations

from . import stream31
from .store import Data, LFError


def context(data: Data, goal, question, history=None, materials=None, submitted: bool = False,
            grading_receipt=None, session_id: str = "studio", request_id=None, turn_id=None) -> dict:
    result = stream31.build_model_context(goal, question, history=history or [], materials=materials or [],
                                          submitted=submitted, grading_receipt=grading_receipt,
                                          session_id=session_id, request_id=request_id, turn_id=turn_id)
    return {"text": f"{result['mode']} · {len(result['messages'])} 条消息 · 上下文已脱敏",
            "data": result}


def validate(data: Data, kind: str, payload, submitted: bool = False) -> dict:
    if kind == "components":
        result = stream31.validate_components(payload, submitted=submitted)
    elif kind == "action":
        result = stream31.validate_action(payload)
    else:
        raise LFError("kind 必须是 components 或 action")
    return {"text": "校验通过", "data": result}
