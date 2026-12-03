# LearnForge v1.0 系统架构说明

## 1. 三层分离架构

LearnForge 坚持 **数据层 / 引擎层 / 宿主与技能层** 三层分离：

| 层级 | 目录/模块 | 职责与核心原则 |
|---|---|---|
| 数据层 | 本地数据仓库（`LF_DATA`） | 纯文本 YAML / JSONL / Markdown：`packs/`、`bank/`、`ledger/`、`holdout/`、`holdout_index/`、`learner/`、`exports/`。所有权完全归学习者，跨 AI 宿主无损迁移。 |
| 引擎层 | `src/learnforge/` | 纯离线 Python 引擎（核心运行依赖仅 `pyyaml>=6`，缺省时自动降级到纯标准库 `_yaml_fallback.py`）：确定性求解器、判分、同构查重与参数化出题、蓝图优化分配、Human Skill 效用与 DAG+FSRS 规划、NotebookLM 离线适配、IRT 标定与 BM25+/RRF 检索。 |
| 宿主与技能层 | `cli.py` / `mcp_server.py` / `web.py` / `ui/app.html` / `skills/` | 同一 `service.py` 工具集同时驱动 CLI（`lf`）、MCP 服务（`lf mcp`）与本地纯白网页（`lf serve`），保证三端状态与重启持久化完全一致。 |

## 2. 六学科确定性求解器体系（66 个已注册算子）

- `os`（操作系统）：`cpu_sched`、`page_replace`、`banker`、`check_banker_sequence`、`disk_sched`、`addr_translate`、`eat`、`page_table_levels`、`inode_max`、`inode_locate`、`bitmap`。
- `db`（数据库原理）：`closure`、`keys`、`keys_all`、`candidate_keys_proof`、`candidate_keys_all`、`min_cover`、`canonical_cover`、`equiv`、`normal_form`、`decompose_3nf`、`normalize_3nf`、`decompose_bcnf`、`normalize_bcnf`、`lossless`、`chase_proof`、`chase_lossless`、`serializable`、`recovery`、`run_sql`、`grade_sql` 及各类等价检查器。
- `cn`（计算机网络）：`subnet`、`vlsm_optimal`、`vlsm_validate`、`crc`、`sliding_window`、`routing`、`tcp_congestion`、`tcp_packet_des`、`tcp_rtt_estimate`。
- `co`（计算机组成原理）：`ieee754`、`booth`、`cache`、`pipeline`、`hamming`、`storage`。
- `compiler`（编译原理）：`regex_dfa`、`first_follow`、`ll1`、`lr_slr`、`dataflow_dag`。
- `ds`（数据结构与算法）：`avl`、`rbtree`、`btree`、`kmp`、`huffman`、`mst_aoe`、`shortest_flow`、`bellman_ford`、`floyd_warshall`、`dinic`、`sort_trace`。

## 3. Human Skill Engine 与 Google NotebookLM 可插拔离线适配

- **Human Skill Engine（`src/learnforge/human_skill.py`）**：
  - 支持 `lf init <pack> --name <名称> --domain <general|exam|growth>` 扩展至任意知识或技能领域。
  - 闭环：前人经验录入（`add_experience`）→ 证据筛选与版本化技能封装（`compile_skill`）→ 真实训练指标驱动 0~1 确定性效用分与状态演进（`record_skill_outcome`）→ 无损历史回滚（`rollback_skill`）→ 融合 FSRS-4.5 记忆保持率、知识点前置 DAG、未订正错因、高证据前人经验与有效技能的学习规划（`build_study_plan`）。
  - 严守“改方法不改尺子”：只读写学科包经验/技能文件与 `learner/teaching-notes.md`，绝不触碰 `holdout/` 或 `model.CAUSES`。
- **NotebookLM 适配层（`src/learnforge/notebooklm.py`）**：
  - 默认纯离线知识包模式（`export_notebook_bundle`）：导出知识地图、筛选前人经验、个人技能卡、教材目录与脱敏错因摘要（Markdown + `manifest.json`），严格零盲测读取、明文密钥自动脱敏。
  - 研读洞见回流（`import_notebook_insights`）：解析 JSON / JSONL / 结构化 Markdown，校验后去重写入 `experiences.jsonl`（默认 `dry_run=True`）。
  - 外部 CLI 状态检测（`notebooklm_status`）：`mode="cli"` 未安装或未登录时优雅回退至离线模式，不崩溃、不虚报云端同步。

## 4. 五条不可违反的安全与工程红线

1. **盲测卷强隔离**：`store._guard` 基于 `realpath` 与相对仓库根分量拦截 `..` 与符号链接绕过，且不误拦上级父目录含 `holdout` 的仓库；非授权路径零打开 `holdout/*.jsonl`。
2. **作答前零泄密**：CLI / MCP / Web 及 `lf holdout run` 均走 `_public` 剥离 `answer`、`explain`、`rubric`、`verify`、`check` 与 `hints` 正文。
3. **验算失败拒落盘**：所有入库路径（`ingest_questions`、`Data.add_question`、`service.add_question`、`generate_questions(save=True)`）落盘前强制确定性验算。
4. **密钥与 HTTP 边界**：`web.py` 仅从环境变量读取 API Key，明文配置字段被剥离忽略；畸形 JSON / 非法参数统一返回 HTTP 400 JSON 错误；`mcp_server.py` 支持 `LF_MCP_NO_WEB=1` / `LF_MCP_NO_LOG=1` 避免测试串库或污染宿主机目录。
5. **纯离线与向后兼容**：默认 `install_packs(root)` 仅安装 `["db", "os"]`（40 题），原有 14 个基线测试零修改全部通过，运行期零新增第三方依赖。
