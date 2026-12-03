"""Google NotebookLM 可插拔离线适配层（v1.0）。

定位：
- 核心引擎保持纯离线、零新增依赖，不依赖 Google 账号或联网鉴权；
- 默认采用离线知识包模式（offline_bundle）：把学科知识地图、证据筛选后的前人经验、
  个人技能卡、教材目录与脱敏错因摘要导出为 NotebookLM 可直接上传的 Markdown 源文档 + manifest.json；
- 支持把 NotebookLM 产出的研读摘要 / 学习指南 / FAQ（JSON 或结构化 Markdown）校验并去重回流至 experiences.jsonl；
- 支持 `mode="cli"` 探测外部 NotebookLM CLI（如 notebooklm-py / nlm），未安装或未配置时优雅回退至离线模式，绝不崩溃或假称云端已同步。

安全红线：
- 严禁打开、读取或导出 `holdout/` 下任何内容；
- 严禁导出任何明文 API Key 或敏感密钥。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from . import human_skill, model, yamlcompat as yaml
from .store import Data, LFError, _guard, stamp

_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-\.]{8,}['\"]?"),
]


def _redact(text: str) -> str:
    """脱敏可能误写入笔记/经验中的明文密钥片段。"""
    out = str(text)
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _norm_key(kind: str, title: str, summary: str) -> str:
    base = f"{kind.strip().lower()}|{re.sub(r'\s+', ' ', title).strip().lower()}|{re.sub(r'\s+', ' ', summary).strip().lower()}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def _write_doc(out_dir: Path, filename: str, content: str) -> dict:
    clean = _redact(content).rstrip() + "\n"
    raw = clean.encode("utf-8")
    p = out_dir / filename
    p.write_bytes(raw)
    return {"file": filename, "bytes": len(raw), "sha256": _sha256_bytes(raw)}


def export_notebook_bundle(
    data: Data,
    pack: str,
    out_dir: str | Path,
    *,
    include_experiences: bool = True,
    include_book_toc: bool = True,
    include_error_summary: bool = True,
) -> dict:
    """导出指定学科包的 NotebookLM 离线知识源目录（Markdown 源文档 + manifest.json）。

    严禁读取或包含 holdout/ 任何内容，也不输出明文密钥。
    """
    info = data.pack(pack)
    out = Path(out_dir).expanduser()
    # 防止导出路径指向或落入数据仓库 holdout/
    _guard(out, root=data.root)
    out.mkdir(parents=True, exist_ok=True)

    cmap = data.concept_map(pack)
    files: list[dict] = []
    counts = {
        "concepts": len(cmap),
        "experiences_exported": 0,
        "experiences_filtered_low": 0,
        "skills_exported": 0,
        "book_tocs": 0,
        "bottlenecks": 0,
    }

    # 1. 知识地图与蓝图权重
    by_ch: dict[str, list[dict]] = {}
    ch_names: dict[str, str] = {}
    for c in cmap:
        by_ch.setdefault(c["chapter"], []).append(c)
        ch_names[c["chapter"]] = c["chapter_name"]
    lines = [
        f"# {info.get('name', pack)}（{pack}）— 知识地图与蓝图权重",
        "",
        f"- 学科包 ID：`{pack}`",
        f"- 模式/领域：`{info.get('domain', info.get('mode', 'exam'))}`",
        f"- 导出时间：`{stamp()}`",
        "- 说明：本源文档由 LearnForge 离线生成，已严格排除盲测卷（holdout）内容。",
        "",
    ]
    for ch_id, cs in by_ch.items():
        lines.append(f"## {ch_names[ch_id]}（{ch_id}）")
        lines.append("")
        for c in cs:
            pre = "、".join(c["prereq"]) if c["prereq"] else "无"
            lines.append(f"- **{c['name']}** (`{c['id']}`) | 权重：{c['weight']:.1%} | 前置：{pre}")
        lines.append("")
    files.append(_write_doc(out, "01-knowledge-map.md", "\n".join(lines)))

    # 2. 经证据筛选的前人经验 / 资源 / 方法 / 避坑教训
    if include_experiences:
        all_exps = human_skill.experiences(data, pack)
        curated = [e for e in all_exps if human_skill.EVIDENCE_RANK.get(e.get("evidence_level", ""), 0) >= 2]
        filtered = len(all_exps) - len(curated)
        counts["experiences_exported"] = len(curated)
        counts["experiences_filtered_low"] = filtered
        curated.sort(key=lambda e: (-human_skill.EVIDENCE_RANK.get(e["evidence_level"], 0), e.get("id", "")))
        el = [
            f"# {info.get('name', pack)} — 筛选后的前人经验与避坑教训",
            "",
            f"- 已收录高/中证据条目：{len(curated)} 条（已过滤低证据/轶事 {filtered} 条）",
            "",
        ]
        if not curated:
            el.append("（当前尚无高/中证据等级的经验条目，可通过 `lf skill add-exp` 或 `lf notebooklm import` 补充。）")
        else:
            for e in curated:
                cs = "、".join(e.get("concepts") or []) or "通用"
                el.extend([
                    f"## [{e['kind']}/{e['evidence_level']}] {e['title']} (`{e['id']}`)",
                    f"- 来源：{e['source']}",
                    f"- 适用范围：{e['applicability']}（关联知识点：{cs}）",
                    "",
                    str(e["summary"]),
                    "",
                ])
        files.append(_write_doc(out, "02-prior-experiences.md", "\n".join(el)))

    # 3. 个人可执行技能卡
    skill_list = [s for s in human_skill.skills(data, pack) if s.get("status") != "deprecated"]
    counts["skills_exported"] = len(skill_list)
    sl = [
        f"# {info.get('name', pack)} — 个人技能卡（Human Skills）",
        "",
        f"- 当前有效/待修订技能卡：{len(skill_list)} 张",
        "",
    ]
    if not skill_list:
        sl.append("（尚未封装个人技能卡，可通过 `lf skill compile` 将有效经验固化为可执行流程。）")
    else:
        for s in skill_list:
            latest = s.get("versions", [{}])[-1]
            u = s.get("utility_score")
            u_txt = f"{u:.2f}" if isinstance(u, (int, float)) else "待实测"
            sl.append(f"## {s.get('title') or s.get('name', s['id'])} (`{s['id']}` v{s.get('current_version', 1)})")
            sl.append(f"- 状态：`{s.get('status', 'active')}` | 综合效用：{u_txt} | 适用边界：{latest.get('limits') or s.get('limits') or '通用'}")
            steps = latest.get("steps") or []
            if steps:
                sl.append("- 执行步骤：")
                for i, st in enumerate(steps, 1):
                    sl.append(f"  {i}. {st}")
            sl.append("")
    files.append(_write_doc(out, "03-personal-skills.md", "\n".join(sl)))

    # 4. 教材目录与参考资料
    if include_book_toc:
        bl = [f"# {info.get('name', pack)} — 教材目录与学习资料索引", ""]
        sources_md = data.p("packs", pack, "sources.md")
        if sources_md.exists():
            bl.append("## 学科包参考资料（sources.md）")
            bl.append("")
            bl.append(sources_md.read_text(encoding="utf-8").strip())
            bl.append("")
        book_dir = data.p("packs", pack, "book")
        toc_count = 0
        if book_dir.exists():
            for tf in sorted(list(book_dir.glob("*.toc.yaml")) + list(book_dir.glob("*.toc.json"))):
                toc_count += 1
                bl.append(f"## 教材目录：{tf.name}")
                bl.append("")
                raw_txt = tf.read_text(encoding="utf-8")
                parsed = json.loads(raw_txt) if tf.suffix == ".json" else (yaml.safe_load(raw_txt) or [])
                if isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict):
                            title = item.get("title") or item.get("name") or str(item)
                            page = item.get("page")
                            bl.append(f"- {title}" + (f"（p.{page}）" if page is not None else ""))
                        else:
                            bl.append(f"- {item}")
                else:
                    bl.append(str(parsed))
                bl.append("")
        counts["book_tocs"] = toc_count
        if not sources_md.exists() and toc_count == 0:
            bl.append("（尚未导入教材目录，可运行 `lf book import` 导入教材后重新导出。）")
        files.append(_write_doc(out, "04-book-toc.md", "\n".join(bl)))

    # 5. 脱敏错因与薄弱环节摘要（不含盲测卷、不含明文密钥）
    if include_error_summary:
        st = model.stats(data, pack).get(pack, {})
        m = model.mastery(data)
        weak_items = []
        for c in cmap:
            cm = m.get(c["id"], {})
            if cm.get("status") in ("weak", "shaky") or cm.get("open_errors"):
                weak_items.append((c, cm))
        counts["bottlenecks"] = len(weak_items)
        err_lines = [
            f"# {info.get('name', pack)} — 脱敏学习诊断与错因摘要",
            "",
            f"- 预测分（粗估）：{st.get('predicted_score', 0)}",
            "- 掌握度分布：" + "，".join(
                f"{model.STATUS_NAMES.get(k, k)} {v}" for k, v in (st.get("status_count") or {}).items()
            ),
            "",
        ]
        causes = st.get("error_causes") or {}
        if causes:
            err_lines.append("## 历史错因分布")
            err_lines.append("")
            for k, n in sorted(causes.items(), key=lambda x: (-x[1], x[0])):
                err_lines.append(f"- {model.CAUSE_NAMES.get(k, k)} (`{k}`)：{n} 次")
            err_lines.append("")
        if weak_items:
            err_lines.append("## 当前重点薄弱知识点")
            err_lines.append("")
            for c, cm in weak_items:
                oe = cm.get("open_errors") or {}
                oe_txt = "，".join(f"{model.CAUSE_NAMES.get(k, k)}×{n}" for k, n in oe.items()) if oe else "无未订正错因"
                err_lines.append(f"- **{c['name']}** (`{c['id']}`) | 状态：{model.STATUS_NAMES.get(cm.get('status', 'unseen'), cm.get('status'))} | {oe_txt}")
            err_lines.append("")
        else:
            err_lines.append("当前暂无薄弱知识点或未订正错因。")
            err_lines.append("")
        notes_path = data.p("learner", "teaching-notes.md")
        if notes_path.exists():
            nt = notes_path.read_text(encoding="utf-8").strip()
            if nt:
                err_lines.append("## 个人有效教学/方法笔记")
                err_lines.append("")
                err_lines.append(nt)
                err_lines.append("")
        files.append(_write_doc(out, "05-error-summary.md", "\n".join(err_lines)))

    manifest = {
        "schema_version": "1.0",
        "adapter": "notebooklm",
        "mode": "offline_bundle",
        "pack": pack,
        "pack_name": info.get("name", pack),
        "exported_at": stamp(),
        "holdout_excluded": True,
        "secrets_redacted": True,
        "counts": counts,
        "files": files,
        "usage_note": "可直接将本目录下的 Markdown 文件导入 Google NotebookLM 作为多源研读知识源。",
    }
    manifest_path = out / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "pack": pack,
        "out_dir": str(out),
        "manifest_path": str(manifest_path),
        "files": files,
        "counts": counts,
        "holdout_excluded": True,
        "secrets_redacted": True,
    }


def _parse_markdown_insights(text: str, pack: str, source_name: str) -> list[dict]:
    """解析结构化 Markdown（按 ## / ### 分节）为候选经验列表。"""
    entries: list[dict] = []
    cur_title: str | None = None
    cur_lines: list[str] = []

    def flush():
        if not cur_title:
            return
        meta = {
            "kind": "insight",
            "evidence_level": "medium",
            "source": f"NotebookLM 研读导出（{source_name}）",
            "applicability": f"{pack} 多源研读",
            "concepts": [],
        }
        body: list[str] = []
        for ln in cur_lines:
            m = re.match(r"^\s*[-*]\s*(kind|evidence_level|source|applicability|concepts)\s*[:：]\s*(.+)$", ln, re.I)
            if m:
                key, val = m.group(1).lower(), m.group(2).strip()
                if key == "concepts":
                    meta["concepts"] = [c.strip() for c in re.split(r"[,，、\s]+", val) if c.strip()]
                else:
                    meta[key] = val
            else:
                body.append(ln)
        summary = "\n".join(body).strip()
        entries.append({
            "kind": meta["kind"],
            "title": cur_title.strip(),
            "summary": summary,
            "source": meta["source"],
            "evidence_level": meta["evidence_level"],
            "applicability": meta["applicability"],
            "concepts": meta["concepts"],
        })

    for ln in text.splitlines():
        hm = re.match(r"^\s*#{2,3}\s+(.+?)\s*$", ln)
        if hm:
            flush()
            cur_title = hm.group(1)
            cur_lines = []
        elif cur_title is not None:
            cur_lines.append(ln)
    flush()
    return entries


