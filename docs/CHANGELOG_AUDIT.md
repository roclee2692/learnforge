# v0.3 缺陷审计与修复清单（CHANGELOG_AUDIT）

只记录**实际发现并修复**的缺陷：每条给出根因、修复方式与“基线失败、修复后通过”的回归用例定位。
验证方式：将 `src/` 暂存回 v0.2 基线后运行新测试确认失败（含死循环用超时判定），再恢复修复确认通过。
口径性决定单列于文末；不引用未经核对的教材页码。

## 一、OS 求解器（src/learnforge/verifiers/os_algos.py）

| # | 缺陷 | 基线行为（根因） | 修复 | 回归用例 |
|---|---|---|---|---|
| 1 | page_replace 非法 frames | frames≤0 时 FIFO `order.pop(0)` IndexError | frames 必须 ≥1 整数 | test_boundary_fixes.OSParamValidation.test_page_replace_bad_frames |
| 2 | cpu_sched 空表/零服务时间/重名 | 空 procs → Fraction(0,0)；burst=0 与重名进程使完成记账错乱后 `min()` 空序列崩溃 | 非空、name 唯一、burst≥1、arrive≥0 校验 | …test_cpu_sched_bad_procs |
| 3 | cpu_sched RR 非正时间片 | quantum<0 时 `sl=min(q,left)<0`，时间倒流**死循环**（quantum=0 原已被拒） | quantum 必须 ≥1 整数 | …test_cpu_sched_bad_quantum（基线超时） |
| 4 | cpu_sched PRIO 缺 priority / 未知算法 | KeyError / 空表时未知算法不报错 | 前置校验算法名与 priority | …test_cpu_sched_bad_procs |
| 5 | banker allocation>max | need 为负仍判“安全”（`_le` 对负数恒真） | 逐元素 allocation≤max 校验 | …test_banker_bad_matrices |
| 6 | banker 维度不一致 | `zip` 静默截断，错维度也算出结果 | available/max/allocation 维度一致校验 | 同上 |
| 7 | banker request 下标越界/负向量 | IndexError / 静默接受 | proc∈[0,n)、vec 非负且长度=m | 同上 |
| 8 | disk_sched 未知 direction | "left" 被静默当成 down | direction∈{up,down}；请求/磁头超 max_cyl 拒绝 | …test_disk_bad_direction |
| 9 | addr_translate page_size=0 / 负地址 | ZeroDivisionError / 负地址被当“缺页” | page_size≥1、逻辑地址非负 | …test_addr_bad_args |
| 10 | eat 命中率越界 | h=1.5 算出 EAT=70 的错值 | 0≤hit_rate≤1、levels≥1、时间非负 | …test_eat_bad_rate |
| 11 | page_table_levels 非 2 幂页大小 / pte>page | 位宽按 bit_length 取整算错；levels=−30 | 页大小必须 2 的幂、pte≤page、va_bits>偏移位 | …test_page_table_levels_bad |
| 12 | inode_max addr_bytes>block_size | k=0 静默算错最大文件长度 | addr_bytes≤block_size、计数非负 | …test_inode_bad |
| 13 | inode_locate 负偏移 / k=0 | 返回负逻辑块号；三次间接除零 | byte_offset≥0、addr_bytes≤block_size | 同上 |
| 14 | bitmap col 越字长 / 双模式 / 缺参 | col=20（字长16）静默算错块号；block 与 row/col 同给静默取 block；都不给 TypeError | 恰好一种模式、col∈[base,base+字长−1]、block≥base | …test_bitmap_bad |

## 二、DB 求解器（db_algos.py / db_sql.py）

