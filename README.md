# LearnForge v2.0.1

一个**本地优先、纯文本单一真相、数据与 AI 宿主分离**的终身学习与技能演进底座。

- `Python >= 3.11`；**核心运行依赖仅 `pyyaml>=6`**，缺省时经 `_yaml_fallback.py` 纯标准库降级。
- 同一核心引擎服务 **CLI（`lf`）**、**MCP（`lf mcp`）** 与 **本地网页（`lf serve`）**。
- 学习数据全部是本地 YAML / JSONL / Markdown；换任何 AI 宿主都不丢数据。

## 设计哲学：做减法、退居 AI 幕后、规则写进代码

AI 负责讲解、搜索与对话；引擎只专注四件事：

1. **代码级防幻觉与来源硬审计**：伪官方、商业软文、伪布尔核验、本地原文不一致都会被强制降级，并留下可审计原因。
2. **确定性验算、精准隔离沙箱与盲测标尺**：70 个验算器；Python AST+OS 双层沙箱、Shell 结构化管道沙箱；盲测卷只允许 `lf holdout` 显式授权读取。
3. **跨模型永久账本、语言语块卡与 FSRS 排期**：同一份 `attempts.jsonl` 服务所有宿主；语块卡按 FSRS-4.5 到期排期。
4. **基于真实账本的去偏体检与方法实证淘汰**：滚动底线、双向辛普森悖论、错因收敛、盲测校准、分层 A/B 与技能生命周期。

## v2.0 核心能力

### 1. 来源硬审计（`provenance.py`）

- 规范链接：剥离 `utm_*` / `spm` / `ref` / `fbclid`；同页不同追踪参数只计 1 个独立来源。
- 伪标 `official` 的商业域名/软文特征强制降级为 `anecdotal`；`verified_original=True` 必须同时满足合法 URL、≥12 有效字符原文摘录、合法 ISO-8601。
- 本地 `sources/...` / `packs/<pack>/sources/...` 原文空白归一化核验，成功写入 `content_sha256`。
- 硬封顶：`commercial`→`anecdotal`；`search_summary`/未核验→`low`；`personal_note`→最高 `medium`。
- `audit_pack_provenance` 输出独立来源计票、完整性评分与按知识点并列的反证冲突图谱（不做平滑）。

### 2. 去偏诊断与技能 A/B（`diagnostics.py`）

- `compute_trajectory`：滚动底线/中位/IQR、分知识点底线、蓝图权重+难度直接标准化、`fake_rise` / `fake_drop`、五态错因收敛、盲测校准告警（±15 分）。
- `evaluate_skills_from_ledger`：从真实账本反算正确率、7/14 天保持率、中位耗时与 0~1 综合效用；难度带×知识点分层 Bootstrap + Holm-Bonferroni，输出 `winner` / `inconclusive` 与 `keep/promote/needs_revision/deprecated`。
- `rubric_profile`：雅思口语 `FC/LR/GRA/P`、写作 `TR/CC/LR/GRA`、德语/自定义量表的滚动均值、底线、斜率与最弱维度建议。

### 3. 语言语块卡（`chunks.py`）

- 持久化校验 `packs/<pack>/chunks.jsonl`：德语 `article/plural/case_hint`、英语 `paraphrases/register/collocations`、`audio_ref` 时间戳。
- FSRS-4.5 到期排期与幂等评分；`chunk_to_cloze_question` 生成由 `lang.check_cloze` 确定性验算的语境挖空题（变音/`ß`/冠词+复数/同义替换）。
- `german` 包内置 8 张高质量语块卡种子（含本地原文来源 `packs/german/sources/chunks.md`）。

### 4. 实操沙箱（`sandbox.py`）

- Python：AST 白名单 + 模块代理（阻断 `collections.abc._sys` 等内省链）+ 空敏子进程 + `RLIMIT_CPU/FSIZE/AS` + RSS 看门狗 + 输出硬截断。
- Shell：`shlex` 结构化管道、零 `shell=True`、命令级选项白名单、绝对路径/`..`/`holdout` 拒绝。
- 注册 `sandbox.check_python` / `sandbox.check_shell`，接入 `grade` / `lf grade` / `service.grade_answer`。

### 5. 三端统一与零上下文交接

