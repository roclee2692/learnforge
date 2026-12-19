"""本地网页工作台与 HTTP API（仅绑定 127.0.0.1）。

- 兼容既有 `/api/call`、`/api/explain`、`/health`、`/host-test`；
- 标准 REST：overview / briefing / diagnostics / provenance(ETag) / skills-ab / chunks /
  questions(分页脱敏) / sessions(Idempotency-Key) / tiers(If-Match) / sandbox / export；
- 跨进程 SSE `/api/events`：事件源 `<LF_DATA>/ledger/events.jsonl`，支持 Last-Event-ID 补发；
- 统一安全头与错误码；前端资源 100% 本地，零外部 CDN。
- 安全红线：API Key 仅从环境变量读取，严禁读取或回退配置文件里的明文 api_key。
"""
from __future__ import annotations

import copy
import json
import mimetypes
import os
import re
import select
import socket
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import (__version__, journeys, chunks, curation, diagnostics, events, genui, human_skill,
               media_protocol, migrate, model, notebooklm, projection31, service, stream31, teaching_scripts,
               ui_bridge, yamlcompat as yaml)
from . import store as st
from .index_store import IndexStore
from .mcp_server import ui_html
from .store import CONFIG, Data, ETagConflict, LFError, compute_etag, read_jsonl

MAX_BODY_BYTES = 2 * 1024 * 1024
UI_DIR = Path(__file__).resolve().parent / "ui"
UI_DIST = UI_DIR / "dist"
UI_FALLBACK = UI_DIR / "studio-fallback"
STUDIO_INDEX = (UI_DIST / "index.html", UI_FALLBACK / "index.html")

# 高频只读端点的短 TTL 单飞缓存：写入风暴下合并重算，保证 P99 稳定
_TTL_CACHE: dict = {}
_TTL_LOCKS: dict = {}
_TTL_REFRESHING: set = set()
_TTL_LOCK = threading.RLock()
_OVERVIEW_FACT_CACHE: dict = {}
_OVERVIEW_STATS = {"committed": 0, "version_cache": 0, "computed": 0, "locked": 0, "mismatches": []}
_OVERVIEW_STATIC_CACHE: dict = {}
_OVERVIEW_RUNTIME_CACHE: dict = {}
_OVERVIEW_HOLDOUT_CACHE: dict = {}


def clear_result_cache() -> None:
    with _TTL_LOCK:
        _TTL_CACHE.clear()
        _OVERVIEW_FACT_CACHE.clear()
        _OVERVIEW_STATIC_CACHE.clear()
        _OVERVIEW_RUNTIME_CACHE.clear()
        _OVERVIEW_HOLDOUT_CACHE.clear()


def _ttl_cached(key, ttl: float, fn, *, force: bool = False, stale_ok: bool = False):
    now = time.monotonic()
    with _TTL_LOCK:
        hit = _TTL_CACHE.get(key)
        if not force and hit and now - hit[0] <= ttl:
            return hit[1]
        if not force and stale_ok and hit:
            # stale-while-revalidate：立即返回旧值，单飞后台刷新；读路径不等待重算
            if key not in _TTL_REFRESHING:
                _TTL_REFRESHING.add(key)

                def _refresh():
                    try:
                        value = fn()
                        with _TTL_LOCK:
                            _TTL_CACHE[key] = (time.monotonic(), value)
                    except Exception:
                        pass
                    finally:
                        with _TTL_LOCK:
                            _TTL_REFRESHING.discard(key)
                threading.Thread(target=_refresh, daemon=True).start()
            return hit[1]
        lock = _TTL_LOCKS.setdefault(key, threading.Lock())
    with lock:
        now = time.monotonic()
        with _TTL_LOCK:
            hit = _TTL_CACHE.get(key)
            if not force and hit and now - hit[0] <= ttl:
                return hit[1]
        value = fn()
        with _TTL_LOCK:
            _TTL_CACHE[key] = (time.monotonic(), value)
        return value


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'")
TRUSTED_INLINE_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
                      "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'")
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Content-Security-Policy": CSP,
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "SAMEORIGIN",
}
class BodyTooLarge(ValueError):
    pass


class UnsupportedMediaType(ValueError):
    pass


HOST_TEST = """<!doctype html><html><head><meta charset="utf-8"><title>MCP Apps 宿主模拟器</title>
<style>body{font:14px -apple-system,sans-serif;margin:0;display:grid;grid-template-columns:1fr 320px;height:100vh;background:#ffffff;color:#1f1e1c}
iframe{width:100%;border:0;border-right:1px solid #ddd;background:#ffffff}#log{padding:12px;overflow:auto;background:#f8f9fa}
#log div{margin:0 0 8px;white-space:pre-wrap;word-break:break-all}.chat{color:#185fa5}</style></head><body>
<iframe id="f" src="/app.html"></iframe><div id="log"><b>宿主日志</b><br><button id="genui-demo" type="button">发送示例 GenUI</button><br></div>
<script>
const f=document.getElementById('f'),log=document.getElementById('log');
const tool=new URLSearchParams(location.search).get('tool')||'lf_quiz';
const args=JSON.parse(new URLSearchParams(location.search).get('args')||'{"pack":"os","count":3}');
const theme=new URLSearchParams(location.search).get('theme')||'light';
const DEMO={version:'1.0',components:[
 {id:'host-callout',type:'callout',props:{tone:'info',title:'MCP Apps 声明式组件',text:'这张卡片由宿主通过 ui/notifications/tool-result 下发，动作会回传到聊天宿主。'},meta:{source:'curated',label:'宿主演示'}},
 {id:'host-quiz',type:'quiz',props:{kind:'single',stem:'关系代数中，投影运算 π 的作用是？',options:[{key:'A',label:'选行'},{key:'B',label:'选列'},{key:'C',label:'连接两张表'}]},meta:{source:'ai',label:'AI 动态题'}}
]};
document.body.style.background=theme==='dark'?'#1f1e1c':'#ffffff';
document.getElementById('genui-demo').onclick=()=>{send({jsonrpc:'2.0',method:'ui/notifications/tool-result',params:{structuredContent:{genui:DEMO}}});L('→ 已发送示例 GenUI（callout + quiz）')};
const hostVars={'--color-background-primary':'light-dark(#ffffff, #30302e)','--color-text-primary':'light-dark(#141413, #faf9f5)','--color-border-primary':'light-dark(rgba(0,0,0,.15), rgba(255,255,255,.15))'};
function L(t,c){const d=document.createElement('div');if(c)d.className=c;d.textContent=t;log.appendChild(d);log.scrollTop=1e9}
async function call(name,a){const r=await fetch('/api/call',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,arguments:a})});const j=await r.json();
 if(j.error)return{content:[{type:'text',text:j.error}],isError:true};return{content:[{type:'text',text:j.text}],structuredContent:j.data}}
function send(m){f.contentWindow.postMessage(m,'*')}
window.addEventListener('message',async e=>{const m=e.data;if(!m||m.jsonrpc!=='2.0')return;L('← '+m.method+(m.params&&m.method!=='ui/notifications/size-changed'?' '+JSON.stringify(m.params).slice(0,160):''));
 if(m.method==='ui/initialize')send({jsonrpc:'2.0',id:m.id,result:{protocolVersion:'2026-01-26',hostInfo:{name:'host-test',version:'1'},hostCapabilities:{},hostContext:{theme,styles:{variables:hostVars}}}});
 else if(m.method==='ui/notifications/initialized'){const r=await call(tool,args);send({jsonrpc:'2.0',method:'ui/notifications/tool-input',params:{arguments:args}});send({jsonrpc:'2.0',method:'ui/notifications/tool-result',params:r});L('→ tool-result '+tool)}
 else if(m.method==='tools/call'){const r=await call(m.params.name,m.params.arguments);send({jsonrpc:'2.0',id:m.id,result:r});L('→ result '+m.params.name)}
 else if(m.method==='ui/message'){L('聊天收到：'+m.params.content.map(c=>c.text).join(''),'chat');send({jsonrpc:'2.0',id:m.id,result:{}})}
 else if(m.method==='ui/notifications/size-changed'){f.style.height=m.params.height+'px'}
 else if(m.id!=null)send({jsonrpc:'2.0',id:m.id,result:{}})});
</script></body></html>"""


