"""Shared offline synchronization and safe text-link tools."""
from __future__ import annotations

from .sync31 import SyncClient
from .store import Data, LFError


def _client(data: Data, client_id: str, workspace_id: str, learner_id: str, goal_id: str) -> SyncClient:
    return SyncClient(data.root, client_id, workspace_id, learner_id, goal_id)


def sync(data: Data, client_id: str, workspace_id: str, learner_id: str, goal_id: str,
         action: str, value=None) -> dict:
    client = _client(data, client_id, workspace_id, learner_id, goal_id)
    value = value or {}
    if action == "create_change":
        result = client.create_change(value["task_id"], value["text"], base_version=value.get("base_version"),
                                      change_id=value.get("change_id"), request_id=value.get("request_id"), at=value.get("at"))
    elif action == "mark_sent":
        result = client.mark_sent(value["change_id"])
    elif action == "send":
        result = client.send_change(value["change_id"], confirm=value.get("confirm", True))
    elif action == "confirm":
        result = client.apply_confirmation(value["change_id"], value.get("confirmation"))
    elif action == "disconnect":
        result = client.disconnect()
    elif action == "reconnect":
        result = client.reconnect()
    elif action == "pull":
        result = client.pull(cursor=value.get("cursor"), after=value.get("after"), limit=value.get("limit", 100))
    elif action == "ingest":
        result = client.ingest_events(value["events"])
    elif action == "conflicts":
        result = client.conflicts(include_resolved=value.get("include_resolved", True))
    elif action == "diff":
        result = client.conflict_diffs(value["conflict_id"])
    elif action == "resolve":
        result = client.resolve_conflict(value["conflict_id"], value.get("choice", "local"), text=value.get("text"),
                                         new_task_id=value.get("new_task_id"), request_id=value.get("request_id"))
    elif action == "save_as":
        result = client.save_as(value["conflict_id"], value["new_task_id"], choice=value.get("choice", "local"),
                                text=value.get("text"), request_id=value.get("request_id"))
    elif action == "status":
        result = client.status()
    elif action == "storage":
        result = client.storage_status()
    elif action == "repair_storage":
        result = client.repair_storage(keep_events=value.get("keep_events", 256))
    else:
        raise LFError("未知同步操作")
    return {"text": "同步状态已保存", "data": result}


def link(data: Data, client_id: str, workspace_id: str, learner_id: str, goal_id: str,
         action: str, value=None) -> dict:
    client = _client(data, client_id, workspace_id, learner_id, goal_id)
    value = value or {}
    if action == "create":
        result = client.create_text_link(value["task_id"], quote=value.get("quote"), text=value.get("text"),
                                         start=value.get("start"), end=value.get("end"),
                                         ttl_seconds=value.get("ttl_seconds", 86400), request_id=value.get("request_id"))
    elif action == "resolve":
        result = client.resolve_text_link(value["link"])
    elif action == "renew":
        result = client.renew_text_link(value["link"], ttl_seconds=value.get("ttl_seconds", 86400),
                                        request_id=value.get("request_id"))
    else:
        raise LFError("未知链接操作")
    return {"text": "链接已处理", "data": result}