- 40 个共享工具：`lf_briefing`、`lf_log_session`、`lf_chunk_*`、`lf_diagnostics`、`lf_provenance_audit`、`lf_skill_ab`、`lf_sandbox_verify`、`lf_migrate`、`lf_repair_jsonl` 等。
- `lf_briefing` ≤300 字快照：目标倒计时、滚动底线与去偏提示、Top3 错因（硬缺口/执行）、技能 A/B、待复习语块、来源告警；零 holdout 明细。
- MCP 真实 stdio JSON-RPC 2.0：`initialize → tools/list → tools/call`；未知工具 `-32601`、缺参 `-32602`。
- REST + 跨进程 SSE：`/api/overview`、`/api/briefing`、`/api/packs/<p>/diagnostics|provenance|skills-ab|chunks|questions|tiers`、`/api/sessions`（`Idempotency-Key`）、`/api/sandbox/run`、`/api/events`（`Last-Event-ID` 补发）。
- 本地工作台 `/workbench`：体检看板 / 刷题·语块·沙箱 / 来源·A/B·导出，深/浅色 + 375px 移动端，零外部 CDN。

### 6. 事务存储与增量索引

- `fcntl.flock` + 线程锁、原子覆写、强 ETag、跨进程 `Idempotency-Key`、损坏 JSONL 隔离修复。
- `ledger/.v2_index.sqlite3` 纯标准库增量索引（size/mtime/偏移/指纹），截断/重写/损坏自动全量重建；派生缓存可随时删除并从纯文本重建。
- `lf migrate` 无损幂等迁移 v1.1 → v2.0；`lf repair-jsonl` 默认严格只读。

## v2.0.1 生产级硬化（Stage 8–12）

- **变异与模糊测试**：60 个确定性 AST/源码语义变异体最终 60/60 杀死（基线 58/60），1,250 组固定种子属性模糊测试覆盖存储/索引、来源上限、诊断/A-B 数学、FSRS/挖空与 Python/Shell 沙箱。
- **真实混沌与并发**：12 轮 `SIGKILL` 强杀写入进程，300 条 ACK 作答/48 条 ACK 语块/3 次分层更新零丢失；4 写进程 + 8 读线程 + 5 SSE 客户端混压，0 HTTP 5xx，总体 P95 26.6ms / P99 37.5ms。
- **真实浏览器封板**：Playwright 1.60 + Chromium 146 驱动独立 `lf serve`，四大业务流 + 浅/深色 × 1280×900/375×812 四组合；零溢出/重叠、键盘可达、`?`/Escape 弹层、XSS 不执行、CSP 与零外部请求。
- **离线分发**：仓库内标准库 wheel 构建器生成确定性 `learnforge-2.0.1-py3-none-any.whl`；干净 venv 中 `pip install --no-deps --no-index` 后完成 init-data → migrate → doctor → selftest → briefing → MCP 握手 → serve 烟测（无 PyYAML 时走标准库回退）。
- **双 YAML 终验**：PyYAML 与纯标准库回退两种模式下 681 项测试均通过（回退模式 1 项预期跳过），9 科 selftest/doctor 全绿。详见 `reports/v2_round2_hardening_audit.md`。

## 快速开始

```bash
# 1. 安装（可编辑模式）
pip install -e .

# 2. 初始化隔离数据仓库（9 套内置学科包）
LF_DATA=./my-learnforge-data lf init-data ./my-learnforge-data \
  --packs os,db,cn,co,compiler,ds,linux,dip,german

# 3. 迁移旧库（v1.1 → v2.0，幂等）
LF_DATA=./my-learnforge-data lf migrate --dry-run
LF_DATA=./my-learnforge-data lf migrate --backup

# 4. 自检（含 v2.0 不变量）与全量验算
LF_DATA=./my-learnforge-data lf selftest --json
LF_DATA=./my-learnforge-data lf verify

# 5. 零上下文简报 / 一次提交多题 / 语块复习 / 去偏体检
LF_DATA=./my-learnforge-data lf briefing --pack german --max-chars 300
LF_DATA=./my-learnforge-data lf log-session --file session.json --idempotency-key k1
LF_DATA=./my-learnforge-data lf chunk review german --count 10
LF_DATA=./my-learnforge-data lf diag german
LF_DATA=./my-learnforge-data lf audit-sources german
LF_DATA=./my-learnforge-data lf skill ab german

# 6. 启动本地工作台
LF_DATA=./my-learnforge-data lf serve --port 8765
# 浏览器打开 http://127.0.0.1:8765/workbench
```