def _load_insight_records(path: Path, pack: str) -> list[dict]:
    if not path.exists():
        raise LFError(f"导入路径不存在：{path}")
    if path.is_dir():
        records: list[dict] = []
        for f in sorted(path.iterdir()):
            if f.is_file() and f.suffix.lower() in (".json", ".jsonl", ".md") and f.name != "manifest.json":
                records.extend(_load_insight_records(f, pack))
        return records
    raw = path.read_text(encoding="utf-8")
    suf = path.suffix.lower()
    if suf == ".json":
        obj = json.loads(raw)
        if isinstance(obj, list):
            return obj
        if isinstance(obj, dict):
            for k in ("insights", "entries", "items", "experiences"):
                if isinstance(obj.get(k), list):
                    return obj[k]
            return [obj]
        raise LFError("JSON 导入文件必须是对象或数组")
    if suf == ".jsonl":
        out = []
        for n, line in enumerate(raw.splitlines(), 1):
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError as e:
                    raise LFError(f"{path} 第 {n} 行 JSON 非法：{e}") from e
        return out
    if suf in (".md", ".markdown", ".txt"):
        return _parse_markdown_insights(raw, pack, path.name)
    raise LFError(f"不支持的 NotebookLM 导入格式：{path.suffix}（支持 .json/.jsonl/.md）")