| # | 缺陷 | 基线行为（根因） | 修复 | 回归用例 |
|---|---|---|---|---|
| 15 | _fds 非法写法 | 无箭头 → 裸 unpack 错误；`->A` 空左部被静默接受 | 恰好一个箭头、左右部非空，否则 ValueError | test_boundary_fixes.DBBoundary.test_fds_malformed |
| 16 | serializable 空/非法调度 | 解析不到任何操作仍返回 serializable=True | 无操作抛 ValueError | …test_serializable_garbage |
| 17 | recovery 检查点活跃列表 | 只在 `<checkpoint T1,T2>` 出现的事务（start 在日志摘录前）被漏出 UNDO | 解析检查点活跃列表并入扫描集 | …test_recovery_checkpoint_active_list |
| 18 | recovery abort 语义 | 检查点**之前**已中止（回滚完成）的事务仍被列 UNDO | 检查点前 abort → ignore；检查点后 abort → undo | …test_recovery_abort_semantics |
| 19 | check_set 字符串 expected | expected 字符串被按**字符**拆集合，判分必错 | expected 与 given 同样分词 | …test_check_set_string_expected |
| 20 | SQL 字面量内分号 | `split(";")` 把 `'x;y'` 切断，参考答案执行失败 | 字面量/注释掩码扫描器 `_mask`+`_split_statements` | test_boundary_fixes.SQLParsing.test_semicolon_in_literal / test_escaped_quote_literal |
| 21 | 顶层 ORDER BY 误判 | 字面量 `'order by'`、注释 `-- order by` 触发按序比较，多重集相同但顺序不同被误判 | 在掩码文本上判定 | …test_order_by_in_literal_not_ordered / test_order_by_in_comment_not_ordered |

## 三、判分（grade.py）

| # | 缺陷 | 基线行为（根因） | 修复 | 回归用例 |
|---|---|---|---|---|
| 22 | judge 字符串答案 | `bool("错")=True`，答“错”反被判错 | 字符串答案先经 `_judge` 词表规范化 | test_boundary_fixes.GradeNormalization.test_judge_string_answer |
| 23 | choice 列表答案 | `str(['A','C'])` 的括号引号混入比对串，永远判错 | 列表拼接后只取 A~Z | …test_choice_list_answer |
| 24 | choice 中文修饰语 | CJK `isalpha()` 为真，“答案A”的汉字混入选项串 | 只取 ASCII A~Z 去重排序 | …test_choice_chinese_decorations |
| 25 | fill 空答案 | ZeroDivisionError | 空 blanks 抛 LFError | …test_fill_empty_answer |
| 26 | verify 数据集缺失/缺 answer | 未捕获 OSError 崩溃；缺 answer KeyError；SQL 失败时 reason 仍写“可执行” | 明确失败原因，不崩溃 | test_boundary_fixes.VerifyBeforeWrite + test_cli_v03 |

## 四、检索（book.py）

| # | 缺陷 | 基线行为（根因） | 修复 | 回归用例 |
|---|---|---|---|---|
| 27 | 片段定位大小写敏感 | 查询 "BANKER" 与原文 "Banker" 不匹配，片段退回页首 | `re.search(IGNORECASE)` 定位 | test_boundary_fixes.BookRetrieval.test_snippet_case_insensitive |
| — | BM25 空页除零（排查结论） | 逐项推演与实测：`dl/avg` 仅在页有词元时求值，此时 avg>0，**现公式下不可达**；未制造虚假修复 | 加 `or 1.0` 防御兜底（加固，非缺陷修复） | …test_empty_pages_no_crash（基线亦通过，如实标注） |

## 五、数据层与统计（store.py / model.py）

| # | 缺陷 | 基线行为（根因） | 修复 | 回归用例 |
|---|---|---|---|---|
| 28 | 路径守卫父目录误拦 | 仓库上级目录名含 holdout 时 `"holdout" in path.parts` 恒真，Data 初始化即崩 | realpath 后按**相对仓库根**分量判断 | test_boundary_fixes.PathGuard.test_parent_named_holdout_not_blocked |
| 29 | 路径守卫符号链接绕过（安全） | `bank/link → holdout/` 可读到盲测原文 | realpath 解析符号链接后再判；仓库外路径保守拦截 | …test_symlink_bypass_blocked / test_dotdot_traversal_blocked；test_pipeline.HoldoutIndex.test_symlink_holdout_not_read_via_bank |
| 30 | 入库先写后验算（红线 3） | `add_question` 先 append 再由调用方验算，失败留脏记录 | 落盘前强制 `grading.verify`，失败拒绝入库（CLI/MCP/管道共用） | …VerifyBeforeWrite.test_bad_calc_rejected_no_dirty_record；test_cli_v03.test_q_add_bad_verify_rejected |
| 31 | stats 错因统计崩溃 | `{"fixed": true}`（无 event 键）记录触发 KeyError: 'cause' | 与 open_errors 同口径过滤 fix/fixed，跳过缺 cause | test_boundary_fixes.ModelStats.test_fixed_true_event_not_counted |