def llm_config(data: Data) -> dict:
    """读取 LLM 端点与环境变量名配置；明文 api_key 字段将被严格剥离并禁止使用。"""
    # A portable course or browser request cannot choose the recipient of a server key.
    cfg = {"base_url": os.environ.get("LF_PROVIDER_URL", "https://api.deepseek.com").rstrip("/"),
           "model": os.environ.get("LF_PROVIDER_MODEL", "deepseek-chat"),
           "api_key_env": "LF_PROVIDER_KEY" if os.environ.get("LF_PROVIDER_URL") else "DEEPSEEK_API_KEY"}
    # Preserve the historical configuration surface only to detect and discard
    # secrets. Endpoints and models remain server-bound; request data cannot
    # choose a credential recipient.
    from .store import load_yaml
    raw = load_yaml(data.root / "learnforge.yaml", {}) or {}
    llm = raw.get("llm") if isinstance(raw, dict) else None
    if isinstance(llm, dict) and llm.get("api_key"):
        cfg["_plaintext_key_ignored"] = True
    if os.getenv("LF_PREVIEW_ONLY") == "1":
        cfg["api_key_env"] = "LF_DISABLED_PREVIEW"
    cfg["base_url"] = _safe_upstream_base(None, cfg["base_url"])
    return cfg


def build_prompt(data: Data, q: str | None, mode: str, text: str) -> str:
    if mode.startswith("teach:"):
        cid = mode.split(":", 1)[1]
        notes = data.p("learner", "teaching-notes.md")
        return (f"你是我的期末复习老师。请讲解知识点「{cid}」：先用一句话说它解决什么问题，再讲机制，"
                f"给一个小例子，最后问我一个“为什么”的问题检查我是否理解。用中文，结论先行。\n"
                f"对我有效的讲法记录：\n{notes.read_text(encoding='utf-8') if notes.exists() else '（无）'}\n\n我的请求：{text}")
    ctx = service.explain_context(data, q)["data"]
    if mode == "grade":
        return ("你是阅卷老师。按下面的 rubric 逐条给我的答案打分，每条说得几分、差在哪。"
                "最后单独一行写“得分率：0~1 的小数”，再单独一行写“错因：concept/confusion/reading/calc/procedure/time/format 之一”"
                "（满分就写“错因：无”）。\n" + json.dumps(ctx, ensure_ascii=False, default=str) + f"\n\n我的请求：{text}")
    return ("你是我的期末复习老师。我答错了下面这道题。请先用一句话指出我错在哪一步，再讲为什么，"
            "计算过程以 verifier_traces 为准，不要自己重算；最后出一道同类的小题让我练。用中文，简洁。\n"
            + json.dumps(ctx, ensure_ascii=False, default=str) + f"\n\n我的请求：{text}")


