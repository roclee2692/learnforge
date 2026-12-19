"""Owner-scoped artifact, evidence, domain and timing tools."""
from __future__ import annotations

from pathlib import Path

from .evidence31 import EvidenceSystem
from .store import Data, LFError


def _system(data: Data, clock=None) -> EvidenceSystem:
    return EvidenceSystem(data, clock=clock)


def _reply(value) -> dict:
    text = value.get("status") or value.get("event") or value.get("message") or "已保存" if isinstance(value, dict) else "已保存"
    return {"text": str(text), "data": value}


def artifact(data: Data, owner: str, action: str, artifact_id: str = "", value=None) -> dict:
    store = _system(data).artifacts
    value = value or {}
    if action == "create_text":
        result = store.create_text(owner, value.get("text", ""), **{k: v for k, v in value.items() if k != "text"})
    elif action == "create_file":
        result = store.create_file(owner, value["path"], **{k: v for k, v in value.items() if k != "path"})
    elif action == "replace_text":
        result = store.replace_text(owner, artifact_id, value.get("text", ""), **{k: v for k, v in value.items() if k != "text"})
    elif action == "replace_file":
        result = store.replace_file(owner, artifact_id, value["path"], **{k: v for k, v in value.items() if k != "path"})
    elif action == "preview":
        result = store.preview(owner, artifact_id, version=value.get("version"), max_chars=value.get("max_chars", 2000))
    elif action == "review":
        result = store.review(owner, artifact_id, int(value["version"]), **{k: v for k, v in value.items() if k != "version"})
    elif action == "reference":
        result = store.reference(owner, artifact_id, value["target"], **{k: v for k, v in value.items() if k != "target"})
    elif action == "withdraw":
        result = store.withdraw(owner, artifact_id, reason=value.get("reason", ""))
    elif action == "export":
        result = store.export_bundle(owner, value["path"], value.get("artifact_ids"))
    elif action == "reimport":
        result = store.reimport(value["bundle"], owner=owner, on_duplicate=value.get("on_duplicate", "skip"))
    elif action == "list":
        result = {"artifacts": store.list(owner, include_withdrawn=value.get("include_withdrawn", True))}
    else:
        raise LFError("未知作品操作")
    return _reply(result)


def evidence(data: Data, owner: str, action: str, task_id: str, value=None) -> dict:
    store = _system(data).evidence
    value = value or {}
    if action == "immediate_correction":
        result = store.immediate_correction(owner, task_id, value["capability"], **{k: v for k, v in value.items() if k != "capability"})
    elif action == "delayed_retest":
        result = store.delayed_retest(owner, task_id, value["capability"], **{k: v for k, v in value.items() if k != "capability"})
    elif action == "unfamiliar_transfer":
        result = store.unfamiliar_transfer(owner, task_id, value["capability"], **{k: v for k, v in value.items() if k != "capability"})
    elif action == "submit":
        result = store.submit(owner, task_id, value["submission_id"], **{k: v for k, v in value.items() if k != "submission_id"})
    elif action == "withdraw_task":
        result = store.withdraw_task(owner, task_id, reason=value.get("reason", ""))
    elif action == "summary":
        result = store.summary(owner, capability=value.get("capability"))
    else:
        raise LFError("未知复测操作")
    return _reply(result)


def photography(data: Data, owner: str, workflow_id: str, action: str, value=None) -> dict:
    flow = _system(data).evidence.photography(owner, workflow_id)
    value = value or {}
    if action == "predict":
        result = flow.predict(value["prediction"], **{k: v for k, v in value.items() if k != "prediction"})
    elif action == "compare":
        result = flow.compare(value["comparison"], **{k: v for k, v in value.items() if k != "comparison"})
    elif action == "reflect":
        result = flow.reflect(value["boundary"], **{k: v for k, v in value.items() if k != "boundary"})
    elif action == "next_condition":
        condition = value.get("condition", value.get("next_condition"))
        if not condition or condition != value.get("next_condition", condition):
            raise LFError("请提供唯一的下一次实验条件")
        result = flow.next_condition(condition, **{k: v for k, v in value.items() if k not in ("condition", "next_condition")})
    elif action == "status":
        result = flow.status()
    else:
        raise LFError("未知摄影步骤")
    return _reply(result)


def german(data: Data, owner: str, action: str, value=None) -> dict:
    german = _system(data).german
    value = value or {}
    if action == "record":
        result = german.record(owner, value["dimension"], value["submission_id"],
                               **{k: v for k, v in value.items() if k not in ("dimension", "submission_id")})
    elif action == "spelling":
        result = german.record_spelling(owner, value["submission_id"], value["expected"], value["given"],
                                        **{k: v for k, v in value.items() if k not in ("submission_id", "expected", "given")})
    elif action == "recover_media":
        result = german.recover_media(owner, value["evidence_id"], value["artifact_ref"],
                                      **{k: v for k, v in value.items() if k not in ("evidence_id", "artifact_ref")})
    elif action == "summary":
        result = german.summary(owner)
    else:
        raise LFError("未知德语证据操作")
    return _reply(result)


def timing(data: Data, owner: str, action: str, value=None) -> dict:
    ledger = _system(data).timing
    value = value or {}
    if action == "record":
        result = ledger.record_segment(owner, value["segment_id"], value["kind"], value["start"], value["end"],
                                       client=value.get("client", "local"), task_id=value.get("task_id"),
                                       state=value.get("state", "active"), details=value.get("details"))
    elif action == "start":
        result = ledger.start_segment(owner, value["segment_id"], value["kind"], client=value.get("client", "local"),
                                      task_id=value.get("task_id"), state=value.get("state", "active"),
                                      start=value.get("start"), details=value.get("details"))
    elif action == "stop":
        result = ledger.stop_segment(owner, value["segment_id"], client=value.get("client", "local"), end=value.get("end"))
    elif action == "summary":
        result = ledger.summary(owner, task_id=value.get("task_id"))
    else:
        raise LFError("未知计时操作")
    return _reply(result)


def timeline(data: Data, owner: str) -> dict:
    system = _system(data)
    return _reply({"timeline": system.timeline(owner), "summary": system.summary(owner)})
