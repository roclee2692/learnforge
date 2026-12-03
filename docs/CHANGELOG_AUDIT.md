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