## 六、CLI（cli.py）

| # | 缺陷 | 基线行为（根因） | 修复 | 回归用例 |
|---|---|---|---|---|
| 32 | install_packs 默认装全部自带包 | 新增 cn 后无参安装会装 60 题，破坏 v0.2 契约 | 无参默认 `["db","os"]`（40 题），cn 显式 `--packs` | test_cn_pack.test_default_install_unchanged（原 14 测试零修改） |
| 33 | holdout run 渲染未走脱敏 | 仅剔除 answer/explain，verify/check/hints 原样传入渲染器 | 统一走 `_public`，calc 显示 answer_keys | test_cli_v03.HoldoutCli.test_holdout_run_no_leak_and_calc_keys |

## 七、显式口径说明（非缺陷，设计决定）

- `cn.routing` 的 edges 为**有向边**；无向链路写两条。dv 负环检测因此非平凡。
- `cn.tcp_congestion` 事件按传输轮次计；慢开始增长到 ssthresh 即止；Reno 3dup 后 cwnd=新 ssthresh
  （谢希仁口径），Tahoe 3dup 与超时同。不同教材的“+3 MSS 快恢复”口径未采用，已在 docstring 声明。
- `cn.subnet` 等长划分的 n 不必为 2 的幂（向上取整借位，返回前 n 个）；/31、/32 可用主机为 0。
- `db.recovery`：检查点前已提交或已中止 → ignore；检查点后提交 → REDO；其余（含检查点后 abort）→ UNDO。
- `grade._num_eq` 容差（max(0.01, 0.5%)）为 v0.2 既有判分口径，未改动（改方法不改尺子）。
- 非计算题词元相似度阈值 0.82 判重是任务要求；参数化非计算变体因此可能近饱和，
  生成器如实计 `space_exhausted` 并把槽位再分配给可行知识点，不凑数。

## 八、v1.0 多模型择优合并与三端补全修复清单

| # | 缺陷 / 增强 | 根因或原状态 | 修复 / 合并方案 | 回归用例 |
|---|---|---|---|---|
| 34 | `os.check_banker_sequence` 未拦截被拒请求（VER-02） | 仅调用 `banker()` 后取 `after_request`，请求超 Need/Available 时回退到原状态，误判非法请求存在安全序列 | `request is not None and not base.get("granted")` 时直接返回 `correct=False` 与拒绝原因 | `test_merged_fixes.MergedBugFixes.test_ver02_banker_rejects_request_exceeding_need_or_available` |
| 35 | `grade._num_eq` 未隔离 Python `bool` 与数值（VER-09） | `bool` 是 `int` 子类，`float(True)==1.0` 导致布尔 `True` 被判为数值答案 `1` 正确 | `_num_eq` 入口显式拒绝 `bool`，`_eq` 增补 `dict` 递归比对 | `test_merged_fixes.MergedBugFixes.test_ver09_grade_isolates_bool_from_numeric` |
| 36 | Human Skill 字段别名与新学科 DAG 视图兼容 | `compile_skill` 仅认 `title`/`experience_ids`；`rollback_skill` 缺 `restored_version`；新学科无历史作答时 `review_tasks` 为空 | 同时兼容 `name`/`title`、`evidence_refs`/`experience_ids`；回滚附 `restored_version`；无复习记录时 `review_tasks` 同步呈按前置 DAG 排序的首批任务 | `test_merged_fixes.MergedBugFixes.test_human_skill_name_and_dag_review_tasks` |
| 37 | 生成题缺少提示与去重/IRT 吞吐瓶颈 | `_mk` 未自动附 `hints`；`check_duplicate` 每调用重复全表指纹；IRT EM 反复扫描 0 项 | 为全部验算器与题型生成定制 2~3 级 `hints`；`pipeline` 加快照倒排查重索引；`irt.py` 预建稀疏正响应索引加速 EM | `test_merged_fixes.MergedBugFixes.test_generated_questions_have_parameter_aware_hints` |
| 38 | `web.py` 明文 `api_key` 回退与畸形 JSON 未捕获（SEC-04 / E2E-04） | `call_llm` 允许回退配置中的明文 `api_key`；非法 JSON 请求体未捕获导致连接中断 | 剥离并禁止配置文件明文 `api_key`（仅读环境变量）；统一校验请求体并返回 HTTP 400 JSON 错误 | `test_three_terminals.ThreeTerminalsTests.test_web_rejects_plaintext_api_key_in_config` / `test_cli_mcp_web_restart_consistency` |
| 39 | `mcp_server.py` 测试环境自动拉起后台 Web 与日志污染 | 每次出题尝试后台 `Popen` `lf serve` 易串库/留孤儿进程；写死 `~/.config/learnforge/mcp.log` | 增加 `LF_MCP_NO_WEB=1` / `LF_MCP_NO_LOG=1` 与 `Server(auto_web=False)` 开关；`grade_subjective` 满分自动关闭未订正错题 | `test_three_terminals.ThreeTerminalsTests.test_cli_mcp_web_restart_consistency` |
| 40 | 新增 Google NotebookLM 可插拔离线适配层与三端闭环 | 缺少离线知识包导出、研读洞见回流与三端工具接入 | 新增 `notebooklm.py`、`lf notebooklm`、13 个共享 MCP/Web 工具与默认纯白 `#FFFFFF` 四标签网页端 | `test_notebooklm.py`、`test_three_terminals.py` |