def import_notebook_insights(
    data: Data,
    pack: str,
    bundle_path: str | Path,
    *,
    dry_run: bool = True,
) -> dict:
    """解析 NotebookLM 导出的研读摘要/学习指南/FAQ，校验并去重映射为 experiences.jsonl。

    dry_run=True 时严格只读不落盘；dry_run=False 时仅落盘合法且不重复的条目。
    """
    data.pack(pack)
    p = Path(bundle_path).expanduser()
    _guard(p, root=data.root)
    raw_items = _load_insight_records(p, pack)

    known_concepts = {c["id"] for c in data.concept_map(pack)}
    existing_keys = {
        _norm_key(e.get("kind", ""), e.get("title", ""), e.get("summary", ""))
        for e in human_skill.experiences(data, pack)
    }
    seen_batch: set[str] = set()
    accepted: list[dict] = []
    rejected: list[dict] = []
    duplicates: list[dict] = []
    saved_ids: list[str] = []

    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            rejected.append({"index": idx, "reason": "条目必须是对象"})
            continue
        rec = {
            "kind": item.get("kind", "insight"),
            "title": str(item.get("title", "")).strip(),
            "summary": _redact(str(item.get("summary", "")).strip()),
            "source": str(item.get("source", "")).strip(),
            "evidence_level": item.get("evidence_level", "medium"),
            "applicability": str(item.get("applicability", f"{pack} 多源研读")).strip(),
            "concepts": item.get("concepts", []),
        }
        err = None
        if rec["kind"] not in human_skill.KINDS:
            err = f"kind 非法：{rec['kind']!r}"
        elif rec["evidence_level"] not in human_skill.EVIDENCE_LEVELS:
            err = f"evidence_level 非法：{rec['evidence_level']!r}"
        elif not rec["title"] or not rec["summary"] or not rec["source"] or not rec["applicability"]:
            err = "缺少必填字段（title/summary/source/applicability 均不能为空）"
        elif not isinstance(rec["concepts"], list):
            err = "concepts 必须是列表"
        else:
            unknown = [c for c in rec["concepts"] if c not in known_concepts]
            if unknown:
                err = f"知识点不在能力地图里：{unknown}"
        if err:
            rejected.append({"index": idx, "title": rec.get("title", ""), "reason": err})
            continue
        nk = _norm_key(rec["kind"], rec["title"], rec["summary"])
        if nk in existing_keys or nk in seen_batch:
            duplicates.append({"index": idx, "title": rec["title"], "reason": "与已有或同批经验重复"})
            continue
        seen_batch.add(nk)
        accepted.append(rec)

    if not dry_run:
        for rec in accepted:
            saved = human_skill.add_experience(data, pack, rec)
            saved_ids.append(saved["id"])

    return {
        "dry_run": dry_run,
        "pack": pack,
        "source_path": str(p),
        "ok": len(rejected) == 0,
        "accepted": accepted,
        "rejected": rejected,
        "duplicates": duplicates,
        "saved_ids": saved_ids,
    }


