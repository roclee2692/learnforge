# LearnForge v2.0 契约冻结（Stage 0）

> 本文件冻结 Stage 0–6 的跨端字段与返回契约。Stage 0 之后不得随意改名、改语义；
> 任何变更必须同时更新本文件、测试与 `docs/CHANGELOG_AUDIT.md`。
>
> 冻结日期：2026-12-07　基线：v1.1 `2f83d11`　适用版本：v2.0.1（v2.0.0 硬化补丁；契约条款不变）

## 0. 全局不变量

- 单一真相：纯文本 YAML / JSONL / Markdown；派生索引位于 `ledger/.v2_index.*`，可丢弃并从文本无损重建。
- 运行依赖仅 `pyyaml>=6`；缺失时 `_yaml_fallback.py` 纯标准库降级。
- `holdout/*.jsonl` 原文只允许 `lf holdout` 显式命令读取；其余路径（修复、迁移、索引、诊察、
  语块、审计、沙箱、简报、MCP、REST/SSE、导出）一律零读取、零泄露。
- `model.CAUSES`、既有判分口径、`holdout/` 文件不可修改。
- `web.py` 禁止读取或回退配置文件中的明文 `api_key`；仅环境变量可提供密钥。
- 本机 HTTP 仅绑定 `127.0.0.1`；前端零外部 CDN / 字体 / 脚本 / API。

## 1. 来源审计 `provenance`

### 1.1 `experiences.jsonl` 字段（旧记录缺省即兼容）

| 字段 | 类型 | 说明 |
|---|---|---|
| `source_type` | string | `official` / `paper` / `primary_post` / `community_consensus` / `commercial` / `search_summary` / `personal_note` |
| `raw_url` | string | 原始链接，或数据仓库内相对路径 `sources/...` / `packs/<pack>/sources/...` |
| `canonical_url` | string | 去除 `utm_*` / `spm` / `ref` / `fbclid` 后的规范链接 |
| `canonical_domain` | string | 规范域名（小写、去 `www.`）；本地文件为空串 |
| `verified_original` | bool | 是否已核验原文 |
| `verbatim_quote` | string | 原文逐字摘录，非空白有效字符 ≥ 12 |
| `content_sha256` | string | 本地原文/摘录内容 SHA-256（本地核验时写入） |
| `applicability_conditions` | list[string] | 适用前提 |
| `counter_evidence` | list[string] | 反例/反证边界 |
| `retrieved_at` | string | 合法 ISO-8601 时间 |
| `downgraded` | bool | 本条目是否被强制降级 |
| `original_evidence_level` | string | 降级前的证据等级 |
| `downgrade_reason` | string | 降级主因（机器可读短语，`;` 分隔） |
| `downgrade_reasons` | list[string] | 降级原因明细 |

证据等级取值仍为 `high` / `medium` / `low` / `anecdotal`。

### 1.2 `enforce_evidence_policy(entry, *, data_root=None) -> dict`

- 返回补全后的新字典，不原地修改入参。
- 商业域名 / 软文特征命中：即使伪标 `source_type="official"`，也必须降级为 `anecdotal`；
  商业域名同时把 `source_type` 改为 `commercial`。
- `verified_original=True` 且非 `personal_note` 时，`raw_url`、`verbatim_quote`（≥12 有效字符）、
  `retrieved_at`（ISO-8601）三者任一不合法 → `verified_original=False` 并降级。
- 本地 `sources/...` / `packs/<pack>/sources/...` 原文核验：空白归一化后必须包含摘录；
  成功写入 `content_sha256`；失败原因 `quote_mismatch` / `local_source_missing`。
- 硬封顶：`commercial`→`anecdotal`；`search_summary` 或未核验非个人笔记→`low`；
  `personal_note` 最高 `medium`；仅核验通过的 `official` / `paper`，或具备直链+摘录的
  `primary_post` / `community_consensus` 可保留 `high`。

### 1.3 `audit_pack_provenance(data, pack) -> dict`

```
{
  "pack": str,
  "total": int,
  "unique_sources": int,          # 按 canonical_url 去重；无链接条目单独计
  "by_source_type": {type: int},
  "unverified_count": int,
  "downgraded_entries": [{id,title,original_evidence_level,evidence_level,downgrade_reason}],
  "commercial_count": int,
  "with_counter_evidence": int,
  "integrity_score": float,       # 0~1，确定性公式见 provenance.py
  "conflict_groups": [{
      "concept": str,
      "supports": [{id,title,source_type,evidence_level,claim,canonical_url}],
      "counters": [{id,title,evidence_level,counter_evidence,applicability_conditions}],
      "applicability_conditions": [str],
      "conflict": bool
  }]
}
```

