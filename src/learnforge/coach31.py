"""Adapted from Gale resource selection and Anchor self-check. No visual assessment."""
from collections.abc import Mapping
from .store import LFError


def photo_steps(available, strategy):
    phone_available = True
    paper_available = True
    if isinstance(available, Mapping):
        phone_available = bool(available.get("phone", available.get("camera", available.get("phone_available", True))))
        paper_available = bool(available.get("paper", available.get("paper_available", True)))
    elif available is not None and not isinstance(available, bool):
        # A list of available tools/artifacts is treated as capability labels.
        labels = {str(item).lower() for item in available} if isinstance(available, (list, tuple, set)) else set()
        if labels:
            phone_available = bool(labels & {"phone", "camera", "smartphone"})
            paper_available = bool(labels & {"paper", "notebook", "worksheet"})
    elif available is False:
        phone_available = False


    subject = "用手机固定机位拍同一件静物" if phone_available else "选一件静物，直接用眼睛观察"
    change = "只改变白纸补光的位置" if paper_available else "只改变光线方向，从正面光换到侧光"
    lead = {"compare": "比较正面光和侧光前，先预测哪种更显纹理。",
            "try": "先预测哪一侧最暗，写下理由。",
            "example": "先看窗边物体背光面的阴影，再预测转动光源后的变化。"}[strategy]
    return [lead, f"{subject}，{change}。记录保持不变的条件。",
            "对照两次观察，描述一处阴影或纹理的变化。和预测一致吗？",
            "换成另一种表面的物体独立再试。原来的判断什么时候不成立？"]


def photography_self_check(checks: dict, *, artifact_id: str | None = None) -> dict:
    required = ("prediction", "controlled_variables", "observed_difference", "boundary")
    missing = [k for k in required if not isinstance(checks, dict) or not str(checks.get(k) or "").strip()]
    if missing:
        raise LFError("请补齐摄影自查项")
    return {"auto": False, "correct": None, "score": None,
            "status": "pending_review", "vision_performed": False,
            "artifact_id": artifact_id,
            "feedback": "已保存学习者自查。系统没有读取或分析图片，不能声称已看见作品。"}
