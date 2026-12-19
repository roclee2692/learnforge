"""MCP 服务（stdio）。宿主（Claude 桌面版、Claude Code、Codex、DeepSeek Harness……）启动 `lf mcp` 拉起它。

只用标准库实现 JSON-RPC：initialize / tools/list / tools/call / resources/list / resources/read / ping。
支持 MCP Apps 扩展（io.modelcontextprotocol/ui，规范 2026-01-26）的宿主会把带 _meta.ui.resourceUri 的
工具结果渲染成交互界面；不支持的宿主只看到 content 里的文字，功能不受影响。
设置环境变量 LF_MCP_NO_WEB=1 可在测试或无界面环境禁用后台自动拉起 lf serve，避免串库或残留孤儿进程。
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from importlib import resources
from pathlib import Path

from . import __version__, service
from .store import Data, LFError

MIME = "text/html;profile=mcp-app"


class RpcError(Exception):
    """JSON-RPC 2.0 错误：未知工具 -32601、参数缺失/非法 -32602。"""

    def __init__(self, code: int, message: str, data=None):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(message)
UI_EXT = "io.modelcontextprotocol/ui"
INSTRUCTIONS = (
    "任意领域用 lf_goal_start 建目标，lf_goal_resume 续学，lf_goal_observe 记录本人观察。LearnForge 学习引擎。出题用 lf_quiz / lf_practice / lf_gen（界面里作答，答案绝不在交卷前下发），"
    "复习建议和进度用 lf_dashboard，通用领域规划与前人经验用 lf_study_plan / lf_skill_*，"
    "多源研读导出用 lf_notebooklm_export。判分只能用 lf_submit，不要自己判；"
    "答错要用 lf_tag_error 记错因（固定词表）。讲题前先调 lf_explain_context，计算过程以验算器为准。"
    "严禁读取 holdout/ 目录。"
)


def _log_path() -> Path | None:
    if os.environ.get("LF_MCP_NO_LOG", "").strip().lower() in ("1", "true", "yes"):
        return None
    env = os.environ.get("LF_MCP_LOG")
    if env:
        return Path(env)
    return Path.home() / ".config" / "learnforge" / "mcp.log"


def log(event: str, **kw):
    """排查宿主行为用：记录宿主发来的每个请求（方法名、工具名、客户端能力），不记录作答内容。"""
    p = _log_path()
    if p is None:
        return
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "pid": os.getpid(), "event": event, **kw},
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


def ui_html() -> str:
    return resources.files("learnforge").joinpath("ui/app.html").read_text(encoding="utf-8")


def ui_uri() -> str:
    """题卡地址带内容版本号：界面一改，地址就变，宿主不会继续用缓存里的旧界面。"""
    import hashlib
    return f"ui://learnforge/app-{hashlib.sha1(ui_html().encode()).hexdigest()[:8]}.html"


def _web_disabled() -> bool:
    for k in ("LF_MCP_NO_WEB", "LF_HEADLESS", "LF_NO_AUTO_WEB"):
        if os.environ.get(k, "").strip().lower() in ("1", "true", "yes"):
            return True
    return False


def matching_web(port):
    from http.client import HTTPConnection, HTTPException
    from .journeys import identity
    conn = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/api/workspace")
        res = conn.getresponse()
        if res.status == 200 and json.loads(res.read(4096)) == identity(Data()):
            return f"http://127.0.0.1:{port}"
    except (ValueError, HTTPException, OSError, LFError):
        pass
    finally:
        conn.close()
    return None


def ensure_web() -> str | None:
    """看不到题卡的通道（只回传文字）也要能做题：确保本机网页版在跑，返回它的地址。

    在测试/无界面环境（LF_MCP_NO_WEB=1）不自动拉起后台进程，避免跨 LF_DATA 串库或残留孤儿进程。
    """
    if _web_disabled():
        return None
    import socket
    import subprocess
    port = int(os.environ.get("LF_WEB_PORT", "8765"))
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return matching_web(port)
    except OSError:
        pass
    try:
        subprocess.Popen([sys.executable, "-m", "learnforge.cli", "serve", "--port", str(port)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        for _ in range(20):
            time.sleep(0.1)
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    log("web_started", port=port)
                    return matching_web(port)
            except OSError:
                continue
    except OSError as e:
        log("web_failed", error=str(e))
    return None


def web_link(name: str, data: dict) -> str | None:
    base = ensure_web()
    if not base:
        return None
    if data.get("view") == "quiz" and data.get("questions"):
        ids = [q["id"] for q in data["questions"] if q.get("id")]
        if ids:
            return f"{base}/?view=quiz&ids={','.join(ids)}"
    return f"{base}/?view=dashboard"


class Server:
    def __init__(self, data: Data | None = None, auto_web: bool | None = None):
        self.client_ui = False
        self.v3 = False
        self._data = data
        self._auto_web = auto_web

    def tools(self) -> list:
        out = []
        tools = list(service.TOOLS) + (list(service.V3_TOOLS) if self.v3 else [])
        for t in tools:
            meta = {}
            if t.get("ui"):
                meta = {"ui": {"resourceUri": ui_uri()}, "ui/resourceUri": ui_uri()}
            if t.get("visibility"):
                meta.setdefault("ui", {})["visibility"] = t["visibility"]
            item = {"name": t["name"], "description": t["description"], "inputSchema": t["schema"]}
            if meta:
                item["_meta"] = meta
            out.append(item)
        return out

    def handle(self, msg: dict):
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            log("initialize", client=params.get("clientInfo"), protocol=params.get("protocolVersion"),
                capabilities=params.get("capabilities"))
        elif method == "tools/call":
            log("tools/call", tool=params.get("name"))
        elif method != "ping":
            log(method, uri=params.get("uri"))
        if method == "initialize":
            caps = params.get("capabilities") or {}
            self.client_ui = UI_EXT in (caps.get("extensions") or {})
            ext = caps.get("extensions") or {}
            self.v3 = bool(caps.get("learnforge_v3") or caps.get("io.learnforge/v3") or "io.learnforge/v3" in ext)
            return {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                    "capabilities": {"tools": {}, "resources": {}, "extensions": {UI_EXT: {}}},
                    "serverInfo": {"name": "learnforge", "version": __version__},
                    "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self.tools()}
        if method == "resources/list":
            return {"resources": [{"uri": ui_uri(), "name": "LearnForge 界面",
                                   "description": "题卡、判分结果、复习面板、蓝图出题与技能进化", "mimeType": MIME}]}
        if method == "resources/read":
            uri = params.get("uri") or ""
            if not uri.startswith("ui://learnforge/app"):
                raise LFError(f"没有资源 {uri}")
            return {"contents": [{"uri": uri, "mimeType": MIME, "text": ui_html(),
                                  "_meta": {"ui": {"prefersBorder": True}}}]}
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments")
            if not isinstance(name, str) or not name.strip():
                raise RpcError(-32602, "tools/call 缺少字符串参数 name")
            if args is None:
                args = {}
            if not isinstance(args, dict):
                raise RpcError(-32602, "arguments 必须是 JSON 对象")
            tool = next((t for t in service.all_tools() if t["name"] == name), None)
            if tool is None:
                raise RpcError(-32601, f"未知工具：{name}")
            if tool in service.V3_TOOLS and not self.v3:
                raise RpcError(-32601, f"v3 工具需要客户端声明 io.learnforge/v3 扩展：{name}")
            required = (tool.get("schema") or {}).get("required") or []
            missing = [k for k in required if k not in args]
            if missing:
                raise RpcError(-32602, f"缺少必需参数：{', '.join(missing)}", {"missing": missing})
            try:
                r = service.call(name, args, self._data or Data())
            except TypeError as e:
                raise RpcError(-32602, f"参数类型/数量不匹配：{e}") from e
            except (LFError, KeyError, ValueError) as e:
                return {"content": [{"type": "text", "text": f"出错：{e}"}], "isError": True}
            text = r["text"]
            allow_web = (not _web_disabled()) if self._auto_web is None else self._auto_web
            if allow_web and name in ("lf_goal_start", "lf_goal_resume", "lf_goal_observe") and r["data"].get("id"):
                base = ensure_web()
                if base:
                    text += f"\n打开学习目标 {base}/studio?goal={r['data']['id']}"
            if allow_web and params["name"] in ("lf_quiz", "lf_practice", "lf_dashboard"):
                link = web_link(params["name"], r["data"])
                if link:
                    text += (f"\n\n如果用户的对话里没有出现可点的题卡，把这个链接原样发给用户，在浏览器里作答，"
                             f"交卷后同样自动判分记账：{link}")
            return {"content": [{"type": "text", "text": text}],
                    "structuredContent": json.loads(json.dumps(r["data"], ensure_ascii=False, default=str))}
        raise NotImplementedError(method)


MAX_LINE_BYTES = 1024 * 1024


def _err(mid, code, message, data=None):
    e = {"code": code, "message": message}
    if data is not None:
        e["data"] = data
    return {"jsonrpc": "2.0", "id": mid, "error": e}


def main():
    srv = Server()
    for line in sys.stdin:
        if not line.strip():
            continue
        if len(line.encode("utf-8")) > MAX_LINE_BYTES:
            resp = _err(None, -32600, "请求行超过 1MB 上限")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            resp = _err(None, -32700, f"Parse error: {e}")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(msg, dict):
            resp = _err(None, -32600, "Invalid Request：必须是 JSON 对象")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        mid = msg.get("id")
        if mid is not None and not isinstance(mid, (int, str)):
            resp = _err(None, -32600, "Invalid Request：id 必须是整数、字符串或 null")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if msg.get("jsonrpc") != "2.0":
            resp = _err(mid, -32600, "Invalid Request：jsonrpc 必须为 \"2.0\"")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(msg.get("method"), str) or not msg["method"].strip():
            resp = _err(mid, -32600, "Invalid Request：method 必须是非空字符串")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if "params" in msg and not isinstance(msg["params"], dict):
            resp = _err(mid, -32602, "Invalid params：params 必须是对象")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if "id" not in msg:  # 通知（notifications/initialized 等）不用回复
            log("notification", method=msg.get("method"))
            continue
        try:
            resp = {"jsonrpc": "2.0", "id": mid, "result": srv.handle(msg)}
        except RpcError as e:
            err = {"code": e.code, "message": e.message}
            if e.data is not None:
                err["data"] = e.data
            resp = {"jsonrpc": "2.0", "id": mid, "error": err}
        except NotImplementedError as e:
            resp = _err(mid, -32601, f"未实现：{e}")
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            resp = _err(mid, -32000, str(e))
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