冲突按知识点并列展示，不做平滑或合并。

## 2. 诊断 `diagnostics`

### 2.1 `compute_trajectory(data, pack, *, window=5) -> dict`

```
{
  "pack": str, "window": int, "generated_at": str,
  "days": [{date, attempts, accuracy, rolling_floor, rolling_median, rolling_iqr, band_spread}],
  "rolling_floor": float, "rolling_median": float, "band_spread": float,
  "topic_floors": {concept: float},
  "observed_accuracy": float,
  "adjusted_accuracy": float,     # 蓝图权重直接标准化 + 难度校正
  "topic_mix_bias": {
      "direction": "fake_rise"|"fake_drop"|"balanced"|"insufficient_data",
      "observed_delta": float, "adjusted_delta": float,
      "mean_difficulty_recent": float, "mean_difficulty_prior": float,
      "explanation": str
  },
  "error_convergence": {
      "status": "improving"|"hidden_progress"|"plateau"|"volatile"|"insufficient_data",
      "hard_gap_slope": float, "execution_slope": float,
      "hard_gap_count": int, "execution_count": int, "explanation": str
  },
  "calibration_alert": {
      "status": "overconfident"|"underconfident"|"ok"|"insufficient_data",
      "predicted_score": float|null, "actual_score": float|null, "diff": float|null,
      "threshold": 15, "explanation": str
  },
  "data_source": "index"|"jsonl",
  "index_equivalent": bool
}
```

- 只读 `ledger/holdout.jsonl` 汇总，不读 `holdout/*.jsonl`。
- 增量索引与纯 JSONL 解析结果必须逐值一致。

### 2.2 `evaluate_skills_from_ledger(data, pack, *, seed=42) -> dict`

```
{
  "pack": str, "seed": int, "alpha": 0.05,
  "min_samples": int, "min_span_days": int,
  "skills": {skill_id: {
      "skill_id": str, "attempts": int, "days": int,
      "accuracy": float|null, "retention_7d": float|null, "retention_14d": float|null,
      "median_seconds": float|null, "utility": float|null,
      "lifecycle": "keep"|"promote"|"needs_revision"|"deprecated"|"inconclusive",
      "ab": {"effect": float|null, "ci95": [float,float]|null, "p_value": float|null,
             "p_adjusted": float|null, "conclusion": "winner"|"inconclusive",
             "significant": bool, "reason": str}
  }},
  "comparisons": [...],
  "holm": {"method": "holm-bonferroni", "tested": int, "alpha": 0.05}
}
```

- 分层按难度带 × 知识点；确定性 seed 分层 Bootstrap；Holm-Bonferroni 多重校正。
- 样本不足、时间跨度不足或 CI 跨 0 → `inconclusive`。

## 3. 语块卡 `chunk_card`

`packs/<pack>/chunks.jsonl` 每行一张卡：

```
{
  "id": str,                       # 包内唯一
  "sentence": str,                 # 必须包含 chunk（大小写/变音不敏感）
  "chunk": str,
  "lang": "de"|"en"|其他小写语言码,
  "article": "der"|"die"|"das"|"", # 德语
  "plural": str,                   # 德语
  "case_hint": str,                # 德语
  "paraphrases": [str],            # 英语
  "register": str,                 # 英语
  "collocations": [str],           # 英语
  "context_note": str,
  "audio_ref": {"uri": str, "start_s": number, "end_s": number},  # 0 <= start < end
  "concepts": [str],
  "source_ref": str|null,          # 可关联 Stage 1 经验 id / URL
  "created": str
}
```

- `review_chunks(data, pack, *, count=10, now=None)`：FSRS-4.5 到期排期，返回按 `due` 升序的卡。
- `grade_chunk_review(..., rating, idempotency_key=None)`：rating ∈ {1,2,3,4}；事件追加至
  `ledger/chunk_reviews.jsonl`，同 key 幂等。
- `chunk_to_cloze_question(card) -> dict`：生成 `type="calc"` 题，答案字段由
  `lang.check_cloze` 确定性验算；德语支持变音/`ß`/冠词+复数，英语接受同义改写。

### 3.1 `diagnostics.rubric_profile(data, pack, *, window=5) -> dict`

```
{
  "pack": str, "window": int, "attempts_with_rubric": int,
  "dimensions": {dim: {"mean": float, "floor": float, "slope": float, "scale": float,
                       "samples": int}},
  "weakest_dimension": str|null,
  "recommendation": str,
  "scale": {"max": float, "normalized": bool}
}
```

接受 0~1 或 0~9（雅思）量表；输出保留原量表并附归一化短板判断。

## 4. 沙箱 `sandbox`

`run_python_check` / `run_shell_check` 统一返回键：

