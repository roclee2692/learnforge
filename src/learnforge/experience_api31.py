"""Thin shared API for provenance-backed executable Human Skills."""
from __future__ import annotations

from .experience31 import ExperienceStore
from .store import Data, LFError


def _reply(value) -> dict:
    if isinstance(value, dict):
        text = value.get("reason") or value.get("statement") or value.get("title") or value.get("status") or value.get("id") or "已保存"
    else:
        text = "已保存"
    return {"text": str(text), "data": value}


def material(data: Data, material: dict, root: str | None = None) -> dict:
    store = ExperienceStore(data)
    adapter = None
    if root:
        from .experience31 import LocalMaterialAdapter
        adapter = LocalMaterialAdapter(root)
    return _reply(store.ingest_material(material, adapter=adapter))


def claim(data: Data, action: str, value: dict) -> dict:
    store = ExperienceStore(data)
    if action == "add":
        result = store.add_claim(value)
    elif action == "review":
        result = store.review_claim(value["claim_id"], reviewer=value.get("reviewer", "local.reviewer"),
                                    decision=value["decision"], rationale=value.get("rationale", ""),
                                    applicability=value.get("applicability"), request_id=value.get("request_id"))
    elif action == "failure":
        result = store.review_failure(value)
    elif action == "support":
        result = store.independent_support(value["claim_group"])
    elif action == "report":
        result = store.provenance_report()
    else:
        raise LFError("未知主张操作")
    return _reply(result)


def method(data: Data, action: str, method_id: str = "", value: dict | None = None) -> dict:
    store = ExperienceStore(data)
    value = value or {}
    if action == "create":
        result = store.create_method(value, request_id=value.get("request_id"))
    elif action == "review":
        result = store.review_method(method_id, reviewer=value.get("reviewer", "local.reviewer"),
                                     decision=value.get("decision", "approved"), rationale=value.get("rationale", ""),
                                     request_id=value.get("request_id"))
    elif action == "publish":
        result = store.publish_method(method_id, reviewer=value.get("reviewer"), rationale=value.get("rationale", ""),
                                      request_id=value.get("request_id"))
    elif action == "withdraw":
        result = store.withdraw_method(method_id, reviewer=value.get("reviewer", "local.reviewer"),
                                       rationale=value.get("rationale", ""), request_id=value.get("request_id"))
    elif action == "rollback":
        result = store.rollback_method(method_id, int(value["version"]), reviewer=value.get("reviewer", "local.reviewer"),
                                       rationale=value.get("rationale", ""), request_id=value.get("request_id"))
    elif action == "list":
        result = {"methods": store.list_methods()}
    else:
        raise LFError("未知方法生命周期操作")
    return _reply(result)


def recommend(data: Data, learner: dict, task, budget_minutes: float = 20, bottleneck: str = "",
              method_id: str | None = None, record: bool = True) -> dict:
    store = ExperienceStore(data)
    if isinstance(task, str):
        task = {"id": "current", "type": "general", "text": task}
    result = store.recommend(learner=learner, task=task, budget_minutes=budget_minutes,
                             bottleneck=bottleneck, method_id=method_id, record=record)
    plan = result.get("plan") or {}
    first = (plan.get("steps") or [{}])[0]
    return {"text": first.get("instructions") or first.get("text") or "已生成方法", "data": result}


def compare(data: Data, learner: dict, task, budget_minutes: float = 20, bottleneck: str = "") -> dict:
    store = ExperienceStore(data)
    if isinstance(task, str):
        task = {"id": "controlled", "type": "general", "text": task}
    return _reply(store.compare_strategies(learner=learner, task=task, budget_minutes=budget_minutes,
                                           bottleneck=bottleneck))


def override(data: Data, action: str, value: dict) -> dict:
    store = ExperienceStore(data)
    if action == "set":
        result = store.set_method_override(value["method_id"], learner_id=value["learner_id"], task_id=value["task_id"],
                                           reason=value.get("reason", "手动选择"), request_id=value.get("request_id"))
    elif action == "undo":
        result = store.undo_method_override(value.get("override_id"), learner_id=value.get("learner_id"),
                                            task_id=value.get("task_id"), clear_all=bool(value.get("clear_all")),
                                            reason=value.get("reason", "手动撤销"), request_id=value.get("request_id"))
    else:
        raise LFError("未知手选操作")
    return _reply(result)


def step(data: Data, impression_id: str, step_id: str, outcome: str, request_id: str,
         learner_id: str | None = None, hints_used: int = 0, minutes: float | None = None,
         evidence=None, note: str = "") -> dict:
    result = ExperienceStore(data).record_step(impression_id, step_id, outcome=outcome, request_id=request_id,
                                               learner_id=learner_id, hints_used=hints_used, minutes=minutes,
                                               evidence=evidence, note=note)
    return _reply(result)


def adoption(data: Data, learner_id: str = "") -> dict:
    return _reply(ExperienceStore(data).adoption_report(learner_id=learner_id or None))
