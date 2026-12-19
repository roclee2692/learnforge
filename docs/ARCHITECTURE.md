# LearnForge v2.0 系统架构说明

## 1. 三层分离与单一真相

| 层级 | 目录/模块 | 职责与原则 |
|---|---|---|
| 数据层 | 本地数据仓库（`LF_DATA`） | 纯文本 YAML / JSONL / Markdown：`packs/`、`bank/`、`ledger/`、`holdout/`、`holdout_index/`、`learner/`、`exports/`。派生索引与缓存可随时删除，并从纯文本无损重建。 |
| 引擎层 | `src/learnforge/` | 纯离线 Python 引擎（运行依赖仅 `pyyaml>=6`，缺省自动降级到 `_yaml_fallback.py`）：验算、判分、排期、诊断、审计、沙箱、事务存储与协议服务。 |
| 宿主与技能层 | `cli.py` / `mcp_server.py` / `web.py` / `ui/` / `skills/` | 同一 `service.py` 工具集驱动 CLI（`lf`）、MCP（`lf mcp`）、本地 REST/SSE 与 `/workbench`；换宿主不丢数据。 |

派生文件全部位于 `ledger/.v2_*`：

- `.v2_index.sqlite3`：增量索引（源文件 size/mtime/偏移/头尾指纹、JSONL 记录、作答紧凑投影）。
- `.v2_meta.json`：pack / concept_map 解析缓存（按 YAML size/mtime 失效）。
- `.v2_bank.json`：题库解析缓存（按 bank/*.jsonl 签名失效）。
- `.schema.json`：迁移 schema 版本。

## 2. v2.0 模块地图

| 模块 | 职责 |
|---|---|
| `store.py` | `fcntl.flock` + 线程锁、原子覆写（临时文件+fsync+replace）、强 ETag、跨进程 `Idempotency-Key`、`repair_jsonl` 隔离修复、pack/map/bank 文件签名热缓存。 |
| `index_store.py` | 纯标准库 SQLite 增量索引；截断/重写/损坏自动全量重建；`attempt_fields` 紧凑投影与按 pack 前缀过滤；严禁索引 `holdout/` 原文。 |
| `migrate.py` | v1.1→v2.0 幂等迁移：写 schema 版本、补齐经验审计字段、初始化索引；零 holdout 读取。 |
| `provenance.py` | 来源硬审计、规范链接、商业/软文强制降级、伪布尔核验、本地原文 SHA-256、完整性评分与反证冲突图谱。 |
| `diagnostics.py` | 波动体检、滚动底线、双向辛普森悖论、错因收敛、盲测校准、多维 Rubric、分层 Bootstrap 技能 A/B。 |
| `chunks.py` | 语块卡校验、FSRS-4.5 排期、幂等评分、语境挖空题生成。 |
| `sandbox.py` | Python AST+OS 双层沙箱、Shell 结构化管道沙箱；注册 `sandbox.check_python` / `sandbox.check_shell`。 |
| `events.py` | 跨进程事件日志与环缓冲；只发布类型与相对路径，不含题目/答案/摘录。 |
| `service.py` | 39 个三端共享工具与统一 `{"text","data"}` 返回契约。 |
| `mcp_server.py` | 真实 stdio JSON-RPC 2.0；`-32601` / `-32602` 错误码；`LF_MCP_NO_WEB=1` / `LF_MCP_NO_LOG=1` 隔离。 |
| `web.py` | 127.0.0.1 REST、ETag/If-Match、Idempotency-Key、统一错误码与安全头、跨进程 SSE。 |
| `ui/workbench.{html,css,js}` | 三工作区本地工作台；零外部 CDN、零 `innerHTML`、SSE 热更新、深/浅色与移动端。 |

## 3. 事务存储与索引

### 3.1 并发写

- 每个目标文件配套隐藏锁文件 `.<name>.lock`；同进程先用 `threading.RLock`，跨进程再用 `fcntl.flock`。
- 追加：持锁 `write + flush + fsync`，单行完整落盘；读取在锁文件存在时使用共享锁，且支持可重入读。
- 原子覆写：同目录临时文件 → fsync → `os.replace` → 目录 fsync；读者只看到旧文件或新文件。
- 幂等：可选 `idempotency_key`，锁内维护 `.<name>.idem.json` 索引；索引缺失或文件大小变化时从 JSONL 重扫恢复，崩溃后不重复落账。
- 乐观锁：`etag = "sha256:<hex>"`；`write_with_etag` 在锁内比较并写入，冲突抛 `ETagConflict`（REST 映射 412）。

### 3.2 JSONL 修复

`repair_jsonl(path, dry_run=True)` 识别 UTF-8 BOM、NUL、截断 UTF-8、尾部半行、非法 JSON、非字典行；合法行逐字保留，坏行写入 `ledger/quarantine/*.quarantine.jsonl`。`dry_run=True` 不建目录、不建锁、不写盘。

### 3.3 增量索引

- 每个候选 JSONL 记录 `size / mtime_ns / indexed_bytes / 头尾 4KiB 指纹 / line_count`。
- 文件增长：只读新增完整行（O(Δ)）；截断、等长重写、指纹变化、索引损坏：自动全量重建。
- 只索引 `bank/*.jsonl`、`ledger/{attempts,errors,holdout,sessions,chunks,chunk_reviews}.jsonl`、`packs/*/{chunks,experiences}.jsonl`；**绝不索引 `holdout/*.jsonl`**。
- `attempt_fields` 表保存作答关键字段，诊断热路径无需解析 10k 条 JSON；`q LIKE '<pack>-%'` 做 pack 过滤。

## 4. 来源硬审计

```
raw_url ──剥离 utm_*/spm/ref/fbclid──▶ canonical_url + canonical_domain
   │
   ├─ 商业域名 / 软文特征 ──▶ source_type=commercial（域名）或 evidence=anecdotal
   ├─ verified_original=True 且非 personal_note
   │     ├─ raw_url 必须合法（http(s) 或 sources/ 相对路径）
   │     ├─ verbatim_quote 有效字符 ≥ 12
   │     ├─ retrieved_at 合法 ISO-8601
   │     └─ 本地原文：空白归一化包含校验 + content_sha256
   └─ 硬封顶：commercial→anecdotal；search_summary/未核验→low；personal_note→≤medium