def call_llm(cfg: dict, prompt: str) -> str:
    """只从环境变量读取 API Key；配置文件中即使写有明文 api_key 也会被拒绝。"""
    if cfg.get("api_key"):
        raise LFError("安全限制：禁止在配置中传递明文 api_key，请改为通过环境变量提供")
    env_name = cfg.get("api_key_env") or "DEEPSEEK_API_KEY"
    key = os.environ.get(env_name)
    if not key:
        raise LFError("no-key")
    req = urllib.request.Request(cfg["base_url"].rstrip("/") + "/chat/completions",
                                 data=json.dumps({"model": cfg["model"], "messages": [{"role": "user", "content": prompt}],
                                                  "temperature": 0.3}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with _upstream(req) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"]


# ---------------------------------------------------------------- 只读聚合

def _overview_facts(data: Data) -> dict:
    idx = IndexStore(data.root)
    idx.sync()
    attempts_summary = idx.attempt_summary("ledger/attempts.jsonl", sync=False)
    errors = idx.records("ledger/errors.jsonl", sync=False)
    counts = idx.line_counts()
    open_err = set()
    for e in errors:
        if not isinstance(e, dict):
            continue
        if e.get("event") == "fix" or e.get("fixed") is True:
            open_err.discard(e.get("q"))
        else:
            open_err.add(e.get("q"))
    out_packs = []
    bank_names = [r for r in counts if r.startswith("bank/") and r.endswith(".jsonl")]
    attempt_counts: dict = dict(attempts_summary["by_pack"])
    for p in data.packs():
        qcount = sum(counts[r] for r in bank_names
                     if r[len("bank/"):].split(".")[0] == p)
        due = 0
        try:
            if chunks.chunks_path(data, p).exists():
                due = chunks.due_count(data, p)
        except LFError:
            pass
        out_packs.append({
            "pack": p, "name": data.pack(p).get("name", p),
            "concepts": len(data.concept_map(p)), "questions": qcount,
            "attempts": attempt_counts.get(p, 0),
            "open_errors": sum(1 for q in open_err if str(q).startswith(p + "-")),
            "due_chunks": due,
        })
    last = attempts_summary["last"]
    cfg = llm_config(data)
    llm_env = cfg.get("api_key_env", "DEEPSEEK_API_KEY")
    llm_ready = bool(os.environ.get(llm_env))
    return {
        "packs": out_packs,
        "attempts": attempts_summary["total"],
        "open_errors": len(open_err),
        "holdout_runs": len(read_jsonl(data.root / "ledger" / "holdout.jsonl")),
        "schema_version": migrate.current_version(data.root),
        "latest_event": events.latest_id(data.root),
        "last_attempt": last,
        "version": __version__,
        "llm": {"configured": llm_ready, "env": llm_env, "model": cfg.get("model", "")},
    }


def overview(data: Data) -> dict:
    """Fresh, linearizable overview without a stale-TTL shortcut.

    A result is returned only when repository facts and the commit journal stay
    at the same version for the whole read. The common no-review path uses SQL
    aggregates instead of deserializing every attempt. External file appends
    are part of the version, so they also invalidate the exact-result cache.
    """
    def version():
        names = ("attempts.jsonl", "errors.jsonl", "sessions.jsonl", "reviews.jsonl", "review_queue.jsonl")
        sig = tuple((name, st._stat_sig(data.p("ledger", name))) for name in names)
        banks = tuple(st._dir_sig(list((data.root / "bank").glob("*.jsonl"))),)
        maps = tuple(st._dir_sig(list((data.root / "packs").glob("*/map.yaml"))),)
        journal = data.p("ledger", ".committed-session.json").exists()
        return events.latest_id(data.root), sig, banks, maps, journal

    def finish(out):
        if (data.root / "ledger/reviews.jsonl").exists():
            current = data.current_attempts()
            out["attempts"] = len(current)
            out["open_errors"] = len(data.current_errors())
            for pack in out["packs"]:
                pack["attempts"] = sum(1 for a in current if str(a.get("q", "")).startswith(pack["pack"] + "-"))
        out["pending_reviews"] = len(service.review_queue(data))
        return out

    root_key = str(data.root)
    committed = projection31.load(data)
    journal_active = data.p("ledger", ".committed-session.json").exists()
    current_versions = projection31.current_versions(data) if committed and not journal_active else None
    if committed and (journal_active or projection31.matches_version(committed, current_versions)):
        _OVERVIEW_STATS["committed"] += 1
        # Latest fully committed projection. An in-flight journal may commit
        # after this read; that ordering is linearizable and never mixes files.
        # matches() already verified bank/map signatures. A changed bank goes
        # through the full path below; the committed fast path need not sync it.
        open_err = set((committed.get("open_errors") or {}).keys())
        static_key = ((current_versions or projection31.current_versions(data))["content"],
                      st._stat_sig(data.p("ledger", "chunk_reviews.jsonl")), time.strftime("%Y-%m-%d"))
        static_hit = _OVERVIEW_STATIC_CACHE.get(root_key)
        if static_hit and static_hit[0] == static_key:
            out_packs = static_hit[1]
        else:
            counts = IndexStore(data.root).line_counts()
            out_packs = []
            bank_names = [r for r in counts if r.startswith("bank/") and r.endswith(".jsonl")]
            for p in data.packs():
                qcount = sum(counts.get(r, 0) for r in bank_names
                             if r[len("bank/"):].split(".")[0] == p)
                due = 0
                try:
                    if chunks.chunks_path(data, p).exists():
                        due = chunks.due_count(data, p)
                except LFError:
                    pass
                out_packs.append({"pack": p, "name": data.pack(p).get("name", p),
                                  "concepts": len(data.concept_map(p)), "questions": qcount,
                                  "attempts": 0, "open_errors": 0, "due_chunks": due})
            _OVERVIEW_STATIC_CACHE[root_key] = (static_key, out_packs)
        out_packs = [dict(p, attempts=(committed.get("attempts_by_pack") or {}).get(p["pack"], 0),
                          open_errors=sum(1 for q in open_err if str(q).startswith(p["pack"] + "-")))
                     for p in out_packs]
        runtime_key = (st._stat_sig(data.root / "learnforge.yaml"),
                       st._stat_sig(data.root / "ledger/.schema.json"),
                       os.environ.get("LF_PROVIDER_URL"), os.environ.get("LF_PROVIDER_MODEL"),
                       bool(os.environ.get("LF_PROVIDER_KEY")), bool(os.environ.get("DEEPSEEK_API_KEY")),
                       os.environ.get("LF_PREVIEW_ONLY"))
        runtime = _OVERVIEW_RUNTIME_CACHE.get((root_key, runtime_key))
        if runtime is None:
            runtime = (migrate.current_version(data.root), llm_config(data))
            _OVERVIEW_RUNTIME_CACHE[(root_key, runtime_key)] = runtime
        schema_version, cfg = runtime
        env_name = cfg.get("api_key_env", "DEEPSEEK_API_KEY")
        holdout_path = data.root / "ledger" / "holdout.jsonl"
        holdout_sig = st._stat_sig(holdout_path)
        holdout_key = (root_key, holdout_sig)
        if holdout_key not in _OVERVIEW_HOLDOUT_CACHE:
            _OVERVIEW_HOLDOUT_CACHE[holdout_key] = len(read_jsonl(holdout_path))
        return {"packs": out_packs, "attempts": committed.get("attempts", 0),
                "open_errors": len(open_err), "pending_reviews": committed.get("pending_reviews", 0),
                "holdout_runs": _OVERVIEW_HOLDOUT_CACHE[holdout_key],
                "schema_version": schema_version,
                "latest_event": events.latest_id(data.root), "last_attempt": committed.get("last_attempt"),
                "version": __version__,
                "llm": {"configured": bool(os.environ.get(env_name)), "env": env_name,
                        "model": cfg.get("model", "")}}

    for _ in range(4):
        before = version()
        if before[-1]:
            continue
        hit = _OVERVIEW_FACT_CACHE.get(root_key)
        if hit and hit[0] == before:
            _OVERVIEW_STATS["version_cache"] += 1
            return hit[1]
        latest = projection31.load(data)
        if latest is not None and latest != committed and projection31.matches(data, latest):
            # The first load raced an atomic publication. Re-read before doing
            # any expensive index work; the recursive call takes the fast path.
            return overview(data)
        out = finish(_overview_facts(data))
        after = version()
        if before == after and not after[-1]:
            _OVERVIEW_STATS["computed"] += 1
            if len(_OVERVIEW_STATS["mismatches"]) < 20:
                _OVERVIEW_STATS["mismatches"].append(projection31.mismatch(data, committed))
            _OVERVIEW_FACT_CACHE[root_key] = (after, out)
            projection31.refresh(data)
            return out
    with st.file_lock(data.p("ledger", "sessions.sessionlock")):
        _OVERVIEW_STATS["locked"] += 1
        service._project_commit(data, data.p("ledger", ".committed-session.json"))
        out = finish(_overview_facts(data))
        _OVERVIEW_FACT_CACHE[root_key] = (version(), out)
        projection31.refresh(data)
        return out


def _public_question(q: dict) -> dict:
    return service._public(q)  # 只含作答所需字段；答案/解析/验算配置零下发


def _question_page(data: Data, pack: str, query: dict) -> dict:
    data.pack(pack)
    try:
        page = int((query.get("page") or ["1"])[0])
        page_size = int((query.get("page_size") or ["20"])[0])
    except ValueError as e:
        raise LFError("page / page_size 必须是整数") from e
    if page < 1 or page_size < 1 or page_size > 100:
        raise LFError("page 必须 >=1，page_size 必须在 1..100")
    concept = (query.get("concept") or [""])[0].strip()
    qtype = (query.get("type") or [""])[0].strip()
    needle = (query.get("q") or [""])[0].strip().lower()
    qs = [q for q in data.bank().values() if data.pack_of(q) == pack]
    if concept:
        qs = [q for q in qs if any(str(c) == concept or str(c).startswith(concept + ".")
                                   for c in q.get("concept", []))]
    if qtype:
        qs = [q for q in qs if q.get("type") == qtype]
    if needle:
        def _matches_needle(q: dict) -> bool:
            hay = " ".join([
                str(q.get("id", "")),
                str(q.get("type", "")),
                str(q.get("stem", "")),
                " ".join(str(c) for c in (q.get("concept") or [])),
            ]).lower()
            return needle in hay
        qs = [q for q in qs if _matches_needle(q)]
    qs.sort(key=lambda q: q["id"])
    total = len(qs)
    pages = max(1, (total + page_size - 1) // page_size)
    chunk = qs[(page - 1) * page_size: page * page_size]
    return {"pack": pack, "total": total, "page": page, "page_size": page_size,
            "pages": pages, "questions": [_public_question(q) for q in chunk],
            "causes": model.CAUSE_NAMES}


def _tiers_payload(data: Data, pack: str) -> tuple[dict, str]:
    mp = data.p("packs", pack, "map.yaml")
    if not mp.exists():
        raise LFError(f"没有学科包 {pack}")
    etag = compute_etag(mp)
    cmap = data.concept_map(pack)
    return {"pack": pack, "etag": etag, "concepts": [
        {"id": c["id"], "name": c["name"], "chapter": c["chapter_name"],
         "tier": c["tier"], "lookup_note": c.get("lookup_note", "")} for c in cmap]}, etag


# ---------------------------------------------------------------- v3 studio 托管（薄路由）

def studio_index() -> bytes | None:
    for path in STUDIO_INDEX:
        if path.exists():
            return path.read_bytes()
    return None


def studio_asset(name: str) -> tuple[bytes, str] | None:
    """只允许 dist/assets / studio-fallback/assets 下的单层文件名，防目录穿越。"""
    if not name or "/" in name or "\\" in name or name in (".", "..") or name.startswith("."):
        return None
    for base in (UI_DIST / "assets", UI_FALLBACK / "assets"):
        candidate = (base / name).resolve()
        try:
            candidate.relative_to(base.resolve())
        except ValueError:
            continue
        if candidate.is_file():
            ctype = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            return candidate.read_bytes(), ctype
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise urllib.error.URLError("禁止上游重定向")


def _upstream(req):
    return urllib.request.build_opener(_NoRedirect()).open(req, timeout=90)


def _safe_upstream_base(raw, default):
    base = default.rstrip("/")
    if raw and raw != base:
        raise LFError("只能使用服务端已绑定的模型地址")
    url = urlsplit(base)
    local = url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost", "::1")
    if not url.hostname or url.username or url.password or url.query or url.fragment or (
            url.scheme != "https" and not local):
        raise LFError("模型地址无效")
    return base


def _chat_messages(body: dict) -> list[dict]:
    msgs = body.get("messages")
    if not isinstance(msgs, list) or not msgs or len(msgs) > 40:
        raise LFError("messages 必须是 1..40 条消息的数组")
    out = []
    total = 0
    for m in msgs:
        if not isinstance(m, dict):
            raise LFError("messages 的每一项必须是对象")
        role = m.get("role")
        content = m.get("content")
        if role not in ("system", "user", "assistant") or not isinstance(content, str):
            raise LFError("消息必须有合法的 role 与字符串 content")
        if len(content) > 24000:
            raise LFError("单条消息超过 24000 字符")
        total += len(content)
        out.append({"role": role, "content": content})
    if total > 120000:
        raise LFError("对话上下文超过 120000 字符")
    return out


def _emit_sse(wfile, payload: dict) -> None:
    wfile.write(("data: " + json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n\n").encode("utf-8"))
    wfile.flush()



# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    # ---- 响应
    def _headers(self, extra: dict | None = None):
        merged = dict(SECURITY_HEADERS)
        merged.update({k: v for k, v in (extra or {}).items() if v is not None})
        for k, v in merged.items():
            self.send_header(k, v)

    def _send(self, code: int, body: str | bytes, ctype: str = "application/json; charset=utf-8",
              extra: dict | None = None):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self._headers(extra)
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, code: int, obj, extra: dict | None = None):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str), extra=extra)

    def _abort(self, code: int, message: str, extra: dict | None = None):
        self._json(code, {"error": message, "code": f"E{code}"}, extra=extra)

    def _check_origin(self) -> bool:
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site == "cross-site":
            return False
        origin = self.headers.get("Origin")
        if origin is not None:
            port = self.server.server_address[1]
            allowed = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if origin.strip() not in allowed:
                return False
        return True

    def _read_json(self, *, allow_list: bool = False):
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as e:
            raise ValueError("Content-Length 非法") from e
        if length < 0:
            raise ValueError("Content-Length 非法")
        if length > MAX_BODY_BYTES:
            raise BodyTooLarge(f"请求体大小超限（上限 {MAX_BODY_BYTES} 字节）")
        if length > 0:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                raise UnsupportedMediaType("Content-Type 必须为 application/json")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError(f"请求体不是合法 JSON：{e}") from e
        if not isinstance(obj, dict) and not (allow_list and isinstance(obj, list)):
            raise ValueError("请求体必须是 JSON 对象")
        return obj

    def _route(self) -> tuple[str, dict]:
        sp = urlsplit(self.path)
        return unquote(sp.path), parse_qs(sp.query, keep_blank_values=True)

    def _handle_error(self, e: Exception):
        if isinstance(e, journeys.Conflict):
            return self._abort(409, str(e))
        if isinstance(e, BodyTooLarge):
            return self._abort(413, str(e))
        if isinstance(e, UnsupportedMediaType):
            return self._abort(415, str(e))
        if isinstance(e, ETagConflict):
            return self._abort(412, "ETag 冲突：资源已被修改", {"ETag": e.current})
        if isinstance(e, LFError):
            msg = str(e)
            if "没有学科包" in msg or "题库里没有" in msg or "没有语块卡" in msg:
                return self._abort(404, msg)
            if "已存在" in msg:
                return self._abort(409, msg)
            return self._abort(422, msg)
        if isinstance(e, OSError):
            return self._abort(500, "本地文件读写失败，请检查数据目录权限后重试。")
        if isinstance(e, (KeyError, TypeError, ValueError)):
            msg = re.sub(r"(?:[A-Za-z]:\\|/)[^\s'\",;:：，。]+", "<path>", str(e))
            return self._abort(400, f"{type(e).__name__}: {msg}")
        return self._abort(500, "本地服务内部错误，请稍后重试。")

    # ---- GET
    def do_GET(self):
        path, query = self._route()
        try:
            if path in ("/", "/app.html"):
                return self._send(200, ui_html(), "text/html; charset=utf-8",
                                  {"Content-Security-Policy": TRUSTED_INLINE_CSP})
            if path in ("/studio", "/studio/"):
                index = studio_index()
                if index is None:
                    return self._send(503, "<!doctype html><meta charset=\"utf-8\"><title>LearnForge</title><p>前端静态产物尚未构建。开发态请运行 <code>cd web && npm install && npm run build</code>；发布包应自带 <code>src/learnforge/ui/dist/</code>。</p>", "text/html; charset=utf-8")
                return self._send(200, index, "text/html; charset=utf-8")
            if path.startswith("/studio/assets/"):
                asset = studio_asset(path[len("/studio/assets/"):])
                if asset is None:
                    return self._abort(404, "not found")
                body, ctype = asset
                return self._send(200, body, ctype, {"Cache-Control": "public, max-age=31536000, immutable"})
            if path in ("/workbench", "/workbench.html"):
                return self._send(200, (UI_DIR / "workbench.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/workbench.css":
                return self._send(200, (UI_DIR / "workbench.css").read_bytes(), "text/css; charset=utf-8")
            if path == "/workbench.js":
                return self._send(200, (UI_DIR / "workbench.js").read_bytes(),
                                  "application/javascript; charset=utf-8")
            if path == "/host-test":
                return self._send(200, HOST_TEST, "text/html; charset=utf-8",
                                  {"Content-Security-Policy": TRUSTED_INLINE_CSP})
            if path == "/health":
                return self._json(200, {"ok": True, "version": __version__})
            if path == "/favicon.ico":
                return self._send(204, b"")
            if path == "/api/events":
                return self._sse(query)
            if path == "/api/workspace":
                return self._json(200, journeys.identity(Data()))
            if path == "/api/submissions" or re.fullmatch(r"/api/submissions/[^/]+", path):
                data = Data()
                session_id = path.rsplit("/", 1)[-1] if path != "/api/submissions" else (query.get("session_id") or [""])[0]
                key = (query.get("idempotency_key") or [""])[0]
                r = service.submission_snapshot_tool(data, session_id=session_id, idempotency_key=key)
                return self._json(200, r)
            if path == "/api/doctor":
                data = Data()
                pack = (query.get("pack") or [None])[0]
                return self._json(200, _ttl_cached(
                    ("doctor", str(data.root), pack), 5.0,
                    lambda: service.doctor_tool(data, pack), stale_ok=True))
            if path == "/api/overview":
                data = Data(overview_read=True)
                return self._json(200, overview(data))
            if path == "/api/briefing":
                data = Data()
                pack = (query.get("pack") or [None])[0]
                try:
                    max_chars = int((query.get("max_chars") or ["300"])[0])
                except ValueError as e:
                    raise LFError("max_chars 必须是整数") from e
                force = (query.get("fresh") or ["0"])[0] in ("1", "true")
                return self._json(200, _ttl_cached(
                    ("briefing", str(data.root), pack, max_chars), 1.0,
                    lambda: service.briefing(data, pack, max_chars=max_chars), force=force, stale_ok=True))
            if path == "/api/studio/curation":
                data = Data()
                try:
                    limit = int((query.get("limit") or ["10"])[0])
                except ValueError as e:
                    raise LFError("limit 必须是整数") from e
                task_type = (query.get("task_type") or ["final_exam"])[0]
                pack = (query.get("pack") or [None])[0]
                r = curation.recommend_resources(
                    data, pack=pack, concept=(query.get("concept") or [None])[0],
                    task_type=task_type, goal=(query.get("goal") or [None])[0],
                    level=(query.get("level") or [None])[0], limit=limit)
                return self._json(200, r)
            if path == "/api/studio/script":
                data = Data()
                pack = (query.get("pack") or ["os"])[0]
                scenario = (query.get("scenario") or [None])[0]
                r = teaching_scripts.build_script(data, pack, scenario,
                                                  task_type=(query.get("task_type") or [None])[0])
                return self._json(200, r)
            if path == "/api/studio/media":
                return self._json(200, media_protocol.list_capabilities())
            if path == "/api/studio/ui/state":
                data = Data()
                sid = (query.get("session_id") or [""])[0]
                return self._json(200, ui_bridge.session_state(data, sid))
            if path == "/api/studio/ui/components":
                data = Data()
                return self._json(200, ui_bridge.list_components(
                    data, (query.get("session_id") or [None])[0],
                    after=(query.get("after") or [None])[0]))
            if path == "/api/studio/ui/actions":
                data = Data()
                sid = (query.get("session_id") or [""])[0]
                try:
                    after = int((query.get("after") or ["0"])[0])
                except ValueError as e:
                    raise LFError("after 必须是整数") from e
                return self._json(200, ui_bridge.poll_actions(data, sid, after=after))
            if path == "/api/studio/human-skill/decision":
                data = Data()
                pack = (query.get("pack") or ["os"])[0]
                prefs = {}
                return self._json(200, human_skill.runtime_decision(
                    data, pack, bottleneck=(query.get("bottleneck") or [None])[0],
                    cause=(query.get("cause") or [None])[0],
                    task_type=(query.get("task_type") or ["final_exam"])[0], preferences=prefs))
            m = re.fullmatch(r"/api/packs/([^/]+)/(diagnostics|provenance|skills-ab|chunks|questions|tiers)",
                             path)
            if m:
                pack, kind = m.group(1), m.group(2)
                data = Data()
                if kind == "diagnostics":
                    try:
                        win = int((query.get("window") or ["5"])[0])
                    except ValueError as e:
                        raise LFError("window 必须是整数") from e
                    force = (query.get("fresh") or ["0"])[0] in ("1", "true")
                    return self._json(200, _ttl_cached(
                        ("diagnostics", str(data.root), pack, win), 1.0,
                        lambda: service.diagnostics_tool(data, pack, window=win), force=force, stale_ok=True))
                if kind == "provenance":
                    from . import provenance

                    def _prov_payload():
                        a = provenance.audit_pack_provenance(data, pack)
                        return {"pack": pack, "total": a["total"],
                                "unique_sources": a["unique_sources"],
                                "by_source_type": a["by_source_type"],
                                "unverified_count": a["unverified_count"],
                                "downgraded_entries": a["downgraded_entries"],
                                "downgraded_count": a["downgraded_count"],
                                "commercial_count": a["commercial_count"],
                                "with_counter_evidence": a["with_counter_evidence"],
                                "integrity_score": a["integrity_score"],
                                "conflict_groups": a["conflict_groups"]}
                    payload = _ttl_cached(("provenance", str(data.root), pack), 2.0, _prov_payload, stale_ok=True)
                    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                    etag = st.etag_for_content(body)
                    if self.headers.get("If-None-Match") == etag:
                        return self._send(304, b"", extra={"ETag": etag})
                    return self._send(200, body, extra={"ETag": etag})
                if kind == "skills-ab":
                    return self._json(200, _ttl_cached(
                        ("skills-ab", str(data.root), pack), 1.0,
                        lambda: service.skill_ab_tool(data, pack), stale_ok=True))
                if kind == "chunks":
                    cards = chunks.list_chunks(data, pack)
                    return self._json(200, {"pack": pack, "count": len(cards), "chunks": cards})
                if kind == "questions":
                    return self._json(200, _question_page(data, pack, query))
                if kind == "tiers":
                    payload, etag = _tiers_payload(data, pack)
                    return self._json(200, payload, {"ETag": etag})
            if path == "/api/sessions":
                return self._abort(405, "GET 不支持；请使用 POST /api/sessions", {"Allow": "POST"})
            self._abort(404, "not found")
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:  # noqa: BLE001 - 统一错误映射
            self._handle_error(e)

    # ---- POST
    def do_POST(self):
        path, query = self._route()
        try:
            if not self._check_origin():
                return self._abort(403, "禁止跨源请求。")
            if path == "/api/events":
                return self._abort(405, "请使用 GET /api/events", {"Allow": "GET"})
            body = self._read_json(allow_list=(path == "/api/sessions"))
            data = Data()
            connection=getattr(self.server,'connection',None)
            if path=="/api/connection":
                if not connection:return self._json(200,dict(available=False))
                if body.get('op')=='status':return self._json(200,connection.status())
                if body.get('op')=='forget':return self._json(200,connection.forget())
                return self._abort(422,'未知连接操作')
            remote_key=self.headers.get("X-LF-DeepSeek","")
            if path in ('/api/mentor','/api/world','/api/life','/api/lenses') and self.headers.get('X-LF-Shared')=='1':
                if not connection or body.get('op')=='connect':return self._abort(422,'请重新连接')
                remote_key=connection.resolve(body)
            if path == "/api/cards":
                from . import cards
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self._abort(403, "仅允许本机使用练习卡。")

                def _resolve_cards_key():
                    if self.headers.get("X-LF-Shared") == "1":
                        if not connection:
                            raise LFError("请重新连接。")
                        return connection.resolve(body)
                    return remote_key

                return self._json(200, cards.handle(data, body, resolve_key=_resolve_cards_key))
            if path == "/api/labgrid":
                from .labgrid import grid
                return self._json(200, grid(body))
            if path == "/api/lenses":
                from .lenses import handle
                if body.get("op")=="play" and self.client_address[0] not in ("127.0.0.1","::1"):
                    return self._abort(403,"远程模型仅允许本机调用")
                return self._json(200,handle(data,body,remote_key))
            if path == "/api/life":
                from .life import handle
                if body.get("op")=="live" and self.client_address[0] not in ("127.0.0.1","::1"):
                    return self._abort(403,"远程模型仅允许本机调用")
                return self._json(200,handle(data,body,remote_key))
            if path == "/api/world":
                from .world import handle
                if body.get("op")=="ask" and self.client_address[0] not in ("127.0.0.1","::1"):
                    return self._abort(403,"远程模型仅允许本机调用")
                try:
                    return self._json(200,handle(data,body,remote_key))
                except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError):
                    return self._abort(422,"世界读取或模型响应异常，请重试。")
            if path == "/api/mentor":
                from . import mentor
                try:
                    if self.client_address[0] not in ('127.0.0.1','::1'):
                        return self._abort(403,'仅允许本机应用连接。')
                    response=mentor.handle(body, [] if body.get('op')=='connect' else _chat_messages(body),remote_key)
                    if connection and body.get('op')=='connect' and body.get('share') is True:
                        try:
                            connection.save(body,remote_key)
                            response['shared']=True
                        except Exception:
                            response['shared']=False
                except (ValueError,KeyError,TypeError,AttributeError,IndexError):
                    return self._abort(422,'模型回复格式无效，请明确变量和假设后重试。')
                except OSError:
                    return self._abort(503,'本地推理超时或服务断开，请重新连接。')
                return self._json(200,response)
            if path == "/api/dialogue":
                from .dialogue import handle
                return self._json(200, handle(data, body))
            if path == "/api/inquiry":
                from .inquiry import handle
                return self._json(200, handle(data, body))
            if path == "/api/studio/genui/validate":
                payload = body.get("payload") if isinstance(body.get("payload"), dict) else body
                result = genui.validate_envelope(payload)
                return self._json(200, result)
            if path == "/api/studio/curation/register":
                pack = str(body.get("pack") or "")
                if not pack:
                    return self._abort(422, "缺少 pack")
                return self._json(200, curation.register_resource(Data(), pack, body.get("resource") or {}))
            if path == "/api/studio/curation/verify":
                return self._json(200, curation.verify_resource(Data(), body.get("resource") or {}, pack=body.get("pack")))
            if path == "/api/studio/render":
                r = ui_bridge.publish_component(Data(), str(body.get("session_id") or ""),
                                                body.get("envelope") or {}, pack=body.get("pack"))
                return self._json(200, r)
            if path == "/api/studio/actions":
                r = ui_bridge.submit_action(Data(), str(body.get("session_id") or ""),
                                            body.get("action") or {}, idempotency_key=body.get("idempotency_key"))
                return self._json(200, r)
            if path == "/api/studio/media/invoke":
                approval = bool(body.get("approved", False))
                return self._json(200, media_protocol.invoke(Data(), str(body.get("capability") or ""),
                                                             body.get("params") or {}, approved=approval))
            if path == "/api/studio/chat":
                return self._studio_chat(body)
            if path == "/api/call":
                name = body.get("name")
                if not isinstance(name, str) or not name.strip():
                    return self._abort(400, "缺少工具名 name")
                args = body.get("arguments")
                if args is not None and not isinstance(args, dict):
                    return self._abort(400, "arguments 必须是对象")
                r = service.call(name, args or {}, data)
                return self._json(200, {"text": r["text"], "data": r["data"]})
            if path == "/api/sessions":
                if isinstance(body, list):
                    payload = {"answers": body}
                else:
                    payload = dict(body)
                if "answers" not in payload:
                    return self._abort(400, "缺少 answers")
                key = self.headers.get("Idempotency-Key")
                if key:
                    payload["idempotency_key"] = key
                r = service.log_session(data, payload.pop("answers"), **payload)
                return self._json(200, r)
            m = re.fullmatch(r"/api/packs/([^/]+)/chunks(?:/(review|grade|dictation-check))?", path)
            if m:
                pack = m.group(1)
                action = m.group(2)
                if action == "review":
                    return self._json(200, service.chunk_review(data, pack, count=int(body.get("count", 10))))
                if action == "grade":
                    return self._json(200, service.chunk_grade(
                        data, pack, str(body.get("chunk_id", "")), int(body.get("rating", 0)),
                        idempotency_key=body.get("idempotency_key")))
                if action == "dictation-check":
                    from . import dictation
                    chunk_id = str(body.get("chunk_id") or "").strip()
                    if not chunk_id:
                        raise LFError("缺少 chunk_id")
                    cards = {c["id"]: c for c in chunks.list_chunks(data, pack)}
                    if chunk_id not in cards:
                        raise LFError(f"{pack} 没有语块卡 {chunk_id}")
                    allow_umlaut = body.get("allow_umlaut_fallback", True)
                    if not isinstance(allow_umlaut, bool):
                        allow_umlaut = str(allow_umlaut).strip().lower() not in ("0", "false", "no")
                    raw_check_plural = body.get("check_plural", None)
                    if raw_check_plural is not None and not isinstance(raw_check_plural, bool):
                        raw_check_plural = str(raw_check_plural).strip().lower() in ("1", "true", "yes")
                    return self._json(200, dictation.check_german_dictation(
                        cards[chunk_id],
                        str(body.get("given_article") or ""),
                        str(body.get("given_word") or ""),
                        str(body.get("given_plural") or ""),
                        allow_umlaut_fallback=allow_umlaut,
                        check_plural=raw_check_plural,
                        slow_mode=bool(body.get("slow_mode", False)),
                    ))
                return self._json(200, service.chunk_add(data, pack, body.get("card", body)))
            if path == "/api/sandbox/run":
                kind = body.pop("kind", None)
                r = service.sandbox_verify_tool(data, kind, **body)
                return self._json(200, r)
            m = re.fullmatch(r"/api/packs/([^/]+)/export/notebooklm", path)
            if m:
                pack = m.group(1)
                data.pack(pack)
                out = data.root / "exports" / "notebooklm" / pack
                r = notebooklm.export_notebook_bundle(
                    data, pack, out,
                    include_experiences=bool(body.get("include_experiences", True)),
                    include_book_toc=bool(body.get("include_book_toc", True)),
                    include_error_summary=bool(body.get("include_error_summary", True)))
                manifest = json.loads((Path(r["manifest_path"])).read_text(encoding="utf-8"))
                events.publish(data.root, "export", {"path": f"exports/notebooklm/{pack}"})
                return self._json(200, {"text": f"已导出 {pack} NotebookLM 离线包", "data": {
                    "pack": pack, "out_dir": r["out_dir"], "manifest_path": r["manifest_path"],
                    "files": r["files"], "counts": r["counts"], "manifest": manifest}})
            if path == "/api/explain":
                mode, q = body.get("mode", "explain"), body.get("q")
                prompt = build_prompt(data, q, mode, body.get("text", ""))
                cfg = llm_config(data)
                try:
                    text = call_llm(cfg, prompt)
                except LFError:
                    extra = ("（检测到配置文件含明文 api_key，出于安全已忽略，请改用环境变量。）"
                             if cfg.get("_plaintext_key_ignored") else "")
                    return self._json(200, {"prompt": prompt,
                                            "note": f"没有找到 API key（环境变量 {cfg['api_key_env']}）。{extra}"
                                                    "把下面的提示词复制到任意 AI 聊天里（DeepSeek、豆包、ChatGPT 都行）："})
                if mode == "grade" and q:
                    mm = re.search(r"得分率[:：]\s*([01](?:\.\d+)?)", text)
                    cc = re.search(r"错因[:：]\s*(concept|confusion|reading|calc|procedure|time|format)", text)
                    if mm:
                        service.grade_subjective(data, q, float(mm.group(1)),
                                                 cause=cc.group(1) if cc else None,
                                                 feedback=text[:500])
                        text += "\n\n（已按这个得分率记入账本）"
                return self._json(200, {"text": text})
            if self._get_route(path):
                return self._abort(405, "方法不允许", {"Allow": "GET"})
            self._abort(404, "not found")
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:  # noqa: BLE001
            self._handle_error(e)

    # ---- PUT
    def do_PUT(self):
        path, _ = self._route()
        try:
            if not self._check_origin():
                return self._abort(403, "禁止跨源请求。")
            body = self._read_json()
            m = re.fullmatch(r"/api/packs/([^/]+)/tiers/([^/]+)", path)
            if not m:
                if self._get_route(path):
                    return self._abort(405, "方法不允许", {"Allow": "GET"})
                return self._abort(404, "not found")
            pack, concept = m.group(1), m.group(2)
            data = Data()
            data.pack(pack)
            tier = body.get("tier")
            if tier not in model.TIERS:
                return self._abort(422, f"tier 只能是 {list(model.TIERS)}")
            mp = data.p("packs", pack, "map.yaml")
            current_etag = compute_etag(mp)
            if_match = self.headers.get("If-Match")
            if not if_match:
                return self._abort(412, "缺少 If-Match（请先 GET /api/packs/<pack>/tiers 取 ETag）",
                                   {"ETag": current_etag})
            doc = yaml.safe_load(mp.read_text(encoding="utf-8")) or {}
            found = None
            for ch in doc.get("chapters", []):
                for c in ch.get("concepts", []):
                    if c.get("id") == concept:
                        found = c
                        break
                if found:
                    break
            if found is None:
                return self._abort(404, f"{pack} 能力地图里没有知识点 {concept}")
            found["tier"] = tier
            if body.get("lookup_note") is not None:
                found["lookup_note"] = str(body["lookup_note"])
            new_text = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)
            new_etag = st.write_with_etag(mp, new_text, if_match)
            events.publish(data.root, "tier", {"path": f"packs/{pack}/map.yaml"})
            return self._json(200, {"pack": pack, "concept": concept, "tier": tier,
                                    "tier_name": model.TIER_NAMES[tier], "etag": new_etag},
                              {"ETag": new_etag})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:  # noqa: BLE001
            self._handle_error(e)

    def do_DELETE(self):
        path, _ = self._route()
        if not self._check_origin():
            return self._abort(403, "禁止跨源请求。")
        if self._get_route(path):
            return self._abort(405, "方法不允许", {"Allow": "GET"})
        self._abort(404, "not found")

    def do_PATCH(self):
        self._abort(405, "方法不允许")

    def _get_route(self, path: str) -> bool:
        return bool(path in ("/", "/app.html", "/studio", "/studio/", "/workbench", "/workbench.html",
                             "/workbench.css", "/workbench.js", "/host-test", "/health", "/api/events",
                             "/api/overview", "/api/briefing", "/api/sessions", "/api/doctor",
                             "/api/studio/chat", "/api/studio/genui/validate", "/api/studio/curation",
                             "/api/studio/script", "/api/studio/media", "/api/studio/media/invoke",
                             "/api/studio/ui/state", "/api/studio/ui/components", "/api/studio/ui/actions",
                             "/api/studio/human-skill/decision", "/api/studio/curation/register",
                             "/api/studio/curation/verify", "/api/studio/render", "/api/studio/actions")
                    or path.startswith("/studio/assets/")
                    or re.fullmatch(r"/api/packs/[^/]+/(diagnostics|provenance|skills-ab|chunks|questions|tiers)",
                                    path))

    # ---- v3 真实模型流式代理（密钥只在服务端环境变量）
    def _studio_chat(self, body: dict):
        data = Data()
        cfg = llm_config(data)
        env_name = cfg.get("api_key_env") or "DEEPSEEK_API_KEY"
        key = os.environ.get(env_name)
        if not key:
            return self._json(409, {"error": f"未检测到环境变量 {env_name}；请使用本地模拟演示模式，或复制提示词到免费 AI 后导入。"})
        try:
            base = _safe_upstream_base(body.get("base_url"), cfg.get("base_url") or "")
            model = cfg["model"]
            if body.get("model") and body["model"] != model:
                raise LFError("只能使用服务端配置的模型")
            messages = _chat_messages(body)
            context = stream31.build_model_context(
                goal={"id": str(body.get("goal_id") or body.get("session_id") or "current"),
                      "text": str(body.get("goal") or body.get("goal_id") or "current")},
                question=messages[-1]["content"], history=messages[:-1],
                submitted=bool(body.get("submitted")), grading_receipt=body.get("grading_receipt"),
                session_id=str(body.get("session_id") or "studio"), request_id=body.get("request_id"),
                turn_id=body.get("turn_id"), scenario=body.get("scenario"))
        except LFError as e:
            return self._abort(422, str(e))
        payload = json.dumps({"model": model, "messages": context["messages"], "stream": True,
                              "metadata": {"request_id": context["request_id"], "turn_id": context["turn_id"],
                                           "session_id": context["session_id"]},
                              "temperature": 0.3}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(base + "/chat/completions", data=payload,
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {key}",
                                              "X-Request-ID": context["request_id"],
                                              "X-Turn-ID": context["turn_id"],
                                              "Idempotency-Key": context["request_id"],
                                              "Accept": "text/event-stream"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self._headers({"Cache-Control": "no-store"})
        self.end_headers()
        self.close_connection = True
        sent_any = False
        seen_deltas = set()
        _emit_sse(self.wfile, {"context": context["manifest"], "request_id": context["request_id"],
                              "turn_id": context["turn_id"], "mode": "server-window"})
        try:
            with _upstream(req) as r:
                ctype = r.headers.get("Content-Type", "")
                if "text/event-stream" not in ctype:
                    raw = r.read()
                    try:
                        obj = json.loads(raw.decode("utf-8"))
                        text = obj["choices"][0]["message"]["content"]
                    except (ValueError, KeyError, IndexError, TypeError, UnicodeDecodeError):
                        text = ""
                    if text:
                        _emit_sse(self.wfile, {"delta": text})
                        sent_any = True
                else:
                    complete = False
                    for raw_line in r:
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line.startswith("data:"):
                            continue
                        chunk = line[5:].strip()
                        if chunk == "[DONE]":
                            complete = True
                            break
                        try:
                            obj = json.loads(chunk)
                        except ValueError:
                            return _emit_sse(self.wfile, {"error": "模型响应格式错误，请重试"})
                        if not isinstance(obj, dict) or obj.get("error"):
                            return _emit_sse(self.wfile, {"error": "上游模型拒绝了请求，请核对模型与额度"})
                        delta = ""
                        try:
                            choice = (obj.get("choices") or [{}])[0]
                            delta = (choice.get("delta") or {}).get("content") or (choice.get("message") or {}).get("content") or ""
                        except (AttributeError, IndexError, TypeError):
                            delta = ""
                        if delta and not isinstance(delta, str):
                            return _emit_sse(self.wfile, {"error": "无法识别模型输出格式"})
                        if delta:
                            if delta in seen_deltas:
                                continue
                            seen_deltas.add(delta)
                            _emit_sse(self.wfile, {"delta": delta})
                            sent_any = True
                    if not complete:
                        return _emit_sse(self.wfile, {"error": "模型响应中断，请重试"})
            if not sent_any:
                return _emit_sse(self.wfile, {"error": "模型没有返回有效内容"})
            _emit_sse(self.wfile, {"done": True})
        except urllib.error.HTTPError as e:
            msg = f"上游模型接口返回 HTTP {e.code}"
            if e.code in (401, 403):
                msg += "：密钥无效或无权限"
            elif e.code == 429:
                msg += "：请求过多或额度不足"
            try:
                _emit_sse(self.wfile, {"error": msg})
            except (BrokenPipeError, ConnectionResetError):
                pass
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            try:
                _emit_sse(self.wfile, {"error": "无法连接上游模型，请检查网络后重试"})
            except (BrokenPipeError, ConnectionResetError):
                pass
        except (BrokenPipeError, ConnectionResetError):
            pass
        return None

    # ---- SSE
    def _sse(self, query: dict):
        raw_last = self.headers.get("Last-Event-ID") or (query.get("last_event_id") or ["0"])[0]
        try:
            last = int(raw_last or 0)
        except ValueError:
            return self._abort(400, "Last-Event-ID 必须是整数")
        data = Data()
        root = data.root
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("X-Accel-Buffering", "no")
        self._headers({"Cache-Control": "no-store"})
        self.end_headers()
        self.close_connection = True

        def write_event(ev: dict):
            payload = json.dumps(ev.get("data") or {}, ensure_ascii=False, separators=(",", ":"))
            name = ev.get("event") or "message"
            if name == "error":  # SSE 保留事件名：改名避免触发浏览器 onerror
                name = "error_log"
            self.wfile.write(f"id: {ev['id']}\nevent: {name}\ndata: {payload}\n\n"
                             .encode("utf-8"))

        try:
            self.wfile.write(b"retry: 1000\n\n")
            self.wfile.flush()
            path = events.events_path(root)
            replay_offset = path.stat().st_size if path.exists() else 0
            replay, truncated = events.read_since(root, last)
            if truncated:
                self.wfile.write(b"event: resync\ndata: {\"reason\":\"history_truncated\"}\n\n")
            for ev in replay:
                write_event(ev)
                last = max(last, int(ev["id"]))
            self.wfile.flush()
            fh = None
            # Events appended after this point are read by the tail loop. This
            # closes the replay-then-stat race that could otherwise skip one.
            offset = replay_offset
            idle = 0
            while True:
                # 主动探测客户端断开：SSE 下行空闲时也能立即回收连接/线程/FD
                try:
                    ready, _, _ = select.select([self.connection], [], [], 0)
                    if ready and self.connection.recv(1, socket.MSG_PEEK) == b"":
                        break
                except (OSError, ValueError):
                    break
                if fh is None and path.exists():
                    fh = path.open("rb")
                    fh.seek(min(offset, path.stat().st_size))
                if fh is not None:
                    try:
                        size = path.stat().st_size
                    except OSError:
                        size = offset
                    if size < fh.tell():  # 事件文件被环缓冲压缩
                        fh.close()
                        fh = path.open("rb")
                    chunk = fh.read()
                    if chunk:
                        for line in chunk.splitlines():
                            if not line.strip():
                                continue
                            try:
                                ev = json.loads(line.decode("utf-8"))
                            except (UnicodeDecodeError, json.JSONDecodeError):
                                continue
                            if isinstance(ev, dict) and isinstance(ev.get("id"), int) and ev["id"] > last:
                                write_event(ev)
                                last = ev["id"]
                        self.wfile.flush()
                        idle = 0
                    else:
                        idle += 1
                        if idle % 300 == 0:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                time.sleep(0.05)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                if fh is not None:
                    fh.close()
            except (OSError, UnboundLocalError):
                pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


def make_server(port: int = 8765) -> ThreadingHTTPServer:
    return Server(("127.0.0.1", port), Handler)


def serve(port: int = 8765, open_browser: bool = False):
    srv = make_server(port)
    url = f"http://127.0.0.1:{srv.server_address[1]}/studio"
    print(f"LearnForge 网页工作台：{url}（Ctrl+C 退出；旧版题卡 /app.html?legacy=1）", flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()