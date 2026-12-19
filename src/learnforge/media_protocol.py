"""可扩展教学媒介协议（Stage 9）。

八项标准能力 + 外部适配器桩。所有能力都有参数 Schema、权限声明、产物登记与验证状态；
没有外部软件时返回明确的 stub 标记，不伪造已生成音频/动画/视频。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import curation, events, genui
from .store import Data, LFError, append_jsonl, read_jsonl, stamp

CAPABILITIES = {
    "find_resource": {
        "description": "按学科/知识点/任务检索已登记资源（含 curated seed）",
        "permissions": ["read:resources"],
        "input": {"required": [], "properties": {
            "pack": {"type": "string", "max": 64}, "concept": {"type": "string", "max": 120},
            "task_type": {"enum": list(curation.TASK_TYPES)}, "goal": {"type": "string", "max": 500},
            "limit": {"type": "integer", "min": 1, "max": 50}}},
        "output": "curation.search_resources",
    },
    "verify_resource": {
        "description": "按证据核查资源并计算三级状态；网络资源离线不可升级为原件",
        "permissions": ["read:resources", "verify:resources"],
        "input": {"required": ["resource"], "properties": {
            "resource": {"type": "object"}, "pack": {"type": "string", "max": 64}}},
        "output": "curation.verify_resource",
    },
    "recommend_resource": {
        "description": "按学习效果优先策略推荐原始资源",
        "permissions": ["read:resources"],
        "input": {"required": [], "properties": {
            "pack": {"type": "string", "max": 64}, "concept": {"type": "string", "max": 120},
            "task_type": {"enum": list(curation.TASK_TYPES)}, "limit": {"type": "integer", "min": 1, "max": 50}}},
        "output": "curation.recommend_resources",
    },
    "render_interactive": {
        "description": "校验并下发声明式 GenUI 组件 envelope",
        "permissions": ["render:genui"],
        "input": {"required": ["envelope"], "properties": {
            "envelope": {"type": "object"}, "session_id": {"type": "string", "max": 64}}},
        "output": "genui.validate_envelope",
    },
    "generate_audio": {
        "description": "登记发音/音频候选；无真实 TTS/词典音频时返回 stub 标记",
        "permissions": ["write:artifacts"],
        "input": {"required": ["pack", "text"], "properties": {
            "pack": {"type": "string", "max": 64}, "text": {"type": "string", "max": 500},
            "lang": {"type": "string", "max": 20}, "voice": {"type": "string", "max": 80}}},
        "output": "artifact",
    },
    "generate_animation": {
        "description": "生成教学动画分镜/产物登记；未安装 Manim 时只返回可审阅分镜桩",
        "permissions": ["write:artifacts"],
        "input": {"required": ["pack", "topic"], "properties": {
            "pack": {"type": "string", "max": 64}, "topic": {"type": "string", "max": 500},
            "steps": {"type": "array", "items": {"type": "string"}, "maxItems": 20}}},
        "output": "artifact",
    },
    "generate_video": {
        "description": "生成教学视频分镜/产物登记；未安装 givemotion 时只返回可审阅分镜桩",
        "permissions": ["write:artifacts"],
        "input": {"required": ["pack", "topic"], "properties": {
            "pack": {"type": "string", "max": 64}, "topic": {"type": "string", "max": 500},
            "script": {"type": "string", "max": 8000}}},
        "output": "artifact",
    },
    "register_artifact": {
        "description": "登记任意来源/类型/版本的课程产物，必须带目标知识点与验证状态",
        "permissions": ["write:artifacts"],
        "input": {"required": ["artifact"], "properties": {"artifact": {"type": "object"}}},
        "output": "artifact",
    },
}

ADAPTERS = {
    "video_transcript": {"status": "stub", "capability": "find_resource", "external_install": False,
                         "description": "VideoTranscript 类接口：返回时间戳片段契约，不下载视频"},
    "comment_miner": {"status": "stub", "capability": "verify_resource", "external_install": False,
                      "description": "CommentMiner 类接口：只返回可复核的评论分析占位结果"},
    "dictionary_audio": {"status": "stub", "capability": "generate_audio", "external_install": False,
                         "description": "词典真录音优先；本地无音频时返回 none"},
    "browser_tts": {"status": "stub", "capability": "generate_audio", "external_install": False,
                    "description": "浏览器 Web Speech 合成；界面必须标注 TTS"},
    "manim": {"status": "optional", "capability": "generate_animation", "external_install": True,
              "description": "Manim 适配器：未安装时只返回分镜，不声称已渲染"},
    "givemotion": {"status": "optional", "capability": "generate_video", "external_install": True,
                   "description": "givemotion 适配器：未安装时只返回分镜，不声称已生成视频"},
}


def _validate_input(spec: dict, params: dict) -> None:
    if not isinstance(params, dict):
        raise LFError("能力参数必须是 JSON 对象")
    props = spec.get("input", {}).get("properties", {})
    required = spec.get("input", {}).get("required", [])
    for k in required:
        if k not in params:
            raise LFError(f"缺少能力参数 {k}")
    for k, v in params.items():
        if k not in props:
            raise LFError(f"能力参数不允许字段 {k}")
        rule = props[k]
        typ = rule.get("type")
        if typ == "string" and not isinstance(v, str):
            raise LFError(f"参数 {k} 必须是字符串")
        if typ == "string" and len(v) > rule.get("max", 100000):
            raise LFError(f"参数 {k} 过长")
        if typ == "integer" and (isinstance(v, bool) or not isinstance(v, int)):
            raise LFError(f"参数 {k} 必须是整数")
        if typ == "integer":
            if "min" in rule and v < rule["min"]:
                raise LFError(f"参数 {k} 小于下限")
            if "max" in rule and v > rule["max"]:
                raise LFError(f"参数 {k} 超过上限")
        if typ == "object" and not isinstance(v, dict):
            raise LFError(f"参数 {k} 必须是对象")
        if typ == "array" and not isinstance(v, list):
            raise LFError(f"参数 {k} 必须是数组")
        if "enum" in rule and v not in rule["enum"]:
            raise LFError(f"参数 {k} 不在允许值内")


def list_capabilities() -> dict:
    return {"count": len(CAPABILITIES), "capabilities": [
        {"name": k, **v} for k, v in sorted(CAPABILITIES.items())], "adapters": ADAPTERS,
        "policy": "能力只声明契约；外部适配器缺失时返回 stub/optional，不伪造产物"}


def describe_capability(name: str) -> dict:
    if name not in CAPABILITIES:
        raise LFError(f"未知教学媒介能力 {name}")
    return {"name": name, **CAPABILITIES[name]}


def _artifact_path(data: Data, pack: str) -> Path:
    return data.p("packs", pack, "artifacts.jsonl")


def register_artifact(data: Data, artifact: dict) -> dict:
    if not isinstance(artifact, dict):
        raise LFError("产物必须是 JSON 对象")
    for k in ("pack", "kind", "title", "source", "version"):
        if not str(artifact.get(k) or "").strip():
            raise LFError(f"产物缺少字段 {k}")
    pack = str(artifact["pack"])
    data.pack(pack)
    ver = str(artifact.get("verification") or "unverified")
    if ver not in curation.VERIFICATION:
        raise LFError("verification 只能是 verified_original / summary_only / unverified")
    if ver == "verified_original" and not str(artifact.get("evidence") or "").strip():
        raise LFError("产物自报 verified_original 但没有 evidence，拒绝登记")
    if not isinstance(artifact.get("targets"), list) or not artifact.get("targets"):
        raise LFError("产物必须声明 targets 目标知识点列表")
    rec = dict(artifact)
    rec["id"] = f"art-{len(read_jsonl(_artifact_path(data, pack))) + 1:04d}"
    rec["created"] = stamp()
    rec["verification"] = ver
    rec["source"] = str(rec["source"])
    rec["kind"] = str(rec["kind"])
    rec["targets"] = [str(x) for x in rec["targets"]]
    append_jsonl(_artifact_path(data, pack), rec)
    events.publish(data.root, "artifact", {"pack": pack, "artifact_id": rec["id"], "kind": rec["kind"]})
    return rec


def _sha_payload(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _stub_artifact(data: Data, pack: str, kind: str, title: str, payload: dict) -> dict:
    art = {
        "pack": pack, "kind": kind, "title": title, "source": "local_contract_stub",
        "version": "0.1-stub", "verification": "unverified",
        "targets": payload.pop("_targets", []), "payload_sha256": _sha_payload(payload),
        "status": "stub", "payload": payload,
        "note": "未安装外部适配器或未执行真实渲染；这是可审阅契约桩，不是已生成媒体。",
    }
    if not art["targets"]:
        art["targets"] = ["general"]
    return register_artifact(data, art)


def invoke(data: Data, capability: str, params: dict, *, approved: bool = False) -> dict:
    if capability not in CAPABILITIES:
        raise LFError(f"未知教学媒介能力 {capability}")
    spec = CAPABILITIES[capability]
    _validate_input(spec, params or {})
    p = params or {}
    if capability == "find_resource":
        return {"capability": capability, "permissions": spec["permissions"],
                "result": curation.search_resources(data, pack=p.get("pack"), concept=p.get("concept"),
                                                    task_type=p.get("task_type", "final_exam"),
                                                    goal=p.get("goal"), limit=p.get("limit", 10))}
    if capability == "verify_resource":
        return {"capability": capability, "permissions": spec["permissions"],
                "result": curation.verify_resource(data, p["resource"], pack=p.get("pack"))}
    if capability == "recommend_resource":
        return {"capability": capability, "permissions": spec["permissions"],
                "result": curation.recommend_resources(data, pack=p.get("pack"), concept=p.get("concept"),
                                                       task_type=p.get("task_type", "final_exam"),
                                                       limit=p.get("limit", 10))}
    if capability == "render_interactive":
        result = genui.validate_envelope(p["envelope"])
        return {"capability": capability, "permissions": spec["permissions"],
                "approved": bool(approved), "result": result}
    if capability == "generate_audio":
        return {"capability": capability, "permissions": spec["permissions"],
                "requires_approval": True,
                "result": _stub_artifact(data, p["pack"], "audio", f"发音候选：{p['text'][:40]}",
                                         {"text": p["text"], "lang": p.get("lang", "de-DE"),
                                          "voice": p.get("voice", "browser-tts"), "_targets": ["pronunciation"]})}
    if capability == "generate_animation":
        return {"capability": capability, "permissions": spec["permissions"],
                "requires_approval": True,
                "result": _stub_artifact(data, p["pack"], "animation", f"动画分镜：{p['topic'][:40]}",
                                         {"topic": p["topic"], "steps": p.get("steps", []),
                                          "adapter": "manim", "_targets": ["visualization"]})}
    if capability == "generate_video":
        return {"capability": capability, "permissions": spec["permissions"],
                "requires_approval": True,
                "result": _stub_artifact(data, p["pack"], "video", f"视频分镜：{p['topic'][:40]}",
                                         {"topic": p["topic"], "script": p.get("script", ""),
                                          "adapter": "givemotion", "_targets": ["video"]})}
    if capability == "register_artifact":
        return {"capability": capability, "permissions": spec["permissions"],
                "approved": bool(approved), "result": register_artifact(data, p["artifact"])}
    raise LFError(f"能力未实现：{capability}")


def list_artifacts(data: Data, pack: str) -> dict:
    data.pack(pack)
    rows = read_jsonl(_artifact_path(data, pack))
    return {"pack": pack, "count": len(rows), "artifacts": rows}


def adapter_contract(adapter: str) -> dict:
    if adapter not in ADAPTERS:
        raise LFError(f"未知适配器 {adapter}")
    name = adapter

    def make(payload: dict) -> dict:
        return {"adapter": name, "status": ADAPTERS[adapter]["status"],
                "external_install": ADAPTERS[adapter]["external_install"],
                "verification": "unverified", "payload": payload,
                "note": "契约桩：不含真实外部产物，不得宣称为已生成媒体。"}

    if adapter == "video_transcript":
        return make({"segments": [{"start": 0, "end": 30, "text": "（示例时间戳片段，需真实适配器填充）"}],
                     "url": "https://example.invalid/video"})
    if adapter == "comment_miner":
        return make({"analyzed": False, "watch_value": None, "reason": "未安装 CommentMiner"})
    if adapter == "dictionary_audio":
        return make({"available": False, "source": "none"})
    if adapter == "browser_tts":
        return make({"available": True, "source": "tts", "engine": "browser"})
    if adapter == "manim":
        return make({"rendered": False, "steps": ["概念图", "公式", "例题"]})
    if adapter == "givemotion":
        return make({"rendered": False, "storyboard": ["开场", "讲解", "总结"]})
    return make({})