```

降级写入 `downgraded / original_evidence_level / downgrade_reason(s)`。`audit_pack_provenance` 按 canonical_url 去重计票，输出 `unique_sources / by_source_type / unverified_count / downgraded_entries / commercial_count / with_counter_evidence / integrity_score / conflict_groups`；冲突按知识点并列支持、反证与适用前提，不做平滑。

## 5. 去偏诊断与 A/B

### 5.1 `compute_trajectory`

- 按日期聚合得分率，计算窗口 `rolling_floor / rolling_median / rolling_iqr / band_spread` 与分知识点 `topic_floors`。
- 蓝图直接标准化：`adjusted = Σ w_c·clip(p_c + 0.25·(d̄−d_c),0,1) / Σ w_c`。
- 前后半程比较原始与标准化变化：
  - 原始升、标准化涨幅显著收窄且难度下降 → `fake_rise`（刷简单熟题虚高）；
  - 原始降、标准化未同步下降且难度上升 → `fake_drop`（改刷难题被题材结构掩盖）。
- 错因收敛：按日计算硬缺口（concept/confusion/procedure）与执行失误（reading/calc/time/format）斜率，输出五态。
- 校准：日常预测分与 `ledger/holdout.jsonl` 汇总实得分比较，差值 >15 报警虚高、<−15 提示低估。

### 5.2 `evaluate_skills_from_ledger`

- 从 `attempts.jsonl` 按 `skill_id` 反算正确率、7/14 天保持率（经验延迟样本优先，FSRS-4.5 预测兜底）、中位耗时与 0~1 综合效用。
- 分层：难度带（<0.34 / <0.67 / ≥0.67）× 知识点；固定 seed 确定性 Bootstrap（小层精确枚举非参数分布，大层正态近似）。
- 门禁：技能/基线各 ≥12 次、时间跨度 ≥7 天；Holm-Bonferroni 多重校正；CI 跨 0 或样本不足 → `inconclusive`。
- 生命周期：`keep / promote / needs_revision / deprecated / inconclusive`。

## 6. 语言语块卡

`packs/<pack>/chunks.jsonl` 持久化校验；`ledger/chunk_reviews.jsonl` 为事件流，FSRS 状态由事件回放得到：

- 新卡即时到期；评分 1~4 后 `interval = round(stability)` 天到期；难度降序排序。
- `grade_chunk_review(..., idempotency_key=...)` 跨进程幂等。
- `chunk_to_cloze_question`：句中以 `____` 挖空，`answer` 与 `check` 由 `lang.check_cloze` 验算；德语支持 `ä↔ae / ö↔oe / ü↔ue / ß↔ss`、冠词与复数；英语接受同义改写。

## 7. 实操沙箱

### 7.1 Python

1. AST 白名单：仅 11 个模块；拦截非白名单导入、危险内建、双下划线属性链、`str.format`、f-string、class/async/with/global/nonlocal/del。
2. 运行器：`python -I -S -B`、空敏 env、临时 cwd、独立进程组；`RLIMIT_CPU/FSIZE/AS`，`/proc/<pid>/status` RSS 看门狗。
3. 模块代理：只暴露公开的非模块属性，阻断 `collections.abc._sys` 等内省链；安全 builtins 由受控 `__import__` 支撑。
4. 结果：`correct/ok/passed_cases/total_cases/results/stdout/stderr/duration_ms/blocked_reason/error`；stdout/stderr 硬截断。

### 7.2 Shell

- `shlex` 结构化分词与管道装配，零 `shell=True`。
- 命令白名单：grep/sort/uniq/cut/tr/head/tail/wc/cat/nl/paste/comm/rev/fold/diff；命令级短/长选项白名单与参数消费。
- 拒绝：sed/awk/find/xargs/python/sh、`sort -o`、`grep -f`、`--files-from`、重定向、`; && ||`、子 shell、反引号、`$()`、绝对路径、`..`、`holdout`、符号链接逃逸。
- fixture 路径校验与总大小上限；临时只读目录。

## 8. 三端协议

- 共享工具返回 `{"text": str, "data": object}`。
- MCP stdio：`initialize / tools/list / tools/call / resources/list / resources/read / ping`；通知不回复；EOF 干净退出。
- REST：统一错误码与安全头；强 ETag + `If-None-Match` 304；`PUT tiers` 必须 `If-Match`，冲突 412 回传最新 ETag；`POST /api/sessions` 支持 `Idempotency-Key`。
- SSE：事件源 `ledger/events.jsonl`；`id/event/data` 帧；`Last-Event-ID` 环缓冲补发；主动 `select + MSG_PEEK` 探测断连，立即回收线程/FD。

## 9. 性能

万级数据（10,000 作答 / 2,000 题 / 500 语块 / 300 来源）实测（详见 `reports/perf_stage7.json`）：

| 路径 | Warm P95 | Cold P95 | Cold+Delta P95 |
|---|---:|---:|---:|
| `/api/overview` | 19.4ms | 60.5ms | 74.8ms |
| `/api/packs/german/diagnostics` | 3.2ms | 79.0ms | 83.1ms |
| `/api/packs/german/questions` | 1.9ms | 13.4ms | 17.4ms |
| `compute_trajectory` | 0.4ms | 29.5ms | 31.7ms |
| `evaluate_skills_from_ledger` | 0.6ms | 76.0ms | 85.0ms |

优化手段：文件签名缓存、派生磁盘 meta/bank 缓存、SQLite 紧凑作答投影、行级/诊断结果缓存、快速预测分、精确枚举/正态近似 Bootstrap、bisect 保持率、索引行计数。

## 10. 安全与向后兼容

- `holdout/` 仅 `lf holdout` 授权命令可读写；`sys.addaudithook` 全链路审计为零读取。
- `model.CAUSES`、判分口径、`holdout/` 文件不可修改。
- `web.py` 仅环境变量读取 API Key，配置文件明文 `api_key` 被剥离且从不回退。
- 默认 `install_packs(root)` 仍只安装 `["db","os"]`；v1.1 的 544 项测试零修改全部通过。
- 有/无 `pyyaml` 双模式全量测试通过；`-W error::ResourceWarning` 零告警。