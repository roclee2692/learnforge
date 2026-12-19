"""Shared learning goals. Only learner observations are stored, never inferred mastery."""
import hashlib
import json
import re
import uuid
from urllib.parse import urlsplit

from . import human_skill, __version__
from .coach31 import photo_steps, photography_self_check
from .store import LFError, atomic_write_text, file_lock, stamp

METHODS = {
    "try": ("retrieval_first", "先不查资料，写下你会怎样完成目标，以及最没把握的一步。"),
    "compare": ("contrastive_pairs", "选两个相近案例，只改变一个条件。预测结果，再记录实际差异。"),
    "example": ("worked_example", "挑一个有过程的示例，解释关键一步。遮住这一步，尝试独立补全。"),
}
PHOTO = {
    "try": "用手机在窗边拍一个静物。拍之前预测哪一侧最暗，记录预测与成片的差别。",
    "compare": "固定机位和构图，分别用正面光和侧光拍同一静物。比较阴影和纹理，哪一张更接近目标？",
    "example": "先用白纸在窗户对侧给静物补光，观察暗部。撤掉白纸，再独立找到能保留暗部的角度。",
}


class Conflict(LFError):
    pass


def _text(value, limit=4000):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise LFError(f"请输入 1 至 {limit} 个字符")
    return value.strip()


def _method(data, goal, strategy, pack, bottleneck, equipment):
    if strategy not in METHODS:
        raise LFError("未知学习方法")
    code, task = METHODS[strategy]
    skill = human_skill.METHOD_LIBRARY[code]
    method = dict(skill_id="method:" + code, version=1, name=skill["name"], reason=skill["why"])
    photography = bool(re.search(r"摄影|拍照|人像|静物|纹理|窗边|反光|曝光|机位|photography", goal, re.I))
    if not pack and re.search("陶杯|陶瓷杯|陶艺", goal) and re.search("漏|渗", goal):
        return dict(method, name="渗漏排查", reason="先区分杯口溅水和杯身渗水，再验证判断。"), [
            "取已烧制的成品杯，擦干外壁，放在干纸上。倒入少量常温水，记录水位和开始时间。",
            "观察十分钟，记录第一处湿痕的位置。若没有湿痕，记下观察时长。",
            "换干纸，保持水位和时长相同，避免沿杯壁洒水，再试一次。两次结果能支持什么结论？"]
    if photography and not pack and (strategy == "compare" or equipment):
        resources = {"phone": equipment != "eyes", "paper": equipment == "both"}
        return dict(method, name="光线对照自查", skill_id="photo:contrast", photo_check=True,
                    reason="一次只改变一个条件，区分光线和材质的影响。",
                    limits="只记录自查，不会自动分析照片。"), photo_steps(resources, strategy)
    if photography:
        task = PHOTO[strategy]
    if not pack and strategy in ("try", "example"):
        from .experience31 import ExperienceStore
        learner = {"id": "local", "preference": "example" if strategy == "example" else "try",
                   "available": ["phone", "paper"] if photography else []}
        impression = ExperienceStore(data).recommend(
            learner=learner,
            task={"id": "goal", "type": "photography" if photography else "general", "text": goal},
            budget_minutes=20, bottleneck=bottleneck)
        if photography or impression.get("selection") != "built_in_fallback":
            plan = impression["plan"]
            selected = plan["steps"]
            method_snapshot = impression["method_snapshot"]
            method = {"skill_id": impression["method_id"], "version": impression["method_version"],
                      "name": method_snapshot.get("title", impression["method_id"]),
                      "reason": impression["rationale"]["note"],
                      "impression_id": impression["impression_id"],
                      "hint_order": plan.get("hint_order", []),
                      "stop": plan.get("stop"), "applicability": impression.get("current_applicability"),
                      "evidence_refs": [e.get("claim_id") for e in impression.get("evidence", []) if e.get("claim_id")]}
            steps = [s["instructions"] for s in selected] + [plan["independent_check"]["instructions"]]
            return method, steps
    if pack:
        if pack not in data.packs():
            raise LFError("学科包不存在")
        if bottleneck and strategy != "try":
            choice = human_skill.runtime_decision(data, pack, bottleneck=bottleneck,
                        task_type="study_method", record=False)["method"]
            if choice.get("steps") and choice.get("source") == "skill":
                method = choice
                task = str(choice["steps"][0])[:1000]
    return method, [task, f"围绕「{goal}」，脱离示例独立完成一次。写下过程、结果和卡点。",
                    "换一个条件或材料再试。哪些做法仍然有效？请写出一个失效的边界。"]