---

# v2.0 缺陷审计与修复清单（Stage 0–7 实测）

只记录真实运行中暴露并修复的问题；每条含根因、修复和回归定位。

## 一、存储 / 索引 / 迁移

| # | 缺陷 | 根因 | 修复 | 回归 |
|---|---|---|---|---|
| 101 | 增量索引追加后仍返回旧结果 | `_sync_one` 用数据库里旧的 `size` 与 `indexed_bytes` 比较（两者恒等），文件增长被误判 unchanged | 改用当前 `st.st_size` 与 `indexed_bytes` 比较；截断/等长重写走指纹重建 | test_stage0_storage.IncrementalIndexTests |
| 102 | 增量行 offset 计算错误 | `indexed_bytes + pos - (nl+1-pos)` 重复计数 | 显式记录 `start`，offset=`indexed_bytes+start` | 同上（逐值对拍） |
| 103 | 追加 100 行后增量索引统计为 0 | 与 #101 同源；`appended_lines` 分支不可达 | 同上 | 同上 |
| 104 | 每次追加都重读整个已索引前缀 | 指纹按完整 prefix 计算 | 头尾各读 4KiB 的 `_fingerprint_file` | 性能报告 overview/AB 冷路径 |
| 105 | 迁移二次运行仍报告非当前 | `already_current` 末尾被无条件置 False | 保留幂等判定 | test_stage0_storage.MigrateTests |
| 106 | 索引 schema 升级后旧库无 `attempt_fields` | 未校验 `PRAGMA user_version` | `SCHEMA_VERSION=2`，版本不符自动删除派生库重建 | test_stage7_perf 冷路径 |
| 107 | pack/map/bank 热缓存遇 YAML 日期崩溃 | 派生 JSON 缓存 `json.dumps` 不支持 `datetime.date` | `default=str`；`exam_date` 仍按 ISO 字符串消费 | test_stage5/6/7 回归 |

## 二、来源审计 / NotebookLM

