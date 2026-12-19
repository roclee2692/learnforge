"""lf 命令行。所有命令都支持 --json，给宿主（Claude Code、Codex、Hermes……）解析用。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import book, grade as grading, human_skill, model, pipeline, verifiers
from .store import MARKER, Data, LFError, append_jsonl, read_jsonl, register, set_yaml_key, stamp

JSON = False


def emit(obj, human=None):
    if JSON or human is None:
        print(json.dumps(obj, ensure_ascii=False, indent=1, default=str))
    else:
        human(obj)


def parse_given(s):
    if s == "-":
        s = sys.stdin.read()
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return s


# ---------------------------------------------------------------- 初始化

DATA_FILES = {
    MARKER: "# LearnForge 数据仓库配置\nreview_every_days: 7      # 复习节奏由你定，系统只决定复习什么\n"
            "default_minutes: 60\n",
    "learner/profile.md": "# 学习偏好\n\n- 先给结论，再讲为什么\n",
    "learner/teaching-notes.md": "# 什么讲法对我有效\n\n（由 lf-teach 和进化模块追加，人写的条目标 [human]）\n",
    "ledger/attempts.jsonl": "",
    "ledger/errors.jsonl": "",
    "holdout/README.md": "# 盲测卷（锁定）\n\n每门课留一套不练的真题放这里，只能通过 `lf holdout` 使用。\n"
                         "出题、讲解、进化模块都不能读写这个目录。\n",
    "sessions/.keep": "",
    ".gitignore": "learner/mastery.json\n.DS_Store\n",
    ".claude/settings.json": json.dumps({"permissions": {"deny": [
        "Read(./holdout/**)", "Edit(./holdout/**)", "Write(./holdout/**)",
        "Bash(cat holdout/*)", "Bash(cat ./holdout/*)"]}}, indent=2) + "\n",
}

PACK_FILES = {
    "pack.yaml": "name: {name}\nmode: {mode}            # general：通用学习；exam：以盲测分为验收；growth：以项目和面试为验收\n"
                 "exam_date: null\ntextbook: null\nscope: null\n",
    "map.yaml": "# 能力地图：章节 → 知识点 → 前置依赖\nchapters: []\n",
    "blueprint.yaml": "# 考点权重（从真题统计；没有真题时按教材估）\nweights: {{}}\ntypes: {{}}\n",
    "sources.md": "# 资料卡\n",
}


def cmd_init_data(a):
    root = Path(a.dir).expanduser().resolve()
    for rel, content in DATA_FILES.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        if not f.exists():
            f.write_text(content, encoding="utf-8")
    for d in ("packs", "bank"):
        (root / d).mkdir(exist_ok=True)
    installed = [] if a.no_packs else install_packs(root, a.packs.split(",") if a.packs else None)
    # v2.0：新仓库直接写入 schema 版本并初始化派生索引
    from . import migrate as migration
    from .index_store import IndexStore
    set_yaml_key(root / MARKER, "schema_version", migration.SCHEMA_VERSION)
    sp = migration.schema_path(root)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps({"schema_version": migration.SCHEMA_VERSION,
                              "migrated_at": stamp(), "migrated_by": "learnforge-init"},
                             ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    IndexStore(root).sync()
    if not getattr(a, "no_register", False):
        register(root)
    emit({"data": str(root), "registered": not getattr(a, "no_register", False), "packs_installed": installed},
         lambda o: print(f"数据仓库就绪：{o['data']}" + (f"；装入学科包 {', '.join(installed)}" if installed else "")))


def install_packs(root: Path, names: list | None = None) -> list:
    """把软件自带的学科包（能力地图、权重、资料卡、SQL 数据集、诊断卷）装进数据仓库。已存在的文件不覆盖。

    无参默认只装 db、os（保持 v0.2 行为）；cn 等新包用 --packs os,db,cn 显式安装。
    """
    import shutil
    from importlib import resources
    if names is None:
        names = ["db", "os"]
    src = resources.files("learnforge").joinpath("packs")
    done = []
    for pack in sorted(p.name for p in src.iterdir() if p.is_dir()):
        if pack not in names:
            continue
        dst = root / "packs" / pack
        for f in src.joinpath(pack).iterdir():
            if f.name == "seed.jsonl":
                target = root / "bank" / f"{pack}.seed.jsonl"
            elif f.is_dir():
                target = dst / f.name
                if not target.exists():
                    shutil.copytree(str(f), str(target))
                continue
            else:
                target = dst / f.name
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                target.write_bytes(f.read_bytes())
        done.append(pack)
    return done


def cmd_init(a):
    data = Data()
    d = data.p("packs", a.pack)
    d.mkdir(parents=True, exist_ok=True)
    for rel, content in PACK_FILES.items():
        if not (d / rel).exists():
            (d / rel).write_text(content.format(name=a.name or a.pack, mode=a.domain), encoding="utf-8")
    emit({"pack": a.pack, "path": str(d), "domain": a.domain},
         lambda o: print(f"学科包骨架：{o['path']}（{o['domain']} 模式）"))


def cmd_pack(a):
    data = Data()
    if a.action == "set":
        val = parse_given(a.value)
        set_yaml_key(data.p("packs", a.pack, "pack.yaml"), a.key, val)
    emit(data.pack(a.pack))


def cmd_map(a):
    data = Data()
    cmap = data.concept_map(a.pack)

    def human(cs):
        ch = None
        for c in cs:
            if c["chapter_name"] != ch:
                ch = c["chapter_name"]
                print(f"\n## {ch}")
            pre = f"  ← {', '.join(c['prereq'])}" if c["prereq"] else ""
            print(f"  {c['id']:<34} {c['name']}  [{c['weight']:.0%}]{pre}")
    emit(cmap, human)


# ---------------------------------------------------------------- 今日建议 / 统计

KIND = {"new": "新学", "review": "复习", "fix": "订正"}


def cmd_today(a):
    data = Data()
    r = model.today(data, a.minutes, a.pack)

    def human(r):
        for p, e in r["exams"].items():
            if e["days_left"] is None:
                print(f"[{p}] 还没设考试日期：lf pack {p} set exam_date 2027-01-10")
            else:
                print(f"[{p}] 距离考试 {e['days_left']} 天（{e['exam_date']}）")
        print(f"\n今天 {r['minutes']} 分钟，建议这样用（约 {r['planned_minutes']} 分钟）：")
        for i, it in enumerate(r["plan"], 1):
            print(f"\n{i}. [{KIND[it['kind']]}] {it['name']}  ({it['concept']}, 约 {it['minutes']} 分钟)")
            for why in it["reasons"]:
                print(f"   · {why}")
            if it["questions"]:
                print(f"   题目：{' '.join(it['questions'])}")
        if r["drills"]:
            print("\n专项练习：")
            for d in r["drills"]:
                print(f"   · {d['suggest']}")
        if r["coverage_gaps"]:
            print("\n覆盖缺口（考前两周）：")
            for g in r["coverage_gaps"]:
                print(f"   · {g['name']}（{model.STATUS_NAMES[g['status']]}，权重 {g['weight']:.0%}）")
    emit(r, human)


def cmd_stats(a):
    data = Data()
    r = model.stats(data, a.pack)

    def human(r):
        for p, s in r.items():
            sc = s["status_count"]
            print(f"=== {p}：{s['concepts']} 个知识点 · " +
                  " ".join(f"{model.STATUS_NAMES[k]} {sc.get(k, 0)}" for k in model.STATUS_NAMES) +
                  f" · 预测分（粗估）{s['predicted_score']}")
            for ch, cs in s["chapters"].items():
                print(f"\n  {ch}")
                for c in cs:
                    if c["status"] == "unseen":
                        print(f"    {'·':<2} {c['name']:<18} 未学")
                        continue
                    errs = " ".join(f"{model.CAUSE_NAMES.get(k, k)}×{n}" for k, n in c["open_errors"].items())
                    print(f"    {'●' if c['status'] == 'solid' else '○':<2} {c['name']:<18} "
                          f"{model.STATUS_NAMES[c['status']]}  对 {c['correct']}/{c['attempts']}  "
                          f"R={c['r_now']:.2f} S={c['stability_days']}d  {errs}")
            if s["error_causes"]:
                print("\n  错因分布：" + "  ".join(f"{model.CAUSE_NAMES.get(k, k)} {n}"
                                               for k, n in sorted(s["error_causes"].items(), key=lambda x: -x[1])))
            print()
    emit(r, human)


# ---------------------------------------------------------------- 题库

def _public(q: dict, with_answer: bool) -> dict:
    hidden = set() if with_answer else {"answer", "explain", "rubric", "verify", "check", "hints"}
    out = {k: v for k, v in q.items() if k not in hidden and not k.startswith("_")}
    if not with_answer and q["type"] == "calc" and isinstance(q.get("answer"), dict):
        out["answer_keys"] = list(q["answer"])
    if not with_answer and q.get("hints"):
        out["hint_levels"] = len(q["hints"])
    return out


def _render_q(q: dict, n: int | None = None, with_answer: bool = False):
    head = f"{n}. " if n else ""
    print(f"{head}[{q['id']} · {q['type']} · {q.get('score', '?')} 分] {q['stem']}")
    for k, v in (q.get("options") or {}).items():
        print(f"   {k}. {v}")
    if q["type"] == "calc" and isinstance(q.get("answer"), dict):
        print(f"   （作答时依次给出：{'、'.join(q['answer'])}）")
    elif q.get("answer_keys"):
        print(f"   （作答时依次给出：{'、'.join(q['answer_keys'])}）")
    if with_answer:
        print(f"   答案：{json.dumps(q.get('answer'), ensure_ascii=False)}")
        if q.get("explain"):
            print(f"   解析：{q['explain']}")
    print()


def cmd_q(a):
    data = Data()
    if a.action == "add":
        raw = Path(a.file).read_text(encoding="utf-8") if a.file else sys.stdin.read()
        recs = [json.loads(l) for l in raw.splitlines() if l.strip()] if a.jsonl else [json.loads(raw)]
        added = []
        for q in recs:
            q = data.add_question(q)
            v = grading.verify(data, q) if (q.get("verify") or q["type"] == "sql") else {"ok": None}
            added.append({"id": q["id"], "verify": v})
        emit(added)
        return
    bank = data.bank()
    if a.action == "show":
        q = bank.get(a.id) or data.question(a.id)
        emit(_public(q, a.answer), lambda q: _render_q(q, with_answer=a.answer))
        return
    if a.action == "hint":
        q = data.question(a.id)
        hints = q.get("hints") or []
        lvl = max(1, min(a.level, len(hints))) if hints else 0
        emit({"id": a.id, "level": lvl, "of": len(hints), "hint": hints[lvl - 1] if hints else None})
        return
    qs = list(bank.values())
    if a.pack:
        qs = [q for q in qs if data.pack_of(q) == a.pack]
    if a.concept:
        qs = [q for q in qs if any(c.startswith(a.concept) for c in q.get("concept", []))]
    if a.type:
        qs = [q for q in qs if q["type"] == a.type]
    if a.paper:
        qs = [q for q in qs if a.paper in q.get("papers", [])]
    if a.unseen:
        done = {x["q"] for x in data.attempts()}
        qs = [q for q in qs if q["id"] not in done]
    rows = [{"id": q["id"], "type": q["type"], "concept": q.get("concept"), "stem": q["stem"][:60]} for q in qs]
    emit(rows, lambda rs: [print(f"{r['id']:<16} {r['type']:<7} {','.join(r['concept'])}  {r['stem']}") for r in rs])


def cmd_paper(a):
    data = Data()
    qs = [q for q in data.bank().values() if data.pack_of(q) == a.pack and a.name in q.get("papers", [])]
    qs.sort(key=lambda q: q["id"])
    if not qs:
        raise LFError(f"{a.pack} 没有名为 {a.name} 的试卷")
    if JSON:
        emit([_public(q, a.answers) for q in qs])
        return
    total = sum(q.get("score", 0) for q in qs)
    print(f"# {data.pack(a.pack).get('name', a.pack)} · {a.name}（共 {len(qs)} 题，{total} 分）\n")
    for i, q in enumerate(qs, 1):
        _render_q(q, i, a.answers)


# ---------------------------------------------------------------- 判分与记录

def cmd_grade(a):
    data = Data()
    q = data.question(a.id)
    emit(grading.grade(data, q, parse_given(a.given)))


def cmd_record(a):
    data = Data()
    q = data.question(a.id)
    given = parse_given(a.given) if a.given is not None else None
    if a.score is not None:
        res = {"auto": False, "correct": a.score >= 0.999 and not a.wrong, "score": a.score, "feedback": ""}
    elif a.correct or a.wrong:
        res = {"auto": False, "correct": a.correct, "score": 1.0 if a.correct else 0.0, "feedback": ""}
    else:
        if given is None:
            raise LFError("需要 --given 作答内容，或者用 --correct/--wrong/--score 直接给判定")
        res = grading.grade(data, q, given)
        if not res["auto"]:
            raise LFError("这道题不能自动判分：请按 rubric 判断后加 --score 0~1 记录")
    if a.cause and a.cause not in model.CAUSES:
        raise LFError(f"错因只能用固定词表：{', '.join(model.CAUSES)}")
    rec = {"t": stamp(), "q": q["id"], "mode": a.mode, "correct": bool(res["correct"]),
           "score": res["score"], "given": given, "hints_used": a.hints, "seconds": a.seconds,
           "confidence": a.confidence}
    append_jsonl(data.attempts_path, rec)
    out = {"recorded": rec, "grade": res}
    open_err = data.open_errors()
    if not res["correct"]:
        if a.cause:
            err = {"t": rec["t"], "q": q["id"], "concept": q["concept"], "cause": a.cause,
                   "detail": a.detail or "", "event": "open"}
            append_jsonl(data.errors_path, err)
            out["error"] = err
        else:
            out["warning"] = f"答错了但没标错因：lf err add {q['id']} --cause <{'|'.join(model.CAUSES)}> --detail ..."
        out["explain"] = q.get("explain")
        out["answer"] = q.get("answer")
    elif q["id"] in open_err:
        append_jsonl(data.errors_path, {"t": rec["t"], "q": q["id"], "event": "fix"})
        out["fixed"] = True

    def human(o):
        g = o["grade"]
        mark = "✓ 正确" if o["recorded"]["correct"] else f"✗ 错误（得分 {g['score']}）"
        print(f"{q['id']}：{mark}  {g.get('feedback', '')}")
        if o.get("fixed"):
            print("  这道错题已订正。")
        if o.get("error"):
            print(f"  已记错因：{model.CAUSE_NAMES[o['error']['cause']]}  {o['error']['detail']}")
        if o.get("warning"):
            print(f"  {o['warning']}")
    emit(out, human)


def cmd_err(a):
    data = Data()
    if a.action == "add":
        q = data.question(a.id)
        if a.cause not in model.CAUSES:
            raise LFError(f"错因只能用固定词表：{', '.join(model.CAUSES)}")
        e = {"t": stamp(), "q": q["id"], "concept": q["concept"], "cause": a.cause,
             "detail": a.detail or "", "event": "open"}
        append_jsonl(data.errors_path, e)
        emit(e)
    elif a.action == "fix":
        append_jsonl(data.errors_path, {"t": stamp(), "q": a.id, "event": "fix"})
        emit({"fixed": a.id})
    else:
        emit(list(data.open_errors().values()),
             lambda es: [print(f"{e['q']:<16} {model.CAUSE_NAMES.get(e['cause'], e['cause']):<10} {e['detail']}")
                         for e in es] or print("没有未订正的错题"))


def cmd_verify(a):
    data = Data()
    bank = data.bank()
    ids = a.ids or [i for i, q in bank.items() if q.get("verify") or q["type"] == "sql"]
    res = []
    for i in ids:
        r = grading.verify(data, bank[i] if i in bank else data.question(i))
        res.append({"id": i, **r})
    bad = [r for r in res if r["ok"] is False]

    def human(rs):
        for r in rs:
            print(f"{'✓' if r['ok'] else '✗' if r['ok'] is False else '-'} {r['id']:<16} {r['reason']}")
        print(f"\n{len(rs)} 题，未通过 {len(bad)} 题")
    emit(res, human)
    if bad:
        sys.exit(1)


def cmd_calc(a):
    if a.list or not a.name:
        emit(verifiers.describe(), lambda ds: [print(f"{d['name']:<26} {d['doc']}\n{'':<26} {d['signature']}")
                                               for d in ds])
        return
    args = parse_given(a.args) if a.args else {}
    res = verifiers.get(a.name)(**args)

    def human(r):
        trace = r.get("trace")
        for k, v in r.items():
            if k != "trace":
                print(f"{k}: {json.dumps(v, ensure_ascii=False)}")
        if isinstance(trace, list) and trace and isinstance(trace[0], dict):
            keys = list(trace[0])
            print("\n" + " | ".join(keys))
            for row in trace:
                print(" | ".join(json.dumps(row.get(k), ensure_ascii=False) for k in keys))
    emit(res, human)


def cmd_sql(a):
    data = Data()
    d = data.p("packs", a.pack, "datasets")
    ds = d / f"{a.dataset}.sql"
    res = verifiers.get("db.run_sql")(a.query, str(ds))
    emit(res, lambda r: print(r.get("error") or "\n".join(" | ".join(map(str, row)) for row in r["rows"])))


def cmd_book(a):
    data = Data()
    if a.action == "add":
        emit(book.add(data, a.pack, a.arg, a.name, a.offset))
    elif a.action == "find":
        emit(book.find(data, a.pack, a.arg, a.k),
             lambda hs: [print(f"[{h['book']} p.{h['page']}] {h['snippet']}\n") for h in hs])
    else:
        emit(book.toc(data, a.pack),
             lambda es: [print(f"{'  ' * e['level']}{e['title']}  p.{e.get('page')}") for e in es])


def cmd_holdout(a):
    data = Data()
    hd = data.root / "holdout"
    if a.action == "reindex":
        emit(pipeline.reindex_holdout(data, a.pack),
             lambda o: [print(f"{p}: 索引已重建（{v['files']} 个文件，{v['hashes']} 条摘要）")
                        for p, v in o.items()] or print("holdout/ 下没有盲测卷文件"))
        return
    if not a.pack:
        raise LFError("holdout add/count/run 需要指定学科包")
    files = sorted(hd.glob(f"{a.pack}*.jsonl"))
    if a.action == "add":
        src = Path(a.file)
        hd.mkdir(parents=True, exist_ok=True)
        dst = hd / f"{a.pack}-{src.stem}.jsonl"
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        idx = pipeline.reindex_holdout(data, a.pack)
        emit({"locked": str(dst), "questions": len(read_jsonl(dst, allow_holdout=True)),
              "index": idx.get(a.pack, {})})
        return
    qs = [q for f in files for q in read_jsonl(f, allow_holdout=True)]
    if a.action == "count":
        emit({"pack": a.pack, "questions": len(qs), "score": sum(q.get("score", 0) for q in qs)})
        return
    # run：交互式盲测，只在终端里由你本人作答；交卷前不显示答案/解析/提示/验算配置
    print(f"盲测：{len(qs)} 题。只显示题目，作答后不显示答案；主观题记为待人工评分。\n")
    total = got = 0
    run = stamp()
    for i, q in enumerate(qs, 1):
        _render_q(_public(q, False), i)
        ans = input("你的答案> ")
        total += q.get("score", 0)
        if q["type"] in grading.OBJECTIVE:
            r = grading.grade(data, q, parse_given(ans))
            got += (r["score"] or 0) * q.get("score", 0)
            status = r["score"]
        else:
            status = "pending"
        append_jsonl(data.root / "ledger" / "holdout.jsonl",
                     {"run": run, "t": stamp(), "q": q["id"], "given": ans, "score": status})
    print(f"\n客观题得分 {got:.1f}/{total}（主观题待评）。结果在 ledger/holdout.jsonl")


def cmd_mcp(a):
    from . import mcp_server
    mcp_server.main()


def cmd_acp(a):
    from . import acp_bridge
    if getattr(a, "http", False):
        acp_bridge.serve_http(a.port)
    else:
        acp_bridge.main()


def cmd_serve(a):
    from . import web
    web.serve(a.port, a.open)


def cmd_where(a):
    data = Data()
    emit({"data": str(data.root), "packs": data.packs()}, lambda o: print(o["data"]))


def cmd_beta(a):
    """Beta maintenance commands; all repository paths are explicit."""
    from . import migrate31
    paths = [Path(p) for p in a.paths]
    if a.beta_action == "inspect" and len(paths) == 1:
        emit(migrate31.inspect(paths[0]))
    elif a.beta_action == "migrate" and len(paths) == 2:
        emit(migrate31.migrate(paths[0], paths[1]))
    elif a.beta_action == "quarantine" and len(paths) == 1:
        emit(migrate31.open_quarantine(paths[0]))
    elif a.beta_action == "reprocess" and len(paths) == 2:
        emit(migrate31.reprocess(paths[0], a.paths[1], _json_payload(a.file)))
    elif a.beta_action == "rollback" and len(paths) == 2:
        emit(migrate31.rollback(paths[0], paths[1]))
    elif a.beta_action in ("recover", "rebuild", "snapshot") and 1 <= len(paths) <= 2:
        from . import service
        data = Data(paths[0])
        if a.beta_action == "recover":
            emit(service.recover_submissions_tool(data)["data"])
        elif a.beta_action == "rebuild":
            emit(service.rebuild_derived_tool(data)["data"])
        else:
            emit(service.submission_snapshot_tool(data, session_id=a.paths[1] if len(paths) == 2 else "")["data"])
    else:
        raise LFError("参数形式：inspect 源库 | migrate 源库 新库 | quarantine 新库 | "
                      "reprocess 新库 隔离编号 --file 修复.json | rollback 源库 新库")


def cmd_note(a):
    data = Data()
    f = data.p("sessions", f"{stamp()[:10]}.md")
    f.parent.mkdir(exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(f"\n## {stamp()[11:]}\n{a.text}\n")
    emit({"saved": str(f)})


# ---------------------------------------------------------------- v0.3 管道命令

def _read_records(file: str | None) -> list:
    raw = Path(file).read_text(encoding="utf-8") if file and file != "-" else sys.stdin.read()
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, list) else [obj]
    except json.JSONDecodeError:
        return [json.loads(l) for l in raw.splitlines() if l.strip()]


def cmd_ingest(a):
    data = Data()
    recs = _read_records(a.file)
    r = pipeline.ingest_questions(data, recs, pack=a.pack, source=a.source, paper=a.paper,
                                  dry_run=not a.save, allow_near_dup=a.allow_near_dup,
                                  atomic=not a.no_atomic)

    def human(o):
        mode = "预检（未写盘）" if o["dry_run"] else "入库"
        print(f"{mode}：接收 {len(o['accepted'])}，拒绝 {len(o['rejected'])}，"
              f"落盘 {len(o['saved_ids'])}；盲测索引 {o['holdout_index_status']}")
        for rej in o["rejected"]:
            print(f"  ✗ #{rej['index']} {rej.get('id') or ''}: {rej['reason']}")
        for qid in o["saved_ids"]:
            print(f"  ✓ {qid}")
    emit(r, human)
    if not r["ok"]:
        sys.exit(1)


def cmd_dedup(a):
    data = Data()
    if a.id:
        q = data.question(a.id)
    else:
        recs = _read_records(a.file)
        if len(recs) != 1:
            raise LFError("dedup 一次只查一道题")
        q = recs[0]
    emit(pipeline.check_duplicate(data, q, threshold=a.threshold))


def cmd_blueprint(a):
    data = Data()
    r = pipeline.build_blueprint(data, a.pack, include_seed=a.include_seed, write=a.write)

    def human(o):
        print(f"{o['pack']}：样本 {o['sample_size']}（{o['source']}）"
              + ("，已写入 blueprint.yaml" if o["written"] else ""))
        for c, w in sorted(o["weights"].items(), key=lambda x: -x[1]):
            if w:
                print(f"  {c:<30} 分值 {w:.1%}  题量 {o['count_weights'].get(c, 0):.1%}")
        if o["coverage_gaps"]:
            print("覆盖缺口：" + ", ".join(o["coverage_gaps"]))
    emit(r, human)


def cmd_gen(a):
    data = Data()
    r = pipeline.generate_questions(
        data, a.pack, count=a.count,
        concepts=a.concepts.split(",") if a.concepts else None,
        types=a.types.split(",") if a.types else None,
        seed=a.seed, save=a.save, paper=a.paper)
    if JSON:
        out = dict(r)
        out["generated"] = [_public(q, a.with_answers) for q in r["generated"]]
        emit(out)
        return
    st = r["stats"]
    print(f"# {a.pack} 参数化出题（seed={r['seed']}）：生成 {len(r['generated'])} 题，"
          f"少出 {r['skipped']}；盲测索引 {r['holdout_index_status']}\n")
    for i, q in enumerate(r["generated"], 1):
        _render_q(q, i, a.with_answers)
    print(f"槽位偏差 L1={st['allocation_deviation']['l1_distance']}，"
          f"最大偏差={st['allocation_deviation']['max_abs_deviation']}")
    for c, info in st["shortfall_reasons"].items():
        print(f"  少出 {c}: {info['reason']}（要 {info['requested']}，出 {info['filled']}）")
    if r.get("warning"):
        print(r["warning"])
    if r["saved_ids"]:
        print("已入库：" + " ".join(r["saved_ids"]))


def cmd_skill(a):
    data = Data()
    if a.action == "plan":
        r = human_skill.build_study_plan(data, a.pack, minutes=a.minutes)

        def human(o):
            print(f"{o['pack']} · {o['minutes']} 分钟规划（约 {o['planned_minutes']} 分钟）")
            for it in o["review_tasks"]:
                print(f"  [{it['kind']}] {it['name']}（{it['minutes']} 分钟）：{it['reason']}")
            for it in o["next_actions"]:
                print(f"  [新学] {it['name']}（{it['minutes']} 分钟）：{it['reason']}")
            for e in o["prior_experiences"]:
                print(f"  经验[{e['evidence_level']}] {e['title']}：{e['summary']}")
            for s in o["recommended_skills"]:
                print(f"  技能 {s['skill_id']} v{s['version']}（效用 {s['utility_score']}）")
            for b in o["bottlenecks"]:
                print(f"  瓶颈 {b['name']}：{b['status']}，严重度 {b['severity']}")
        emit(r, human)
        return
    if a.action == "rollback":
        if not a.skill_id or a.version is None:
            raise LFError("rollback 需要技能 ID 与 --version")
        emit(human_skill.rollback_skill(data, a.pack, a.skill_id, a.version))
        return
    if a.action == "ab":
        from . import service
        r = service.skill_ab_tool(data, a.pack, seed=a.seed)
        emit(r, lambda o: print(r["text"]))
        return
    recs = _read_records(a.file)
    if len(recs) != 1:
        raise LFError("该操作一次只接收一条 JSON 记录")
    if a.action == "add-exp":
        emit(human_skill.add_experience(data, a.pack, recs[0]))
    elif a.action == "compile":
        emit(human_skill.compile_skill(data, a.pack, recs[0]))
    elif a.action == "feedback":
        if not a.skill_id:
            raise LFError("feedback 需要技能 ID")
        emit(human_skill.record_skill_outcome(data, a.pack, a.skill_id, recs[0]))



def cmd_notebooklm(a):
    from . import notebooklm
    data = Data()
    if a.action == "status":
        r = notebooklm.notebooklm_status(data, mode=a.mode)
        emit(r, lambda o: print(f"NotebookLM [{o['mode']}] 可用={o['available']}：{o['reason']}\n{o['guidance']}"))
        return
    if not a.pack:
        raise LFError("notebooklm export/import 需要指定学科包")
    if a.action == "export":
        out_dir = a.out or str(data.p("exports", "notebooklm", a.pack))
        r = notebooklm.export_notebook_bundle(
            data, a.pack, out_dir,
            include_experiences=not a.no_experiences,
            include_book_toc=not a.no_book_toc,
            include_error_summary=not a.no_error_summary,
        )
        emit(r, lambda o: print(f"已导出 {o['pack']} NotebookLM 离线知识包至 {o['out_dir']}（{len(o['files'])} 份文档 + manifest.json）"))
        return
    if a.action == "import":
        if not a.path:
            raise LFError("notebooklm import 需要指定导入文件或目录路径")
        r = notebooklm.import_notebook_insights(data, a.pack, a.path, dry_run=not a.save)
        def human(o):
            mode = "预检（未写盘）" if o["dry_run"] else "已导入"
            print(f"NotebookLM {mode}：接收 {len(o['accepted'])}，重复 {len(o['duplicates'])}，"
                  f"拒绝 {len(o['rejected'])}，落盘 {len(o['saved_ids'])}")
        emit(r, human)
        if not r["ok"]:
            sys.exit(1)


def cmd_gather(a):
    from . import funnel
    data = Data()
    recs = _read_records(a.file)
    if len(recs) == 1:
        r = funnel.gather_resource(data, a.pack, recs[0])
        emit(r, lambda o: print(("已存在重复条目：" + o["existing_id"]) if o["duplicate"]
                                else f"已宽收集 {o['entry']['id']} [{o['entry']['media_type']}] {o['entry']['title']}"))
    else:
        res = [funnel.gather_resource(data, a.pack, rec) for rec in recs]
        added = sum(1 for x in res if not x["duplicate"])
        emit({"pack": a.pack, "total": len(res), "added": added, "duplicates": len(res) - added, "items": res},
             lambda o: print(f"批量宽收集完成：新增 {o['added']} 条，去重跳过 {o['duplicates']} 条"))


def cmd_distill(a):
    from . import funnel
    data = Data()
    r = funnel.distill_funnel(data, a.pack, min_evidence=a.min_evidence, promote=a.promote)
    def human(o):
        print(f"{o['pack']} 漏斗压缩：收集 {o['total_collected']} → 保留 {o['kept_count']}（核心 {len(o['keep_core'])} + 避坑 {len(o['pitfalls'])}），"
              f"淘汰噪音 {o['dropped_count']}，降噪率 {o['compression_ratio']:.0%}")
        if o["multimodal_playlist"]:
            print("精选多模态资源：")
            for m in o["multimodal_playlist"]:
                print(f"  [{m['media_type']}/{m['evidence_level']}] {m['title']} {m['uri']}")
        if o["pitfalls"]:
            print("必看避坑教训：")
            for p in o["pitfalls"]:
                print(f"  ! {p['title']}：{p['summary']}")
    emit(r, human)


def cmd_import_syllabus(a):
    from . import funnel
    data = Data()
    raw = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
    r = funnel.import_syllabus(data, a.pack, raw, name=a.name, domain=a.domain, dry_run=a.dry_run)
    emit(r, lambda o: print(f"{'预检' if o['dry_run'] else '已建包'} {o['pack']}（{o['name']}）："
                            f"{o['chapters']} 章，{o['concepts']} 知识点"
                            f"（核心 {o['tier_counts']['core']} / 应试 {o['tier_counts']['exam_only']} / 现查 {o['tier_counts']['lookup']}）"))


def cmd_tier(a):
    data = Data()
    r = human_skill.set_concept_tier(data, a.pack, a.concept, a.tier, lookup_note=a.note)
    emit(r, lambda o: print(f"{o['pack']}/{o['concept']} 分层已更新为 {o['tier_name']}（{o['tier']}）"))


# ---------------------------------------------------------------- 入口

def cmd_selftest(a):
    from . import selftest
    try:
        data = Data()
    except LFError:
        data = None
    r = selftest.run_selftest(data, a.pack, a.seed)

    def human(o):
        print("算子不变量：" + ("全部通过" if all(o["operators"].values()) else "存在失败"))
        for k, v in o["operators"].items():
            if not v:
                print(f"  ✗ {k}")
        print(f"盲测防绕过：{'通过' if o['holdout_guard'] else '失败'}")
        v2 = o.get("v2") or {}
        print("v2 不变量：" + ("全部通过" if all(v2.values()) else "存在失败：" + "、".join(k for k, v in v2.items() if not v)))
        for p, pr in o["packs"].items():
            print(f"  [{p}] 结构{'✓' if pr['structure'] else '✗'} 种子{pr['n_seed']}题 验算{'✓' if pr['seed_verify'] else '✗'} DAG{'✓' if pr['dag_acyclic'] else '✗'}")
        print("总体：" + ("通过" if o["all_passed"] else "失败"))
    emit(r, human)
    if not r["all_passed"]:
        sys.exit(1)


def cmd_migrate(a):
    from . import migrate as migration
    r = migration.migrate(Path(a.dir).expanduser() if a.dir else Data().root,
                          dry_run=a.dry_run, backup=a.backup)
    def human(o):
        print(("迁移预检" if o["dry_run"] else "迁移完成") +
              f"：v{o['from_version']} → v{o['to_version']}；经验 {o['experiences_updated']}/{o['experiences_scanned']} 条补齐审计字段")
        if o.get("backup_dir"):
            print(f"备份：{o['backup_dir']}")
        if o.get("index"):
            print(f"索引：{o['index']['files']} 个文件，追加 {o['index']['appended_lines']} 行，重建 {o['index']['rebuilt_files']} 个")
    emit(r, human)


def cmd_repair_jsonl(a):
    from .store import repair_jsonl
    target = Path(a.path).expanduser()
    if not target.is_absolute():
        target = Data().root / target
    r = repair_jsonl(target, dry_run=not a.write)
    def human(o):
        print(("只读预检" if o["dry_run"] else "修复完成") + f"：{o['path']}")
        print(f"总行 {o['total_lines']}，合法 {o['valid_lines']}，隔离 {o['invalid_lines']}")
        for k, v in o["issues"].items():
            if v:
                print(f"  {k}: {v}")
        if o.get("quarantine_path"):
            print(f"隔离文件：{o['quarantine_path']}")
    emit(r, human)


def _json_payload(path: str | None) -> object:
    if path and path != "-":
        raw = Path(path).read_text(encoding="utf-8")
    else:
        raw = sys.stdin.read()
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise LFError(f"输入不是合法 JSON：{e}") from e


def cmd_briefing(a):
    from . import service
    data = Data()
    r = service.briefing(data, a.pack, max_chars=a.max_chars)
    emit(r, lambda o: print(r["text"]))


def cmd_log_session(a):
    from . import service
    data = Data()
    payload = _json_payload(a.file)
    if isinstance(payload, list):
        payload = {"answers": payload}
    if not isinstance(payload, dict):
        raise LFError("log-session 输入必须是会话对象或作答列表")
    if a.pack:
        payload["pack"] = a.pack
    if a.skill_id:
        payload["skill_id"] = a.skill_id
    if a.idempotency_key:
        payload["idempotency_key"] = a.idempotency_key
    if a.rubric:
        try:
            payload["rubric_scores"] = json.loads(a.rubric)
        except json.JSONDecodeError as e:
            raise LFError(f"--rubric 不是合法 JSON：{e}") from e
    r = service.log_session(data, payload.pop("answers", None), **payload)
    emit(r, lambda o: print(r["text"]))


def cmd_chunk(a):
    from . import chunks, service
    data = Data()
    if a.action == "add":
        if a.card:
            try:
                card = json.loads(a.card)
            except json.JSONDecodeError as e:
                raise LFError(f"--card 不是合法 JSON：{e}") from e
        else:
            card = _json_payload(a.file)
            if isinstance(card, list) and len(card) == 1:
                card = card[0]
        if not isinstance(card, dict):
            raise LFError("chunk add 需要一张 JSON 语块卡对象")
        r = service.chunk_add(data, a.pack, card)
    elif a.action == "list":
        cards = chunks.list_chunks(data, a.pack)
        text = f"{a.pack} 共 {len(cards)} 张语块卡：" + "、".join(c["id"] for c in cards)
        r = {"text": text, "data": {"pack": a.pack, "chunks": cards}}
    elif a.action == "review":
        r = service.chunk_review(data, a.pack, count=a.count)
    else:
        if not a.chunk_id:
            raise LFError("chunk grade 需要 chunk_id")
        if a.rating is None:
            raise LFError("chunk grade 需要 --rating 1..4")
        r = service.chunk_grade(data, a.pack, a.chunk_id, a.rating,
                                idempotency_key=a.idempotency_key)
    emit(r, lambda o: print(r["text"]))


def cmd_doctor(a):
    from . import doctor
    data = Data()
    r = doctor.doctor_tool(data, a.pack)
    emit(r, lambda o: print(r["text"]))


def cmd_diag(a):
    from . import service
    r = service.diagnostics_tool(Data(), a.pack, window=a.window)
    emit(r, lambda o: print(r["text"]))


def cmd_audit_sources(a):
    from . import service
    r = service.provenance_audit_tool(Data(), a.pack)
    emit(r, lambda o: print(r["text"]))


def cmd_sandbox(a):
    from . import service
    data = Data()
    payload = {}
    if a.file or (not a.code and not a.command):
        raw = _json_payload(a.file)
        if isinstance(raw, dict):
            payload = raw
        else:
            raise LFError("sandbox 输入必须是 JSON 对象")
    if a.code:
        payload["code"] = a.code
    if a.command:
        payload["command"] = a.command
    if a.cases:
        try:
            payload["test_cases"] = json.loads(a.cases)
        except json.JSONDecodeError as e:
            raise LFError(f"--cases 不是合法 JSON：{e}") from e
    if a.fixtures:
        try:
            payload["fixture_files"] = json.loads(a.fixtures)
        except json.JSONDecodeError as e:
            raise LFError(f"--fixtures 不是合法 JSON：{e}") from e
    if a.expected is not None:
        payload["expected_stdout"] = a.expected
    if a.timeout is not None:
        payload["timeout_s"] = a.timeout
    if a.max_output is not None:
        payload["max_output_bytes"] = a.max_output
    if a.max_mem is not None:
        payload["max_mem_mb"] = a.max_mem
    r = service.sandbox_verify_tool(data, a.kind, **payload)
    emit(r, lambda o: print(r["text"]))


def build() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="lf", description="LearnForge 学习引擎")
    ap.add_argument("--json", action="store_true", help="输出 JSON（放在命令任意位置都行）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init-data", help="新建并登记数据仓库（默认装入自带的 os、db 学科包和诊断卷）")
    s.add_argument("dir")
    s.add_argument("--packs", help="只装这些学科包，逗号分隔，例如 os,db")
    s.add_argument("--no-packs", action="store_true", help="只建空仓库")
    s.add_argument("--no-register", action="store_true", help="仅初始化，不更改全局数据路径")
    s.set_defaults(fn=cmd_init_data)

    s = sub.add_parser("init", help="新建学科包骨架（任意知识领域）")
    s.add_argument("pack")
    s.add_argument("--name")
    s.add_argument("--domain", choices=["general", "exam", "growth"], default="exam",
                   help="学习领域：general 通用 / exam 备考 / growth 成长")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("pack", help="查看或修改学科包设置")
    s.add_argument("pack")
    s.add_argument("action", nargs="?", default="show", choices=["show", "set"])
    s.add_argument("key", nargs="?")
    s.add_argument("value", nargs="?")
    s.set_defaults(fn=cmd_pack)

    s = sub.add_parser("map", help="查看能力地图")
    s.add_argument("pack")
    s.set_defaults(fn=cmd_map)

    s = sub.add_parser("today", help="现在最值得复习什么（不推送，只在你打开时给）")
    s.add_argument("--minutes", type=int)
    s.add_argument("--pack")
    s.set_defaults(fn=cmd_today)

    s = sub.add_parser("stats", help="掌握度、错因分布、预测分")
    s.add_argument("--pack")
    s.set_defaults(fn=cmd_stats)

    s = sub.add_parser("q", help="题库：list / show / hint / add")
    s.add_argument("action", choices=["list", "show", "hint", "add"])
    s.add_argument("id", nargs="?")
    s.add_argument("--answer", action="store_true", help="show 时显示答案和解析")
    s.add_argument("--level", type=int, default=1, help="hint 的级别 1~3")
    s.add_argument("--pack")
    s.add_argument("--concept")
    s.add_argument("--type")
    s.add_argument("--paper")
    s.add_argument("--unseen", action="store_true")
    s.add_argument("--file", help="add：从文件读题（默认读 stdin）")
    s.add_argument("--jsonl", action="store_true", help="add：每行一道题")
    s.set_defaults(fn=cmd_q)

    s = sub.add_parser("paper", help="打印一套试卷")
    s.add_argument("pack")
    s.add_argument("--name", default="diag")
    s.add_argument("--answers", action="store_true")
    s.set_defaults(fn=cmd_paper)

    s = sub.add_parser("grade", help="只判分，不记录")
    s.add_argument("id")
    s.add_argument("given")
    s.set_defaults(fn=cmd_grade)

    s = sub.add_parser("record", help="判分并记一次作答（答错可同时记错因）")
    s.add_argument("id")
    s.add_argument("--given")
    s.add_argument("--correct", action="store_true")
    s.add_argument("--wrong", action="store_true")
    s.add_argument("--score", type=float)
    s.add_argument("--hints", type=int, default=0)
    s.add_argument("--seconds", type=int)
    s.add_argument("--confidence", type=float)
    s.add_argument("--cause", help="|".join(model.CAUSES))
    s.add_argument("--detail")
    s.add_argument("--mode", default="quiz")
    s.set_defaults(fn=cmd_record)

    s = sub.add_parser("err", help="错因账本：list / add / fix")
    s.add_argument("action", choices=["list", "add", "fix"])
    s.add_argument("id", nargs="?")
    s.add_argument("--cause")
    s.add_argument("--detail")
    s.set_defaults(fn=cmd_err)

    s = sub.add_parser("verify", help="用验算脚本核对题目答案")
    s.add_argument("ids", nargs="*")
    s.set_defaults(fn=cmd_verify)

    s = sub.add_parser("calc", help="直接调用验算器：lf calc os.page_replace '{\"frames\":3,...}'")
    s.add_argument("name", nargs="?")
    s.add_argument("args", nargs="?")
    s.add_argument("--list", action="store_true")
    s.set_defaults(fn=cmd_calc)

    s = sub.add_parser("sql", help="在学科包的数据集上跑一条 SQL")
    s.add_argument("pack")
    s.add_argument("query")
    s.add_argument("--dataset", default="school_textbook")
    s.set_defaults(fn=cmd_sql)

    s = sub.add_parser("book", help="教材：add <文件> / find <关键词> / toc")
    s.add_argument("action", choices=["add", "find", "toc"])
    s.add_argument("pack")
    s.add_argument("arg", nargs="?")
    s.add_argument("--name")
    s.add_argument("--offset", type=int, default=0)
    s.add_argument("-k", type=int, default=5)
    s.set_defaults(fn=cmd_book)

    s = sub.add_parser("holdout", help="盲测卷：add / count / run / reindex（锁定，只有这里能碰）")
    s.add_argument("action", choices=["add", "count", "run", "reindex"])
    s.add_argument("pack", nargs="?")
    s.add_argument("file", nargs="?")
    s.set_defaults(fn=cmd_holdout)

    s = sub.add_parser("ingest", help="批量入库：默认只预检（dry-run），--save 才写盘")
    s.add_argument("file", nargs="?", help="JSON / JSONL 文件（默认读 stdin）")
    s.add_argument("--pack")
    s.add_argument("--source", default="real", choices=["real", "gen", "seed"])
    s.add_argument("--paper")
    s.add_argument("--save", action="store_true", help="真正写盘（盲测索引未就绪时 fail-closed 拒绝）")
    s.add_argument("--allow-near-dup", action="store_true", help="放行词元近似重复（精确/同构/盲碰撞仍拒绝）")
    s.add_argument("--no-atomic", action="store_true", help="只落盘合法题（默认任一拒绝则整批不写）")
    s.set_defaults(fn=cmd_ingest)

    s = sub.add_parser("dedup", help="查重：同构指纹 + 词元相似度 + 盲测摘要索引")
    s.add_argument("file", nargs="?", help="单题 JSON 文件（默认读 stdin）")
    s.add_argument("--id", help="查库内已有题目")
    s.add_argument("--threshold", type=float, default=0.82)
    s.set_defaults(fn=cmd_dedup)

    s = sub.add_parser("blueprint", help="从题库统计考点蓝图（分值权重与题量权重）")
    s.add_argument("pack")
    s.add_argument("--include-seed", action="store_true", help="把诊断种子题计入样本")
    s.add_argument("--write", action="store_true", help="覆盖 packs/<pack>/blueprint.yaml")
    s.set_defaults(fn=cmd_blueprint)

    s = sub.add_parser("gen", help="按蓝图槽位参数化出题（默认不输出答案）")
    s.add_argument("pack")
    s.add_argument("--count", type=int, default=10)
    s.add_argument("--concepts", help="知识点 ID，逗号分隔")
    s.add_argument("--types", help="题型，逗号分隔")
    s.add_argument("--seed", type=int, help="随机种子（同 seed 严格可复现）")
    s.add_argument("--save", action="store_true", help="生成并入库（source=gen）")
    s.add_argument("--paper", help="入库时归入的试卷名")
    s.add_argument("--with-answers", action="store_true", help="输出答案与解析（仅备课用）")
    s.set_defaults(fn=cmd_gen)

    s = sub.add_parser("skill", help="Human Skill：add-exp / compile / feedback / rollback / plan / ab")
    s.add_argument("action", choices=["add-exp", "compile", "feedback", "rollback", "plan", "ab"])
    s.add_argument("pack")
    s.add_argument("skill_id", nargs="?")
    s.add_argument("--file", help="JSON 记录文件（默认读 stdin）")
    s.add_argument("--version", type=int, help="rollback 的目标历史版本")
    s.add_argument("--minutes", type=int, default=60, help="plan 的时间预算")
    s.add_argument("--seed", type=int, default=42, help="ab：确定性 Bootstrap 种子")
    s.set_defaults(fn=cmd_skill)

    s = sub.add_parser("notebooklm", help="Google NotebookLM 可插拔离线适配：export / import / status")
    s.add_argument("action", choices=["export", "import", "status"])
    s.add_argument("pack", nargs="?")
    s.add_argument("path", nargs="?", help="import 的研读摘要文件或目录（.json/.jsonl/.md）")
    s.add_argument("--out", help="export 的输出目录（默认 <LF_DATA>/exports/notebooklm/<pack>）")
    s.add_argument("--mode", default="offline", choices=["offline", "cli"], help="status 检测模式")
    s.add_argument("--save", action="store_true", help="import 时真正写入 experiences.jsonl（默认 dry-run）")
    s.add_argument("--no-experiences", action="store_true", help="export 不包含前人经验")
    s.add_argument("--no-book-toc", action="store_true", help="export 不包含教材目录")
    s.add_argument("--no-error-summary", action="store_true", help="export 不包含脱敏错因摘要")
    s.set_defaults(fn=cmd_notebooklm)

    s = sub.add_parser("gather", help="Human Skill 宽收集：录入多模态资料与前人经验（默认 stage=raw）")
    s.add_argument("pack")
    s.add_argument("--file", help="JSON / JSONL 文件（默认读 stdin）")
    s.set_defaults(fn=cmd_gather)

    s = sub.add_parser("distill", help="Human Skill 漏斗压缩：去重聚类、过滤低证据噪音并提取多模态播放列表")
    s.add_argument("pack")
    s.add_argument("--min-evidence", default="medium", choices=["high", "medium", "low", "anecdotal"])
    s.add_argument("--promote", action="store_true", help="把保留的 raw 条目升级标记为 distilled")
    s.set_defaults(fn=cmd_distill)

    s = sub.add_parser("import-syllabus", help="从 Markdown 大纲一键建任意新学科包（支持 [core|exam_only|lookup] 分层）")
    s.add_argument("pack")
    s.add_argument("file", help="Markdown 大纲路径（传 - 从 stdin 读取）")
    s.add_argument("--name", help="学科显示名称")
    s.add_argument("--domain", default="general", choices=["general", "exam", "growth"])
    s.add_argument("--dry-run", action="store_true", help="只预览解析结果不写盘")
    s.set_defaults(fn=cmd_import_syllabus)

    s = sub.add_parser("tier", help="设置知识点长期价值分层：core / exam_only / lookup")
    s.add_argument("pack")
    s.add_argument("concept")
    s.add_argument("tier", choices=["core", "exam_only", "lookup"])
    s.add_argument("--note", help="lookup 现查速查备注")
    s.set_defaults(fn=cmd_tier)

    s = sub.add_parser("migrate", help="无损迁移 v1.1 数据仓库到 v2.0 schema（幂等）")
    s.add_argument("dir", nargs="?", help="数据仓库目录（默认按 LF_DATA 查找）")
    s.add_argument("--dry-run", action="store_true", help="只预检不写盘")
    s.add_argument("--backup", action="store_true", help="迁移前备份纯文本数据")
    s.set_defaults(fn=cmd_migrate)

    s = sub.add_parser("repair-jsonl", help="隔离修复损坏 JSONL（BOM/NUL/截断/非法行）")
    s.add_argument("path")
    s.add_argument("--write", action="store_true", help="真正修复（默认 dry-run 严格只读）")
    s.set_defaults(fn=cmd_repair_jsonl)

    s = sub.add_parser("briefing", help="≤300 字零上下文交接简报（目标/底线/错因/技能/语块/来源）")
    s.add_argument("--pack")
    s.add_argument("--max-chars", type=int, default=300)
    s.set_defaults(fn=cmd_briefing)

    s = sub.add_parser("log-session", help="一次提交多题并判分记账（支持幂等键/技能/多维 rubric）")
    s.add_argument("--file", help="会话 JSON 文件（默认 stdin）")
    s.add_argument("--pack")
    s.add_argument("--skill-id")
    s.add_argument("--rubric", help="顶层 rubric_scores JSON，例如 {\"FC\":6,\"LR\":5}")
    s.add_argument("--idempotency-key")
    s.set_defaults(fn=cmd_log_session)

    s = sub.add_parser("chunk", help="语块卡：add / list / review / grade")
    s.add_argument("action", choices=["add", "list", "review", "grade"])
    s.add_argument("pack")
    s.add_argument("chunk_id", nargs="?")
    s.add_argument("--file", help="add：语块卡 JSON（默认 stdin）")
    s.add_argument("--card", help="add：内联 JSON")
    s.add_argument("--count", type=int, default=10, help="review：取卡数量")
    s.add_argument("--rating", type=int, help="grade：1~4")
    s.add_argument("--idempotency-key")
    s.set_defaults(fn=cmd_chunk)

    s = sub.add_parser("doctor", help="数据仓库运行体检（schema/索引/来源/沙箱/语块/holdout）")
    s.add_argument("pack", nargs="?", help="只检查某学科包（默认全部）")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("diag", help="去偏波动体检 + 多维 Rubric + 技能 A/B")
    s.add_argument("pack")
    s.add_argument("--window", type=int, default=5)
    s.set_defaults(fn=cmd_diag)

    s = sub.add_parser("audit-sources", help="来源硬审计与反证冲突图谱")
    s.add_argument("pack")
    s.set_defaults(fn=cmd_audit_sources)

    s = sub.add_parser("sandbox", help="受限沙箱：python / shell")
    s.add_argument("kind", choices=["python", "shell"])
    s.add_argument("--file", help="参数 JSON（默认 stdin）")
    s.add_argument("--code")
    s.add_argument("--command")
    s.add_argument("--cases", help="python：test_cases JSON")
    s.add_argument("--fixtures", help="shell：fixture_files JSON")
    s.add_argument("--expected", help="shell：expected_stdout")
    s.add_argument("--timeout", type=float)
    s.add_argument("--max-output", type=int)
    s.add_argument("--max-mem", type=int)
    s.set_defaults(fn=cmd_sandbox)

    s = sub.add_parser("selftest", help="全库 6 科只读形式化性质自检")
    s.add_argument("--pack", help="只检某学科包")
    s.add_argument("--seed", type=int, default=0)
    s.set_defaults(fn=cmd_selftest)

    s = sub.add_parser("beta", help="3.1 Beta：只读体检、复制迁移、隔离重处理与回退核验")
    s.add_argument("beta_action", choices=["inspect", "migrate", "quarantine", "reprocess", "rollback",
                                           "recover", "rebuild", "snapshot"])
    s.add_argument("paths", nargs="+")
    s.add_argument("--file", help="reprocess：包含 record 和 note 的修复 JSON")
    s.set_defaults(fn=cmd_beta)

    s = sub.add_parser("mcp", help="以 MCP 服务（stdio）运行，给 Claude 桌面版、Claude Code、Codex 等宿主加载")
    s.set_defaults(fn=cmd_mcp)

    s = sub.add_parser("acp", help="以 ACP JSON-RPC 本地桥运行（stdio；--http 为本地回环）")
    s.add_argument("--http", action="store_true", help="启动本地 HTTP POST /acp")
    s.add_argument("--port", type=int, default=8767)
    s.set_defaults(fn=cmd_acp)

    s = sub.add_parser("serve", help="启动本地网页版")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--open", action="store_true", help="启动后打开浏览器")
    s.set_defaults(fn=cmd_serve)

    s = sub.add_parser("where", help="显示数据仓库位置")
    s.set_defaults(fn=cmd_where)

    s = sub.add_parser("note", help="记一条学习摘要到 sessions/")
    s.add_argument("text")
    s.set_defaults(fn=cmd_note)
    return ap


def main(argv=None):
    global JSON
    argv = list(sys.argv[1:] if argv is None else argv)
    JSON = "--json" in argv
    a = build().parse_args([x for x in argv if x != "--json"])
    try:
        a.fn(a)
    except LFError as e:
        if JSON:
            print(json.dumps({"error": str(e)}, ensure_ascii=False))
        else:
            print(f"lf: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
