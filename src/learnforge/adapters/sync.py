"""生成 DeepSeek Harness / Orca / OpenCode 的 MCP/ACP 接入配置片段。

只输出配置与命令，不读取或写入 API Key；宿主自行管理其认证。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HOSTS = {
    "deepseek-harness": {
        "transport": "mcp+acp",
        "mcp": {"name": "learnforge", "command": "lf", "args": ["mcp"], "env": {"LF_DATA": "<LF_DATA>"}},
        "acp": {"command": "lf", "args": ["acp"], "env": {"LF_DATA": "<LF_DATA>"}},
        "notes": "DeepSeek Harness Cordis：把 MCP 服务加入工具，文本宿主可用 ACP 流式通道。",
    },
    "orca": {
        "transport": "mcp",
        "mcp": {"name": "learnforge", "command": "lf", "args": ["mcp"], "env": {"LF_DATA": "<LF_DATA>"}},
        "notes": "Orca：添加本地 stdio MCP server；不复制学习数据到云端。",
    },
    "opencode": {
        "transport": "mcp",
        "mcp": {"name": "learnforge", "command": "lf", "args": ["mcp"], "env": {"LF_DATA": "<LF_DATA>"}},
        "notes": "OpenCode：在 mcp 配置中加入同一 stdio server；可与 Web 工作台同时读写 LF_DATA。",
    },
}


def build_config(host: str, *, lf_data: str = "<LF_DATA>") -> dict:
    if host not in HOSTS:
        raise ValueError(f"未知宿主 {host}；可选 {sorted(HOSTS)}")
    cfg = json.loads(json.dumps(HOSTS[host]))
    for section in ("mcp", "acp"):
        if section in cfg:
            cfg[section]["env"]["LF_DATA"] = lf_data
    return {"host": host, "config": cfg,
            "policy": "不 Fork 宿主；不写密钥；同一 LF_DATA 多宿主共享账本与交互状态。"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="learnforge-adapters")
    ap.add_argument("--host", choices=sorted(HOSTS) + ["all"], default="all")
    ap.add_argument("--lf-data", default="<LF_DATA>")
    ap.add_argument("--out", help="写出 JSON 文件；省略时打印到 stdout")
    a = ap.parse_args(argv)
    hosts = sorted(HOSTS) if a.host == "all" else [a.host]
    payload = {"hosts": {h: build_config(h, lf_data=a.lf_data) for h in hosts}}
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(a.out)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
