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
import os
import re
import select
import socket
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import (__version__, chunks, diagnostics, events, migrate, model, notebooklm,
               service, yamlcompat as yaml)
from . import store as st
from .index_store import IndexStore
from .mcp_server import ui_html
from .store import CONFIG, Data, ETagConflict, LFError, compute_etag, read_jsonl

MAX_BODY_BYTES = 2 * 1024 * 1024
UI_DIR = Path(__file__).resolve().parent / "ui"

# 高频只读端点的短 TTL 单飞缓存：写入风暴下合并重算，保证 P99 稳定
_TTL_CACHE: dict = {}
_TTL_LOCKS: dict = {}
_TTL_REFRESHING: set = set()
_TTL_LOCK = threading.RLock()


def clear_result_cache() -> None:
    with _TTL_LOCK:
        _TTL_CACHE.clear()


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
       "img-src 'self' data:; connect-src 'self'")
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Content-Security-Policy": CSP,
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "SAMEORIGIN",
}
class BodyTooLarge(ValueError):
    pass


HOST_TEST = """<!doctype html><html><head><meta charset="utf-8"><title>MCP Apps 宿主模拟器</title>
<style>body{font:14px -apple-system,sans-serif;margin:0;display:grid;grid-template-columns:1fr 320px;height:100vh;background:#ffffff;color:#1f1e1c}
iframe{width:100%;border:0;border-right:1px solid #ddd;background:#ffffff}#log{padding:12px;overflow:auto;background:#f8f9fa}
#log div{margin:0 0 8px;white-space:pre-wrap;word-break:break-all}.chat{color:#185fa5}</style></head><body>
<iframe id="f" src="/app.html"></iframe><div id="log"><b>宿主日志</b></div>
<script>
const f=document.getElementById('f'),log=document.getElementById('log');
const tool=new URLSearchParams(location.search).get('tool')||'lf_quiz';
const args=JSON.parse(new URLSearchParams(location.search).get('args')||'{"pack":"os","count":3}');
const theme=new URLSearchParams(location.search).get('theme')||'light';
document.body.style.background=theme==='dark'?'#1f1e1c':'#ffffff';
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
    cfg = {}
    if CONFIG.exists():
        cfg.update((yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}).get("llm") or {})
    cfg.update(data.cfg.get("llm") or {})
    has_plaintext = bool(cfg.pop("api_key", None))
    cfg.setdefault("base_url", "https://api.deepseek.com")
    cfg.setdefault("model", "deepseek-chat")
    cfg.setdefault("api_key_env", "DEEPSEEK_API_KEY")
    if has_plaintext:
        cfg["_plaintext_key_ignored"] = True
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
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())["choices"][0]["message"]["content"]


# ---------------------------------------------------------------- 只读聚合

def overview(data: Data) -> dict:
    idx = IndexStore(data.root)
    idx.sync()
    attempts = idx.records("ledger/attempts.jsonl", sync=False)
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
    attempt_counts: dict = {}
    for a in attempts:
        k = str(a.get("q", "")).split("-")[0]
        attempt_counts[k] = attempt_counts.get(k, 0) + 1
    for p in data.packs():
        qcount = sum(counts[r] for r in bank_names
                     if r[len("bank/"):].split(".")[0] == p)
        due = 0
        try:
            if chunks.chunks_path(data, p).exists():
                due = chunks.review_chunks(data, p, count=100000)["due_count"]
        except LFError:
            pass
        out_packs.append({
            "pack": p, "name": data.pack(p).get("name", p),
            "concepts": len(data.concept_map(p)), "questions": qcount,
            "attempts": attempt_counts.get(p, 0),
            "open_errors": sum(1 for q in open_err if str(q).startswith(p + "-")),
            "due_chunks": due,
        })
    last = attempts[-1].get("t") if attempts else None
    cfg = llm_config(data)
    llm_env = cfg.get("api_key_env", "DEEPSEEK_API_KEY")
    llm_ready = bool(os.environ.get(llm_env))
    return {
        "packs": out_packs,
        "attempts": len(attempts),
        "open_errors": len(open_err),
        "holdout_runs": len(read_jsonl(data.root / "ledger" / "holdout.jsonl")),
        "schema_version": migrate.current_version(data.root),
        "latest_event": events.latest_id(data.root),
        "last_attempt": last,
        "version": __version__,
        "llm": {"configured": llm_ready, "env": llm_env, "model": cfg.get("model", "")},
    }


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
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            if v is None:
                continue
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
        if isinstance(e, BodyTooLarge):
            return self._abort(413, str(e))
        if isinstance(e, ETagConflict):
            return self._abort(412, "ETag 冲突：资源已被修改", {"ETag": e.current})
        if isinstance(e, LFError):
            msg = str(e)
            if "没有学科包" in msg or "题库里没有" in msg or "没有语块卡" in msg:
                return self._abort(404, msg)
            if "已存在" in msg:
                return self._abort(409, msg)
            return self._abort(422, msg)
        if isinstance(e, (KeyError, TypeError, ValueError)):
            return self._abort(400, f"{type(e).__name__}: {e}")
        return self._abort(500, f"{type(e).__name__}: {e}")

    # ---- GET
    def do_GET(self):
        path, query = self._route()
        try:
            if path in ("/", "/app.html"):
                return self._send(200, ui_html(), "text/html; charset=utf-8")
            if path in ("/workbench", "/workbench.html"):
                return self._send(200, (UI_DIR / "workbench.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/workbench.css":
                return self._send(200, (UI_DIR / "workbench.css").read_bytes(), "text/css; charset=utf-8")
            if path == "/workbench.js":
                return self._send(200, (UI_DIR / "workbench.js").read_bytes(),
                                  "application/javascript; charset=utf-8")
            if path == "/host-test":
                return self._send(200, HOST_TEST, "text/html; charset=utf-8")
            if path == "/health":
                return self._json(200, {"ok": True, "version": __version__})
            if path == "/favicon.ico":
                return self._send(204, b"")
            if path == "/api/events":
                return self._sse(query)
            if path == "/api/doctor":
                data = Data()
                pack = (query.get("pack") or [None])[0]
                return self._json(200, _ttl_cached(
                    ("doctor", str(data.root), pack), 5.0,
                    lambda: service.doctor_tool(data, pack), stale_ok=True))
            if path == "/api/overview":
                data = Data()
                force = (query.get("fresh") or ["0"])[0] in ("1", "true")
                return self._json(200, _ttl_cached(("overview", str(data.root)), 1.2,
                                                   lambda: overview(data), force=force, stale_ok=True))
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
            if path == "/api/events":
                return self._abort(405, "请使用 GET /api/events", {"Allow": "GET"})
            body = self._read_json(allow_list=(path == "/api/sessions"))
            data = Data()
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
            m = re.fullmatch(r"/api/packs/([^/]+)/chunks(?:/(review|grade))?", path)
            if m:
                pack = m.group(1)
                action = m.group(2)
                if action == "review":
                    return self._json(200, service.chunk_review(data, pack, count=int(body.get("count", 10))))
                if action == "grade":
                    return self._json(200, service.chunk_grade(
                        data, pack, str(body.get("chunk_id", "")), int(body.get("rating", 0)),
                        idempotency_key=body.get("idempotency_key")))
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
        if self._get_route(path):
            return self._abort(405, "方法不允许", {"Allow": "GET"})
        self._abort(404, "not found")

    def do_PATCH(self):
        self._abort(405, "方法不允许")

    def _get_route(self, path: str) -> bool:
        return bool(path in ("/", "/app.html", "/workbench", "/workbench.html", "/workbench.css",
                             "/workbench.js", "/host-test", "/health", "/api/events", "/api/overview",
                             "/api/briefing", "/api/sessions", "/api/doctor")
                    or re.fullmatch(r"/api/packs/[^/]+/(diagnostics|provenance|skills-ab|chunks|questions|tiers)",
                                    path))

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
            replay, truncated = events.read_since(root, last)
            if truncated:
                self.wfile.write(b"event: resync\ndata: {\"reason\":\"history_truncated\"}\n\n")
            for ev in replay:
                write_event(ev)
                last = max(last, int(ev["id"]))
            self.wfile.flush()
            path = events.events_path(root)
            fh = None
            offset = path.stat().st_size if path.exists() else 0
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
                        if idle % 75 == 0:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                time.sleep(0.2)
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
    url = f"http://127.0.0.1:{srv.server_address[1]}/workbench"
    print(f"LearnForge 网页工作台：{url}（Ctrl+C 退出）", flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()