## 常用命令（v2.0 增量）

| 命令 | 说明 |
|---|---|
| `lf briefing [--pack P] [--max-chars 300]` | ≤300 字零上下文交接简报 |
| `lf log-session --file S --idempotency-key K` | 批量判分记账；支持 `skill_id` / `rubric` / 固定错因词表 |
| `lf chunk add|list|review|grade` | 语言语块卡 CRUD、FSRS 排期与评分 |
| `lf diag P` | 去偏波动体检 + Rubric + 技能 A/B |
| `lf audit-sources P` | 来源硬审计与反证冲突图谱 |
| `lf skill ab P` | 分层 Bootstrap + Holm 校正技能 A/B |
| `lf sandbox python|shell` | 受限沙箱运行（JSON 参数文件或 stdin） |
| `lf migrate [--dry-run] [--backup]` | v1.1 → v2.0 无损幂等迁移 |
| `lf repair-jsonl PATH [--write]` | 损坏 JSONL 隔离修复；默认 dry-run 严格只读 |
| `lf serve` | REST + SSE + `/workbench` 本地工作台，仅绑定 `127.0.0.1` |

所有命令均支持 `--json`。CLI / MCP / REST 共用 `service.py` 的同一输入校验与输出契约。

## 六条不可违反的红线

1. **纯离线、零新增运行依赖、纯文本真相**：运行依赖仅 `pyyaml>=6`；派生索引仅标准库构建、可丢弃、可无损重建；前端 100% 本地。
2. **盲测强隔离**：除 `lf holdout` 外，任何修复、迁移、索引、诊断、语块、审计、沙箱、简报、MCP、REST/SSE、导出路径都零读取 `holdout/*.jsonl`。
3. **改方法不改尺子**：`model.CAUSES`、既有判分口径、`holdout/` 文件不可修改；`web.py` 禁止读取配置文件明文 `api_key`。
4. **克制产品边界**：不建云端账号、不内嵌大模型客户端、无打卡连胜、无推送催促、无游戏化徽章。
5. **向后兼容**：v1.1 的 544 项测试零修改全部通过；默认 `install_packs(root)` 仍只安装 `["db","os"]`。
6. **零泄露卫生**：源码 / 测试 / 报告不含宿主机绝对路径或明文密钥；有/无 `pyyaml` 双模式零 `ResourceWarning`。

## 测试与验收

```bash
# 全量测试（PyYAML 模式）
HOME=<isolated> LF_DATA=<tmp> PYTHONPATH=src python3.12 -B -W error::ResourceWarning \
  -m unittest discover -s tests -v

# 纯标准库回退模式：PYTHONPATH 前置一个 import 即抛 ImportError 的 yaml 影子模块
PYTHONPATH=<noyaml>:[src] python3.12 -B -m unittest discover -s tests -v

# 万级冷热双路径压测
PYTHONPATH=src python3.12 -B -m unittest tests.test_stage7_perf -v
```

当前验收：**681 项测试全绿**（PyYAML 模式；回退模式 680 通过 + 1 项预期跳过）；`lf selftest --json` 与 `lf doctor --json` 在双模式下 9 科全部通过；万级数据 Warm P95 < 50ms、Cold / Cold+Delta P95 < 100ms。详见 `reports/stage_gates.json`、`reports/perf_stage7.json`、`reports/v2_final_audit.md`、`reports/v2_round2_hardening_audit.md`。

## 文档索引

- AI 原生产品理念与架构决议：[docs/AI_NATIVE_ARCHITECTURE_RESOLUTION.md](docs/AI_NATIVE_ARCHITECTURE_RESOLUTION.md)
- 契约冻结：[docs/V2_CONTRACTS.md](docs/V2_CONTRACTS.md)
- 架构总览：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 算法与公式规格：[docs/ALGORITHM_SPEC.md](docs/ALGORITHM_SPEC.md)
- 出题、去重与蓝图规格：[docs/GENERATION_SPEC.md](docs/GENERATION_SPEC.md)
- 缺陷审计与修复清单：[docs/CHANGELOG_AUDIT.md](docs/CHANGELOG_AUDIT.md)
- 历史设计决定：[docs/decisions.md](docs/decisions.md)