| # | 缺陷 | 根因 | 修复 | 回归 |
|---|---|---|---|---|
| 108 | 证据等级映射抛 TypeError | 用元组 `EVIDENCE_LEVELS[字符串]` 索引 | `RANK_LEVEL` 映射表 | test_stage1_provenance 全部 |
| 109 | 个人笔记 high 未写降级原因 | `personal_note` 封顶只改 rank 未记录 reason | 追加 `personal_note_cap` | test_stage1_provenance |
| 110 | NotebookLM manifest 泄露测试密钥 | 冲突图谱 claim 原样进入 manifest JSON，只有 Markdown 走 `_redact` | 递归 `_redact_obj` 处理结构化 provenance | test_notebooklm 基线 + test_stage1 |
| 111 | 导出审计文档缺“反例边界”标签 | 使用“反证：”字样 | 改为“反例边界：”并保留全部反证 | test_stage1 |
| 112 | check-only 题无法验算 | `grade.verify` 在无 `verify` 字段时直接返回 ok=None，忽略 `check` | 有 `check` 时继续逐项验算 | test_stage3_language_chunks |

## 三、诊断 / A/B

| # | 缺陷 | 根因 | 修复 | 回归 |
|---|---|---|---|---|
| 113 | fake_rise/fake_drop 无法触发 | 用蓝图权重加权难度判断题材结构，volume 偏移被抵消 | 改用实际作答量加权平均难度 | test_stage2_diagnostics_ab |
| 114 | 盲测校准始终 insufficient | 把 JSONL 当作单个 JSON 数组 `json.loads` | 恢复 `read_jsonl(ledger/holdout.jsonl)` | test_stage2 校准用例 |
| 115 | 同题大量重复作答时 A/B 秒级卡顿 | `_fsrs_retention` 对每个 base 线性扫描全部 later，O(n²) | 按日期 `bisect` 定位 5–9 / 13–15 天窗口首条 | 性能 delta 路径 |
| 116 | Bootstrap 冷路径 >100ms | 每层每轮 `random.choices(k=n)` 重采样数万次 | 小层枚举精确非参数分布；大层正态近似；B=200 | reports/perf_stage7.json |
| 117 | 预测分依赖 mastery 全量重算 | 校准调用 `model.stats`，10k 作答重复 FSRS+写 mastery.json | `_predicted_score` 同口径快速计算 | 同上 |

## 四、沙箱

| # | 缺陷 | 根因 | 修复 | 回归 |
|---|---|---|---|---|
| 118 | `import math` 在沙箱内失败 | 受限 builtins 缺少 `__import__` | 受控 `_safe_import` + 模块代理 | test_stage4/redteam |
| 119 | `collections.abc._sys` 可触达内省链 | 只拦双下划线属性 | 导入返回只含公开非模块属性的 `SimpleNamespace` 代理 | test_stage4/redteam |
| 120 | Shell 首进程 preexec 失败 | `start_new_session=True` 已 setsid，preexec 再次 setsid 报 EPERM | 移除 preexec 中的 setsid | test_stage4 Shell 全部 |
| 121 | 内存炸弹未标记 memory_limit | MemoryError 发生在 exec 阶段而非用例阶段 | fatal `MemoryError` 同样标记 | test_stage4/redteam |
| 122 | Shell 管道内 `a|b` 可绕过 | 只按 token `"|"` 切分 | 拒绝参数中的任何 `|` | test_stage4 |

## 五、MCP / REST / SSE / 前端

| # | 缺陷 | 根因 | 修复 | 回归 |
|---|---|---|---|---|
| 123 | `skill ab` CLI 永远报“只接收一条 JSON” | `ab` 分支在 `_read_records` 之后 | 提前分发 | test_stage5 |
| 124 | SSE 连接显示“重连中”但实际正常 | 服务端事件名 `error` 触发浏览器 EventSource 原生 `onerror`；旧事件文件亦然 | 新事件改名 `error_log`，SSE 输出层兼容映射旧事件 | test_stage6 真实 Chromium |
| 125 | SSE 20 路断连泄漏 20 个 FD | 下行空闲时不写数据，永远发现不了客户端断开 | 每 200ms `select + recv(MSG_PEEK)` 主动探测 | test_stage6 / redteam |
| 126 | Chromium 下 `wait_for_function` 被 CSP 拦截 | 字符串形式被当作 eval | 测试改用函数形式（真实交互代码无 eval） | test_stage6 浏览器 |
| 127 | 工作台无 favicon 产生 console.error | 未处理 `/favicon.ico` | 返回 204 | test_stage6 0 console.error |
| 128 | 工作台主题按钮双监听 | `initTheme` 与 `init` 各绑定一次 | 只保留一处 | test_stage6 主题持久化 |
| 129 | `/api/diagnostics` 忽略 window 参数 | 路由未解析 query | 解析并透传 `window` | 工作台时间窗切换 |