def notebooklm_status(data: Data, mode: str = "offline") -> dict:
    """检查 NotebookLM 适配状态。

    mode="offline"：离线知识包模式始终可用；
    mode="cli"：探测宿主机外部 CLI（notebooklm / nlm）与认证环境；不可用时优雅回退至离线模式，不崩溃、不虚报。
    """
    m = (mode or "offline").strip().lower()
    if m not in ("offline", "cli"):
        raise LFError(f"不支持的 NotebookLM 适配模式：{mode!r}（可选 offline / cli）")
    packs = data.packs()
    if m == "offline":
        return {
            "mode": "offline",
            "available": True,
            "cloud_synced": False,
            "packs": packs,
            "reason": "离线知识包模式就绪，可直接导出 Markdown 源文档与 manifest.json 导入 Google NotebookLM。",
            "guidance": "运行 `lf notebooklm export <pack> --out <dir>` 导出知识包；研读后用 `lf notebooklm import <pack> <path>` 回流经验。",
        }
    # mode == "cli"：只做本地可执行文件与环境检测，不发网络请求、不假称已同步
    cli_bin = shutil.which("notebooklm") or shutil.which("nlm")
    auth_hint = bool(os.environ.get("NOTEBOOKLM_STORAGE_STATE") or os.environ.get("NOTEBOOKLM_AUTH_JSON"))
    if not cli_bin:
        return {
            "mode": "cli",
            "available": False,
            "cloud_synced": False,
            "cli_binary": None,
            "fallback": "offline",
            "packs": packs,
            "reason": "未检测到外部 NotebookLM CLI（notebooklm / nlm），当前无法直连云端同步。",
            "guidance": "已自动建议回退至离线知识包模式：运行 `lf notebooklm export <pack> --out <dir>` 生成本地知识包手动导入 NotebookLM。",
        }
    if not auth_hint:
        return {
            "mode": "cli",
            "available": False,
            "cloud_synced": False,
            "cli_binary": cli_bin,
            "fallback": "offline",
            "packs": packs,
            "reason": f"检测到外部 CLI（{cli_bin}），但未检测到登录凭据环境变量（NOTEBOOKLM_STORAGE_STATE / NOTEBOOKLM_AUTH_JSON），不会假设已登录云端。",
            "guidance": "如需离线使用请直接执行 `lf notebooklm export`；如需 CLI 桥接请先在终端完成外部 CLI 登录鉴权。",
        }
    return {
        "mode": "cli",
        "available": True,
        "cloud_synced": False,
        "cli_binary": cli_bin,
        "fallback": "offline",
        "packs": packs,
        "reason": f"检测到外部 CLI（{cli_bin}）与凭据环境变量，可先导出离线知识包再由外部 CLI 上传。",
        "guidance": "核心引擎保持离线优先，请通过 `lf notebooklm export` 生成待同步知识源目录。",
    }
