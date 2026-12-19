"""Shared service-facing capability-map workflows for MCP, web and CLI."""
from __future__ import annotations

import json

from .capability31 import CapabilityMap, PackRegistry
from .store import Data, LFError


def _present(result: dict) -> dict:
    out = dict(result)
    task = out.get("task") or out.get("next_task")
    if isinstance(task, dict):
        task = dict(task)
        task.setdefault("display_action", task.get("action"))
        task.setdefault("display_completion_criterion", task.get("completion_criterion"))
        out["task"] = task
        out["next_task"] = task
    return out


def _reply(result: dict) -> dict:
    result = _present(result)
    task = result.get("task") or result.get("next_task") or {}
    text = task.get("action") or result.get("reason") or result.get("status") or "已保存"
    return {"text": text, "data": result}


def start(data: Data, goal: str, known_parts=None, minutes: int = 20, materials=None,
          success_criterion: str = "", capabilities=None, goal_id: str = "current", preferences=None) -> dict:
    if not isinstance(goal_id, str) or not goal_id:
        raise LFError("goal_id 不能为空")
    # Explicit defaults make the first screen actionable. They are returned as
    # plan assumptions rather than questions that block a first genuine attempt.
    known = [] if known_parts is None else known_parts
    available = [] if materials is None else materials
    criterion = success_criterion.strip() if isinstance(success_criterion, str) else ""
    if not criterion and isinstance(goal, str) and goal.strip():
        criterion = f"脱离示例完成一次「{goal.strip()}」的可观察结果，并说明检查过程与尚未验证的边界。"
    cm = CapabilityMap(data, goal_id)
    result = cm.start(goal=goal, known_parts=known, minutes=minutes, materials=available,
                      success_criterion=criterion, capabilities=capabilities,
                      preferences=preferences)
    result["assumptions"] = {"known_parts": known, "materials": available,
                             "minutes": minutes, "success_criterion": criterion}
    return _reply(result)


def status(data: Data, goal_id: str = "current") -> dict:
    cm = CapabilityMap(data, goal_id)
    snap = cm.snapshot()
    current = _present(cm.next_task())
    return _reply({"goal_id": goal_id, "state": snap, "branches": cm.branches(), **current})


def edit(data: Data, goal_id: str, action: str, capability_id: str = "", value=None) -> dict:
    cm = CapabilityMap(data, goal_id)
    if action == "revise_criterion":
        result = cm.revise_criterion(str(value or ""))
    elif action == "skip_known":
        result = cm.skip_known(capability_id, str(value or "学习者明确标记为已会；这不是掌握证据"))
    elif action == "split":
        result = cm.split_capability(capability_id, value)
    elif action == "merge":
        if not isinstance(value, list):
            raise LFError("合并能力需要 capability_id 列表")
        result = cm.merge_capabilities(value)
    elif action == "add_prerequisite":
        result = cm.add_prerequisite(capability_id, str(value or ""))
    elif action == "pause":
        result = cm.pause(capability_id or None)
    elif action == "resume":
        result = cm.resume(capability_id or None)
    elif action == "revise_budget":
        result = cm.revise_budget(value)
    elif action == "material_loss":
        if not isinstance(value, dict):
            raise LFError("material_loss 需要 {material, substitutes?}")
        result = cm.material_loss(value.get("material"), substitutes=value.get("substitutes"))
    elif action == "record_result":
        if not isinstance(value, dict) or not isinstance(value.get("passed"), bool) or not value.get("observation"):
            raise LFError("record_result 需要 passed 布尔值和 observation")
        kwargs = {k: value[k] for k in ("answer", "artifact", "materials", "retest", "evidence_ref") if k in value}
        result = cm.record_result(capability_id, value["passed"], value["observation"], **kwargs)
    elif action == "failed_retest":
        result = cm.failed_retest(capability_id, str(value or ""))
    elif action == "counterexample":
        result = cm.new_counterexample(capability_id, str(value or ""))
    else:
        raise LFError("未知能力地图操作")
    return _reply(result)


def pack(data: Data, goal_id: str, action: str, pack_id: str, value=None) -> dict:
    cm = CapabilityMap(data, goal_id)
    if action == "preview":
        result = cm.preview_promotion(pack_id, evidence_refs=(value or {}).get("evidence_refs") if isinstance(value, dict) else value,
                                      expected_version=(value or {}).get("expected_version") if isinstance(value, dict) else None)
    elif action == "promote":
        result = cm.promote(pack_id, evidence_refs=(value or {}).get("evidence_refs") if isinstance(value, dict) else value,
                            expected_version=(value or {}).get("expected_version") if isinstance(value, dict) else None,
                            idempotency_key=(value or {}).get("idempotency_key") if isinstance(value, dict) else None)
    elif action == "import":
        if not isinstance(value, dict):
            raise LFError("导入需要公开包对象")
        result = PackRegistry(data).import_pack(value)
    elif action == "rollback":
        result = cm.rollback_pack(pack_id, to_version=value)
    elif action == "export":
        result = cm.export_public(pack_id, version=value)
    else:
        raise LFError("未知学科包操作")
    return _reply(result)