## 六、性能优化（不改判分口径）

- 文件签名缓存：`Data.pack/concept_map/bank`；派生磁盘 `.v2_meta.json` / `.v2_bank.json`。
- `chunks.list_chunks/_events/review_chunks` 签名缓存，消除 500 卡 × 每次 YAML 解析（overview 2356ms → 19ms Warm）。
- SQLite `attempt_fields` 紧凑投影 + `q LIKE 'pack-%'` 过滤；诊断不再解析 10k 条完整 JSON。
- 行级 + 轨迹/Rubric/A/B 结果缓存，按文件 size/mtime_ns 失效，跨进程写入自动感知。
- 分层 Bootstrap 精确枚举/正态近似；bisect 保持率；overview 用索引行计数替代题库全量解析。
- 未新增任何第三方依赖；所有派生缓存可删除并从 JSONL/YAML 重建。

---

# v2.0.1 生产级硬化缺陷审计（Stage 8–12 实测）

只记录真实命令/测试中暴露并修复的问题；每条含根因、修复方式与回归定位。

## 一、变异、模糊与存储

| # | 缺陷 | 根因 | 修复 | 回归 |
|---|---|---|---|---|
| 201 | 校准 `ok` 死区未被测试覆盖（D07 变异体存活） | 只测了过自信/欠自信，未构造预测与盲测差值落在 ±15 分内的样本 | 补 `calibration_alert.status == "ok"` 的精确断言 | test_stage2_diagnostics_ab.test_calibration_over_and_underconfident |
| 202 | 缺失 YAML 默认值路径未被测试覆盖（T07 变异体存活） | 未覆盖缺失文件/默认值/缺失 pack 的边界 | 补 `StoreBoundaryTests` 缺失 YAML、默认值与缺失 pack 用例 | test_stage0_storage.StoreBoundaryTests |
| 203 | 个人笔记的本地路径可绕过 holdout/穿越前置检查 | 只在非 personal_note 来源上执行本地源校验 | 任何来源只要 `verified_original` 指向本地路径，先做穿越/holdout 检查，命中即强制 `verified_original=False` | test_stage8_mutation_fuzz 属性测试 |
| 204 | PyYAML 默认块序列缩进无法被回退解析器读取 | `_yaml_fallback._parse_map/_parse_seq` 只接受比父键更深的子块；PyYAML `safe_dump` 会把 `chapters:` 下序列项输出到与键同级，回退模式读成 `chapters: None` | 允许子块序列与父键同缩进，并修正嵌套序列/后续键判断 | test_stage12_yaml_interop；Stage 9 fallback 混沌测试 |

## 二、并发、SSE 与 Web 工作台

