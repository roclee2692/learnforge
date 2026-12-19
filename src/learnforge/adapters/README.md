# 外部 Harness 适配清单（可选，不绑定）

LearnForge 不 Fork 任何 Agent Harness。所有宿主共用同一个 `LF_DATA`、同一套 MCP 工具、
确定性判分与 GenUI 组件协议。

| 宿主 | 接入 | 方式 | 验证状态 |
|---|---|---|---|
| DeepSeek Harness | MCP + ACP | 加入 stdio MCP server；ACP 走 `lf acp` | 本地契约验证，未安装真实 Harness |
| Orca | MCP | stdio MCP server | 本地契约验证，未安装真实 Harness |
| OpenCode | MCP | stdio MCP server | 本地契约验证，未安装真实 Harness |
| Claude Desktop / Code | MCP | 既有 40+ 工具，另加 v3 工具 | 既有基线已验证（v2） |
| 纯文字聊天宿主 | 免费 AI 复制/导入 | 前端提示词 + JSON 导入 | 已验证 |
| Web 工作台 | REST/SSE | `/studio`，无 Node 运行 | 已验证 |

生成配置：

```bash
PYTHONPATH=src python3.12 -m learnforge.adapters.sync --host deepseek-harness --lf-data /path/to/data
```

输出不含密钥；API Key 只由宿主环境变量或既有 `lf` 配置管理。
