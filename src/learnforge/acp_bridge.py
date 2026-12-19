"""ACP（Agent Client Protocol）本地桥接（Stage 10）。

标准 JSON-RPC 2.0；stdio 为默认传输，也提供本地回环 HTTP POST /acp。
不 Fork 外部 Harness：只把一个可注入的 LearnForge MCP Server 配置、会话、工具调用与
权限事件暴露给 DeepSeek Harness / Orca / OpenCode 等宿主客户端。
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, events, service, teaching_scripts, ui_bridge
from .store import Data, LFError, append_jsonl, stamp

PROTOCOL_VERSION = "1.0"


def _mcp_config(data: Data | None) -> dict:
    return {
        "name": "learnforge",
        "transport": "stdio",
        "command": sys.executable,
        "args": ["-m", "learnforge.cli", "mcp"],
        "env": {"LF_DATA": str(data.root)} if data is not None else {},
        "tools": [t["name"] for t in service.all_tools()],
    }


class AcpServer:
    def __init__(self, data: Data | None = None):
        # HTTP initialize/capability discovery must not read a personal config.
        # Repository-bound operations resolve LF_DATA lazily and return a domain error.
        self.data = data
        self.sessions: dict[str, dict] = {}

    def _require_data(self) -> Data:
        if self.data is None:
            self.data = Data()
        return self.data

    def _err(self, mid, code: int, message: str, data=None):
        e = {"code": code, "message": message}
        if data is not None:
            e["data"] = data
        return {"jsonrpc": "2.0", "id": mid, "error": e}

    def _ok(self, mid, result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def _notif(self, method: str, params: dict):
        return {"jsonrpc": "2.0", "method": method, "params": params}

    def _session(self, sid: str) -> dict:
        if not isinstance(sid, str) or sid not in self.sessions:
            raise LFError("未知 ACP 会话")
        return self.sessions[sid]

    def handle(self, msg: dict) -> list[dict]:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return [self._err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")]
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return [self._err(mid, -32602, "params 必须是对象")]
        try:
            if method == "initialize":
                return [self._ok(mid, {
                    "protocolVersion": PROTOCOL_VERSION,
                    "serverInfo": {"name": "learnforge-acp", "version": __version__},
                    "capabilities": {"sessions": True, "streaming": True, "tools": True,
                                     "permissions": True, "mcpServers": True},
                    "mcpServers": {"learnforge": _mcp_config(self.data)},
                    "instructions": "会话与 Web 工作台共享 LF_DATA；判分只走工具；严禁 holdout。",
                })]
            if method in ("session/new", "session/start"):
                pack = str(params.get("pack") or "os")
                self._require_data().pack(pack)
                sid = str(params.get("session_id") or f"acp-{len(self.sessions) + 1:04d}")
                self.sessions[sid] = {"id": sid, "pack": pack, "messages": [], "created": stamp()}
                return [self._ok(mid, {"sessionId": sid, "pack": pack,
                                       "mcpServers": {"learnforge": _mcp_config(self._require_data())}})]
            if method in ("session/prompt", "session/message"):
                sid = str(params.get("sessionId") or params.get("session_id") or "")
                sess = self._session(sid)
                text = str(params.get("text") or params.get("prompt") or "").strip()
                if not text:
                    raise LFError("prompt 不能为空")
                scenario = params.get("scenario")
                pack = str(params.get("pack") or sess["pack"])
                script = teaching_scripts.build_script(self._require_data(), pack, scenario,
                                                       task_type=str(params.get("task_type") or "final_exam"),
                                                       preferences=params.get("preferences"))
                turn = script["turns"][0]
                pub = ui_bridge.publish_component(self._require_data(), sid, {"version": "1.0", "components": turn["components"]}, pack=pack)
                sess["messages"].append({"role": "user", "text": text})
                sess["messages"].append({"role": "agent", "text": turn["goal"]})
                result = {
                    "sessionId": sid, "message": {"role": "agent", "content": turn["goal"]},
                    "components": pub["components"], "eventId": pub["event_id"],
                    "script": {"scenario": script["scenario"], "turn": 1, "turnCount": script["turn_count"]},
                    "humanSkill": script["human_skill"], "stopReason": "end_turn",
                }
                notes = [
                    self._notif("session/update", {"sessionId": sid, "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": turn["goal"]}}}),
                    self._notif("session/update", {"sessionId": sid, "update": {
                        "sessionUpdate": "ui_component", "eventId": pub["event_id"],
                        "components": pub["components"]}}),
                ]
                return notes + [self._ok(mid, result)]
            if method == "session/cancel":
                sid = str(params.get("sessionId") or params.get("session_id") or "")
                self._session(sid)
                return [self._ok(mid, {"cancelled": True, "sessionId": sid})]
            if method == "session/next":
                sid = str(params.get("sessionId") or "")
                sess = self._session(sid)
                script = teaching_scripts.build_script(self._require_data(), sess["pack"], params.get("scenario"),
                                                       task_type=str(params.get("task_type") or "final_exam"))
                turn = teaching_scripts.next_turn(script, int(params.get("index") or 1))
                pub = ui_bridge.publish_component(self._require_data(), sid, {"version": "1.0", "components": turn["components"]}, pack=sess["pack"])
                return [self._ok(mid, {"sessionId": sid, "turn": turn, "eventId": pub["event_id"],
                                       "script": {"scenario": script["scenario"], "turn": turn["index"]}})]
            if method == "session/action":
                sid = str(params.get("sessionId") or params.get("session_id") or "")
                self._session(sid)
                r = ui_bridge.submit_action(self._require_data(), sid, params.get("action") or {},
                                            idempotency_key=params.get("idempotency_key"))
                return [self._ok(mid, r)]
            if method == "session/state":
                sid = str(params.get("sessionId") or params.get("session_id") or "")
                self._session(sid)
                return [self._ok(mid, ui_bridge.session_state(self._require_data(), sid))]
            if method == "permission/respond":
                rec = {"t": stamp(), "request_id": params.get("requestId"),
                       "approved": bool(params.get("approved")), "scope": str(params.get("scope") or "")[:200]}
                append_jsonl(self._require_data().p("ledger", "acp_permissions.jsonl"), rec)
                return [self._ok(mid, {"recorded": True, "approved": rec["approved"]})]
            if method == "tools/list":
                return [self._ok(mid, {"tools": [t["name"] for t in service.all_tools()]})]
            if method == "tools/call":
                name = params.get("name")
                args = params.get("arguments") or {}
                if not isinstance(name, str) or not isinstance(args, dict):
                    raise LFError("tools/call 需要 name 与 arguments")
                if not any(t["name"] == name for t in service.all_tools()):
                    return [self._err(mid, -32601, f"未知工具：{name}")]
                r = service.call(name, args, self._require_data())
                return [self._ok(mid, {"name": name, "result": r["data"], "text": r["text"]})]
            if method == "ping":
                return [self._ok(mid, {"ok": True})]
            if mid is None:
                return []
            return [self._err(mid, -32601, f"未知 ACP 方法：{method}")]
        except LFError as e:
            return [self._err(mid, -32602, str(e))]
        except (KeyError, ValueError, TypeError) as e:
            return [self._err(mid, -32602, f"参数错误：{type(e).__name__}: {e}")]
        except Exception as e:  # noqa: BLE001 - ACP 进程不能因单条请求崩溃
            return [self._err(mid, -32603, f"内部错误：{type(e).__name__}: {e}")]


def main() -> None:
    srv = AcpServer()
    for line in sys.stdin:
        if not line.strip():
            continue
        if len(line.encode("utf-8")) > 1024 * 1024:
            out = [srv._err(None, -32600, "请求行超过 1MB")]
        else:
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as e:
                out = [srv._err(None, -32700, f"Parse error: {e}")]
            else:
                out = srv.handle(msg)
        for obj in out:
            sys.stdout.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
        sys.stdout.flush()


class _HttpHandler(BaseHTTPRequestHandler):
    server_version = "LearnForgeACP/1.0"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.rstrip("/") == "/health":
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.split("?")[0].rstrip("/") != "/acp/events":
            self.send_error(404)
            return
        try:
            last = int(self.headers.get("Last-Event-ID") or 0)
        except ValueError:
            last = 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if self.server.acp.data is None:
            self.wfile.write(b": repository-unbound; initialize a local repository before event replay\n\n")
            self.wfile.flush()
            return
        try:
            replay, _ = events.read_since(self.server.acp.data.root, last)
            for ev in replay:
                self.wfile.write(("id: %s\nevent: %s\ndata: %s\n\n" % (
                    ev["id"], ev.get("event", "message"),
                    json.dumps(ev.get("data") or {}, ensure_ascii=False))).encode())
            self.wfile.flush()
            for _ in range(150):
                time.sleep(0.2)
                more, _ = events.read_since(self.server.acp.data.root, last)
                for ev in more:
                    last = max(last, int(ev["id"]))
                    self.wfile.write(("id: %s\nevent: %s\ndata: %s\n\n" % (
                        ev["id"], ev.get("event", "message"),
                        json.dumps(ev.get("data") or {}, ensure_ascii=False))).encode())
                if more:
                    self.wfile.flush()
                else:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_POST(self):
        if self.path.rstrip("/") not in ("/acp", "/"):
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > 1024 * 1024:
                self.send_error(413)
                return
            msg = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            out = self.server.acp.handle(msg)
            body = json.dumps(out[0] if len(out) == 1 else out, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as e:  # noqa: BLE001
            body = json.dumps({"jsonrpc": "2.0", "id": None,
                               "error": {"code": -32700, "message": f"Parse error: {e}"}}, ensure_ascii=False).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


def serve_http(port: int = 8767):
    srv = ThreadingHTTPServer(("127.0.0.1", port), _HttpHandler)
    srv.acp = AcpServer()  # type: ignore[attr-defined]
    print(f"LearnForge ACP HTTP：http://127.0.0.1:{port}/acp（仅本机）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