| # | 缺陷 | 根因 | 修复 | 回归 |
|---|---|---|---|---|
| 205 | 万级混合读写下 diagnostics/overview P99 达 2.2s/2.8s | 每次请求都全量重算轨迹/来源；读路径与写路径争抢 | 短 TTL 单飞缓存 + stale-while-revalidate；UI SSE 热更新用 `?fresh=1` 同步刷新 | test_stage9_chaos_concurrency；reports/chaos_concurrency.json |
| 206 | `hidden` 帮助弹层覆盖全页并拦截所有点击 | `.modal-backdrop { display:grid }` 覆盖了 `hidden` 的浏览器默认隐藏规则 | 全局 `[hidden] { display:none !important; }`，仅显式打开时显示 | test_stage11_browser_e2e |
| 207 | 初始页面加载不恢复 localStorage 作答草稿 | `loadPacks` 选择学科后未调用 `loadDraft()`，只有手工切换学科才载入 | 选中学科后立即载入草稿 | test_stage11_browser_e2e 旅程 B |
| 208 | 双击交卷可能生成两个不同的 Idempotency-Key | 每次点击 submit 都重新 `uuid()`，第二次请求绕过幂等 | 以 `(pack, answers)` 签名复用待提交 key + submitting 防连点 + 按钮禁用 | test_stage11_browser_e2e 旅程 B |
| 209 | 真实 412 后错误状态被 `applyTiers` 覆盖 | catch 先写状态，随后 applyTiers 重写为“已加载 ETag” | 刷新 ETag 后再写回 412 失败状态，允许用户二次保存 | test_stage11_browser_e2e 旅程 C |
| 210 | `lf chunk add --card` 在非交互环境挂起 | 先调用 `_json_payload(a.file)` 读 stdin，之后才检查 `--card` | `--card` 分支优先解析内联 JSON，不读 stdin | test_stage11_browser_e2e 旅程 D |
| 211 | 看板缺少校准图、A/B 列表不显示 winner/inconclusive | UI 只渲染趋势/错因/Rubric；A/B 只显示 lifecycle/p 值 | 新增预测/盲测双柱校准 SVG；A/B 行显式输出 conclusion | test_stage11_browser_e2e 旅程 A/C |
| 212 | SSE 跨进程 `chunk add` 与页面刷新覆盖不足 | CLI chunk 写路径未触发 Web 事件/刷新 | 复用 `append_jsonl` 自动事件发布，工作台 `chunks` 事件刷新语块计数 | test_stage11_browser_e2e 旅程 D |

## 三、沙箱、内容与体检

| # | 缺陷 | 根因 | 修复 | 回归 |
|---|---|---|---|---|
| 213 | Shell 合法命令 `grep -E 'ERROR|WARN'` 被误杀 | 参数 token 只要含 `|` 就拒绝，无法区分引号内正则与管道/`||` | 只给单引号内单个 `|` 放行；仍拒绝 `||` 与多管道字符 | test_stage10_domain_protocol |
| 214 | 新建数据仓库 schema 仍为 v1，doctor 报索引/schema 不匹配 | `init-data` 未写 schema_version 与初始索引 | init-data 写入 schema v2 + `.schema.json` 并初始化索引 | test_stage10_domain_protocol.DoctorTests |
| 215 | Linux `sort -rn` 并列排序的期望答案与 GNU 实际不一致 | 内容错误地把并列项顺序写反 | 按真实排序结果修正答案与解释 | test_stage10_domain_protocol.DomainContentTests |
| 216 | 德语内容新增经验条目导致 v1.1 漏斗固定总数断言失败 | 新增 exp-0006 改变了既有 6 条经验契约 | 删除新增条目，把本地原文核验并入既有 exp-0004，保持 v1.1 语义 | test_stage10_domain_protocol + 原有漏斗回归 |

## 四、分发与工具链

| # | 缺陷 / 限制 | 根因 | 处理 | 证据 |
|---|---|---|---|---|
| 217 | 环境无 `build` / `hatchling` / `wheel`，无法用 hatchling 构建 | 离线环境未安装构建后端；禁止联网安装 | 新增纯标准库 PEP 427 wheel 构建器，固定时间戳、排序、RECORD/entry_points | scripts/stage12_offline_wheel.py；reports/packaging_stage12.json |
| 218 | `/usr/local/bin/python3.12 -m venv` 生成的解释器指向错误 base prefix（`/install`） | 容器 Python 包装器/安装前缀限制，ensurepip 失败 | 使用真实 base prefix 的 Python 创建 venv；Stage12 测试记录环境限制，不伪造 | tests/test_stage12_distribution.py |
| 219 | fallback 模式 Stage 9 暴露出回退 YAML 与 PyYAML 的块序列缩进互操作缺陷 | 同 #204 | 同 #204；双模式 681 项复跑通过 | /tmp/stage12_final_fallback.log |

## 五、口径说明

- `model.CAUSES`、既有判分口径、`lf holdout` 授权边界、原有 544 项 v1.1 测试与 `tests/test_verifiers.py` 的 14 项测试均未修改。
- `pyyaml>=6` 仍是唯一运行依赖；无新增第三方包；`pypdf` 仍仅为可选 `book` extra。
- v2.0.1 仅版本号与分发/硬化修复变化，不改变 `docs/V2_CONTRACTS.md` 的数据/评分契约条款。