```
{
  "correct": bool, "ok": bool,
  "passed_cases": int, "total_cases": int,
  "results": [{index, passed, expected, actual, error}],
  "stdout": str, "stderr": str, "duration_ms": float,
  "blocked_reason": str|null, "error": str|null
}
```

- Python：AST 白名单 + 空敏环境子进程 + 进程组超时 + `RLIMIT_CPU/FSIZE/AS` + RSS 看门狗。
- Shell：`shell=True` 禁止；结构化管道；命令级选项白名单；绝对路径 / `..` / `holdout` 拒绝。
- 注册名：`sandbox.check_python`、`sandbox.check_shell`。

## 5. 三端服务契约（CLI / MCP / REST）

所有工具统一返回 `{"text": str, "data": object}`。

| 工具 | CLI | MCP | Web |
|---|---|---|---|
| `lf_briefing` | `lf briefing [--pack P] [--max-chars 300]` | `lf_briefing` | `GET /api/briefing` |
| `lf_log_session` | `lf log-session` | `lf_log_session` | `POST /api/sessions` |
| `lf_chunk_add` | `lf chunk add` | `lf_chunk_add` | `POST /api/packs/<p>/chunks` |
| `lf_chunk_review` | `lf chunk review` | `lf_chunk_review` | `GET/POST /api/packs/<p>/chunks[/review]` |
| `lf_chunk_grade` | `lf chunk grade` | `lf_chunk_grade` | `POST /api/packs/<p>/chunks/grade` |
| `lf_diagnostics` | `lf diag P` | `lf_diagnostics` | `GET /api/packs/<p>/diagnostics` |
| `lf_provenance_audit` | `lf audit-sources P` | `lf_provenance_audit` | `GET /api/packs/<p>/provenance` |
| `lf_skill_ab` | `lf skill ab P` | `lf_skill_ab` | `GET /api/packs/<p>/skills-ab` |
| `lf_sandbox_verify` | `lf sandbox python\|shell` | `lf_sandbox_verify` | `POST /api/sandbox/run` |
| `lf_migrate` | `lf migrate` | `lf_migrate` | — |
| `lf_repair_jsonl` | `lf repair-jsonl` | `lf_repair_jsonl` | — |

### 5.1 MCP stdio JSON-RPC 2.0

- `initialize` → `{protocolVersion, capabilities:{tools:{},resources:{},extensions}, serverInfo, instructions}`。
- `tools/list` → `{tools:[{name,description,inputSchema}]}`，`inputSchema` 为合法 JSON Schema。
- `tools/call` → 成功 `{content:[{type:"text",text}], structuredContent:{...}}`；
  未知工具 `-32601`；缺参/非法参数 `-32602`；业务校验失败 `isError:true`。
- 通知（无 `id`）不回复；stdin EOF 干净退出。

### 5.2 REST

- 统一 JSON 错误：`{"error": str, "code": str?}`，状态码 `400/404/405/409/412/413/422`。
  - `400` 非法 JSON / 缺少必需参数；`404` 未知资源/学科包；`405` 方法不允许；
    `409` 并发冲突（非 ETag）；`412` `If-Match` 失败；`413` 请求体超限；`422` 语义校验失败。
- 强 ETag：引号包裹的 `"sha256:<hex>"`。`GET` 返回 `ETag`；条件 `If-None-Match` → `304`。
  `PUT .../tiers/<concept>` 必须带 `If-Match`；失败返回 `412` 且回传最新 `ETag`。
- 安全头（所有响应）：`X-Content-Type-Options: nosniff`、`Cache-Control: no-store`、
  `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline';
  img-src 'self' data:; connect-src 'self'`。
- `POST /api/sessions` 支持 `Idempotency-Key` 请求头；同一 key 返回同一结果且只落账一次。

### 5.3 SSE `GET /api/events`

- 响应 `Content-Type: text/event-stream`；每个事件：
  `id: <递增整数>` / `event: <type>` / `data: <JSON>` / 空行。
- 跨进程事件源 `<LF_DATA>/ledger/events.jsonl`；任意进程写入后 <1s 推送。
- 支持 `Last-Event-ID` 请求头与 `?last_event_id=`：从环缓冲补发缺失事件；缓冲不足时发送
  `event: resync`。断连立即回收连接、线程与 FD。

## 6. 简报 `lf_briefing`

`text` ≤ `max_chars`（默认 300 汉字/字符），包含：目标倒计时、滚动底线与去偏提示/辛普森提示、
Top 3 未收敛错因（标注硬缺口/执行失误）、活跃技能与 A/B 状态、待复习语块数、
未核验/降级来源告警。`structured` 提供同源结构化字段。严禁任何 `holdout/*.jsonl` 明细。