def _file(data):
    return data.p("learner", "journeys-v1.json")


def _load(data):
    path = _file(data)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _reply(row):
    next_step = row["next"] or "本轮观察已记录，掌握程度仍需独立复测。"
    last = row["history"][-1]["note"] if row["history"] else "尚无观察"
    return {"data": row, "text": f"{row['goal']} · {row['method']['name']}\n上次记录：{last}\n下一步：{next_step}\n任务 {row['id']} · 版本 {row['revision']}"}


def resume(data, goal_id=""):
    rows = _load(data)
    if not rows and not goal_id:
        return {"data": {}, "text": "还没有目标，用 lf_goal_start 开始。"}
    key = goal_id or next(reversed(rows))
    if key not in rows:
        raise LFError("找不到该学习目标")
    return _reply(rows[key])


def identity(data):
    return {"version": __version__, "workspace": hashlib.sha256(str(data.root.resolve()).encode()).hexdigest()[:16],
            "protocol": "3.1", "capabilities": ["goals", "observations", "resume"]}


def map_summaries(data):
    summaries = []
    for path in data.p("learner", "capability31").glob("*.json"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if state["goal_id"] == path.stem and isinstance(state["goal"]["text"], str):
                summaries.append(dict(id=path.stem, title=state["goal"]["text"], updated=state.get("updated_at", "")))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(summaries, key=lambda item: str(item["updated"]), reverse=True)


def catalog(data):
    rows = _load(data)
    return {**identity(data), "maps": map_summaries(data),
            "goals": [dict(id=row["id"], goal=row["goal"], revision=row["revision"], next=row["next"], total=len(row.get("steps") or []) or row["revision"] + int(bool(row["next"])))
                      for row in reversed(list(rows.values()))]}


def start(data, goal, strategy="try", pack="", bottleneck="", source="", task="", request_id="", equipment="", retest_of=""):
    goal = _text(goal, 240)
    if retest_of:
        retest_of = _text(retest_of, 64)
    if equipment not in ("", "eyes", "phone", "both"):
        raise LFError("未知器材选项")
    if goal in ("学会", "学习", "我想学", "我想学会", "？", "?"):
        raise LFError("想独立完成哪件事？例如，拍出能看清纹理的静物。")
    if pack:
        pack = _text(pack, 80)
    if bottleneck:
        bottleneck = _text(bottleneck, 160)
    if strategy not in ("try", "compare", "example"):
        raise LFError("未知学习方法")
    if source:
        source = _text(source, 1200)
        url = urlsplit(source)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise LFError("资料需使用 HTTPS 原文链接")
    if request_id:
        request_id = _text(request_id, 128)
    args = [goal, strategy, pack, bottleneck, source, task] + ([equipment] if equipment else [])
    if retest_of:
        args.append({"retest_of": retest_of})
    digest = hashlib.sha256(json.dumps(args).encode()).hexdigest()
    with file_lock(_file(data)):
        rows = _load(data)
        if request_id:
            for row in rows.values():
                if row["request_id"] == request_id:
                    if row["digest"] != digest:
                        raise Conflict("请求编号重复且目标内容不同")
                    return _reply(row)
        if retest_of:
            parent = rows.get(retest_of)
            if not parent or parent["next"] or parent["goal"] != goal or task:
                raise LFError("请选择已完成的同一目标进行独立复测")
            source, pack = parent.get("source", ""), parent.get("pack", "")
            method = dict(skill_id="method:retrieval_first", version=1, name="独立复测",
                          reason="先独立完成，再对照上次的记录，避免误把熟悉感当成掌握。")
            steps = [f"不看旧记录，换个新例子完成「{goal}」。写下做法和结果。",
                     "打开上次记录，对比两次的结果。哪一步能独立做到？哪里还需要帮助？"]
        else:
            method, steps = _method(data, goal, strategy, pack, bottleneck, equipment)
        if task:
            steps[0] = _text(task, 1000)
            method = dict(method, reason="第一步由你指定，方法仅供参考。", custom_task=True)
        gid = uuid.uuid4().hex
        row = dict(id=gid, revision=0, goal=goal, method=method, strategy=strategy,
                   pack=pack, bottleneck=bottleneck, steps=steps, next=steps[0], history=[],
                   source=source, verification="unverified", updated=stamp(),
                   request_id=request_id, digest=digest)
        if retest_of:
            row["retest_of"] = retest_of
        rows[gid] = row
        atomic_write_text(_file(data), json.dumps(rows, ensure_ascii=False))
        return _reply(row)


def observe(data, goal_id, revision, note, request_id):
    note = _text(note)
    request_id = _text(request_id, 128)
    if type(revision) is not int or revision < 0:
        raise LFError("任务版本无效")
    with file_lock(_file(data)):
        rows = _load(data)
        if goal_id not in rows:
            raise LFError("找不到该学习目标")
        row = rows[goal_id]
        for event in row["history"]:
            if event["request_id"] == request_id:
                if event["note"] != note or event["revision"] != revision:
                    raise Conflict("同一提交编号对应不同内容")
                return _reply(row)
        if row["revision"] != revision or not row["next"]:
            raise Conflict("学习进度已经改变，请刷新后核对，草稿已保留")
        if not re.sub(r"[，。！!？?、…\s.]", "", note) or re.fullmatch(
                r"(我)?(不知道|不会|不懂|没懂|不知道怎么做|不会做|卡住了|没思路|不知道呀)[啊呀呢了。！？?！!]*", note):
            raise LFError("先停在这一步。可以先写“我试了___，但在___卡住了”，也可以点下方提示。")
        row["history"].append(dict(note=note, revision=revision, request_id=request_id,
                                   task=row["next"], at=stamp(), kind="self_report",
                                   skill_id=row["method"]["skill_id"], version=row["method"]["version"]))
        if row["method"].get("impression_id"):
            from .experience31 import ExperienceStore
            impression = ExperienceStore(data)._impressions().get(row["method"]["impression_id"])
            if impression:
                selected = impression["plan"]["steps"]
                step = (selected[revision] if revision < len(selected)
                        else impression["plan"]["independent_check"])
                adoption = ExperienceStore(data).record_step(
                    row["method"]["impression_id"], step["id"], outcome="completed",
                    request_id="journey:" + request_id, hints_used=0,
                    evidence={"note": note, "new_sample": revision >= len(selected)})
                row["history"][-1]["adoption_recorded"] = adoption.get("adoption_recorded", False)
                row["history"][-1]["actual_step_id"] = step["id"]
        if row["method"].get("photo_check") and revision + 1 == len(row["steps"]) and not row["method"].get("custom_task"):
            fields = ("prediction", "controlled_variables", "observed_difference", "boundary")
            row["self_check"] = photography_self_check(dict(zip(fields, [e["note"] for e in row["history"]])))
        row.update(revision=revision+1, updated=stamp(),
                   next=row["steps"][revision+1] if revision+1 < len(row["steps"]) else "")
        rows[goal_id] = rows.pop(goal_id)
        atomic_write_text(_file(data), json.dumps(rows, ensure_ascii=False))
        return _reply(row)


def list_goals(data):
    result = catalog(data)
    return {"data": result, "text": json.dumps(result, ensure_ascii=False)}


def tools():
    string = {"type": "string"}
    def tool(name, fn, desc, fields, required):
        props = {key: ({"type": "integer"} if key == "revision" else string) for key in fields.split()}
        return dict(name=name, fn=fn, description=desc,
                    schema={"type": "object", "properties": props, "required": required, "additionalProperties": False})
    return [
        tool("lf_goal_start", start, "任意领域开始学习。strategy 选 try、compare 或 example。可提供具体首项 task、原文 source 和稳定 request_id。摄影器材 equipment 可选 eyes、phone、both（手机和白纸）。",
             "goal strategy pack bottleneck source task request_id equipment retest_of", ["goal"]),
        tool("lf_goal_resume", resume, "继续指定目标，省略 goal_id 返回最近进度和观察。", "goal_id", []),
        tool("lf_goal_observe", observe, "记录用户实际观察，非评分。使用上次返回的 revision 和新 request_id，重试复用同一编号。",
             "goal_id revision note request_id", ["goal_id", "revision", "note", "request_id"]),
        tool("lf_goal_list", list_goals,
             "列出本机目标及仓库标识。", "", []),
    ]
