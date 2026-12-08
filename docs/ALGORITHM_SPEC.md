# LearnForge v0.3 算法说明（ALGORITHM_SPEC）

纯 Python、零新增运行依赖（核心仅 `pyyaml>=6`）、完全离线。本文给出新增算法的精确口径；
实现位置：`src/learnforge/verifiers/{cn,co,compiler}_algos.py`、`src/learnforge/pipeline.py`、`src/learnforge/human_skill.py`。

## 1. 计算机网络确定性求解器（cn_algos）

所有求解器返回结构化答案 + `trace` 分步轨迹；非法参数一律抛 `ValueError`。

### 1.1 cn.subnet(cidr, subnets)
- CIDR 解析：4 段点分十进制（每段 0~255）+ 前缀 0~32；主机位非零时归零到网络地址（trace 注明）。
- 等长划分（`subnets: int n ≥ 1`）：借 `ceil(log2(n))` 位，新前缀 `p+b`；`p+b > 32` 抛容量超限。
  返回前 n 个子网（n 非 2 的幂时子网总数向上取整到 2^b）。
- VLSM（`subnets: list[int]`）：按需求从大到小（平局按输入下标）顺序分配；
  h 台主机取最小 k 使 `2^k − 2 ≥ h`（实现为 `(h+1).bit_length()`）；超出地址块即抛容量超限。
- 每个子网返回 `network / broadcast / prefix / mask / first_host / last_host / usable_hosts`；
  `/31`、`/32` 的 `usable_hosts = max(2^h − 2, 0) = 0`，首末主机为 `null`。

### 1.2 cn.crc(data_bits, generator, received_bits=None)
- 比特串必须非空且仅含 0/1；生成串长度 ≥ 2 且最高位为 1。
- 模 2 除法：数据后补 `len(gen)−1` 个 0，逐位异或；`fcs = remainder`（编码余数），`codeword = data + fcs`。
- 传入 `received_bits`：对整个接收串做模 2 除法，`received_remainder` 非零 → `error_detected = true`。
- 接收串短于生成串时余数即其本身（左补零到 FCS 宽度）。

### 1.3 cn.sliding_window(frame_bits, bandwidth_bps, rtt_s, window_size=1, protocol="GBN", seq_bits=None)
- `t_trans = 帧长/带宽`，`t_prop = RTT/2`；确认帧发送时延忽略，周期 `= t_trans + RTT`。
- `utilization = min(1, W_eff × t_trans / (t_trans + RTT))`，用 `Fraction` 精确计算后四舍五入到 4 位。
- 窗口上限：GBN `2^n − 1`，SR `2^(n−1)`，停等恒 1；`window_size` 超限自动截断到 `max_window`
  并在 `note` 说明；停等协议 `window_size ≠ 1` 抛错。

### 1.4 cn.routing(nodes, edges, source, algo="dijkstra")
- **edges 为有向边 `[u, v, w]`**；无向链路写两条。端点必须在 nodes 中，权值为数值。
- dijkstra：负权边抛 `ValueError`；堆实现，平局按节点名字典序；不可达 `dist/prev` 为 `null`。
- dv：同步 Bellman-Ford（每轮只用上一轮距离表），至多 `|V|−1` 轮；
  第 `|V|` 轮仍能改进 → `negative_cycle = true`；无负环时 `converged = true`。
  `rounds`（即 `trace`）给出逐轮距离表。

### 1.5 cn.tcp_congestion(init_ssthresh, events, algo="reno", init_cwnd=1)
- 事件按**传输轮次**计：`ack`（本轮全部确认）/ `3dup` / `timeout`。
- `ack`：`cwnd < ssthresh` 慢开始 `cwnd = min(2·cwnd, ssthresh)`（增长到 ssthresh 即转拥塞避免）；
  否则拥塞避免 `cwnd += 1`。
- `timeout`：`ssthresh = max(cwnd//2, 1)`，`cwnd = 1`。
- `3dup`：`ssthresh = max(cwnd//2, 1)`；**reno** 快恢复 `cwnd = 新 ssthresh`（进入拥塞避免），
  **tahoe** 与 timeout 相同（回到慢开始）。逐轮 `trace` 含 `phase` 与 `action`。

## 2. 同构指纹与去重（pipeline.fingerprint_question / check_duplicate）

三层哈希（SHA-256，确定性纯本地）：

| 哈希 | 内容 | 用途 |
|---|---|---|
| `exact_hash` | NFKC + casefold + 去空白/标点后的题干与选项 | 完全一致/表层改写判重 |
| `param_hash` | 结构同构规范化后的参数与数值 | 实体重命名不变、变参可分 |
| `skeleton_hash` | pack/type/concept/验算器名 | 仅多样性统计，**不单独判重** |

`param_hash` 规范化规则：
- 计算题（有 verify）：按求解器家族规范化验算参数——
  `os.cpu_sched` 去掉进程名（保留顺序与数值）；`os.banker` 去掉 names；
  `db.*` 属性字母按首现顺序双射重命名（A/B/C ↔ X/Y/Z 同构），依赖集排序；
  `cn.routing` 节点按 nodes 顺序重命名。再并入 check 配置与答案键名集合。
- SQL 题：规范化（NFKC/casefold/空白折叠）参考语句 + 数据集列表。
- 其余题：题干与选项做实体掩码（进程A/P1/T2/节点B… → ENT0/ENT1…，数值保留）后归一化。

判重边界：精确哈希相等、参数哈希相等、或非计算题词元 Jaccard ≥ threshold（默认 0.82）→ 重复；
**同骨架但数值参数实质变化或推理目标（答案键名）不同 → 不重复**。

## 3. 盲测零读取防撞索引协议

- 索引文件 `holdout_index/<pack>.json`，只存：`version`、`files`（文件名 → {size, mtime_ns} 元数据签名）、
  `exact`/`param` 单向哈希列表。**不存题号、题干、参数、答案。**
- 只有显式授权的 `lf holdout add` / `lf holdout reindex [pack]` 读盲测原文并（重）建索引。
- 其余路径只读索引与 `os.scandir` 目录元数据，状态五态：
  - `none`：无盲测文件 → verified；
  - `fresh`：索引与目录签名一致 → verified，撞题返回 `duplicate=true, holdout_collision=true,
    matched_ids=[]`，reason 零泄露；
  - `missing` / `corrupt` / `stale`：未验证，**不偷读原文补建、不虚报安全**；
    不阻塞只读命令，但 `ingest_questions(dry_run=False)` 与 `generate_questions(save=True)`
    fail-closed 拒绝落盘并提示 `lf holdout reindex`。
- 路径守卫（store._guard）：先 realpath 解析 `..` 与符号链接，再按**相对数据仓库根**的分量判断；
  仓库上级目录名含 holdout 不误拦；指向 holdout/ 的符号链接与 `..` 穿越均拦截。

## 4. 蓝图建模与最大余数槽位分配

- `build_blueprint`：默认仅 `source=="real"`（`include_seed` 纳入 seed），永远排除 gen 与 holdout。
  - 分值权重 `weights[c] = Σ score/m`（m 为该题知识点数），归一化和为 1；
  - 题量权重 `count_weights[c] = Σ 1/m`，归一化和为 1；
  - `types` 按题型分值归一化；`coverage_gaps` 为零权重知识点；样本 0 → `insufficient`，不覆盖文件。
- 生成槽位：蓝图分值权重投影到筛选子集并**重新归一化**（全 0 均匀）；
  **最大余数法**：`quota = w×count`，先取 floor，剩余名额按余数降序分配，**平局按知识点 ID 字典序**；
  槽位总和恰为 count。
- 约束满足：每槽位至多 60 次候选尝试；候选须过指纹去重（库内+批内+盲索引）与 `grading.verify`；
  连续撞重 ≥ 45 次判 `space_exhausted`。不足槽位按可行槽位（排除 no_template/space_exhausted）
  加权再分配（至多 3 轮），仍不足如实 `skipped`，绝不凑数。
- `stats`：`target_distribution / target_slots / actual_distribution`（多知识点按 1/m 分摊）、
  `allocation_deviation = {l1_distance, max_abs_deviation}`、`shortfall_reasons`、`skeleton_diversity`。
- 同 seed 严格可复现（`random.Random(seed)` + 确定性迭代序）；计算/SQL 答案全部实时调求解器。

## 5. Human Skill 效用与学习规划

### 5.1 经验与技能
- 经验条目：`kind ∈ {resource, method, tip, pitfall, insight}`、
  `evidence_level ∈ {high, medium, low, anecdotal}`，必填 title/summary/source/applicability，
  concepts 须在能力地图内；追加写 `packs/<pack>/experiences.jsonl`。
- 技能卡：`packs/<pack>/skills/<id>.json`，默认筛选 medium 及以上证据（或显式 experience_ids），
  每次 compile 追加递增版本，历史全保留；rollback 把目标版本复制为**新版本**追加，不删历史。

### 5.2 实证效用公式（确定性）
```
outcome_utility = 0.4·accuracy + 0.2·min(retention_days/30, 1)
                + 0.2·[transfer_ok] + 0.2·min(30/duration_min, 1)
技能综合效用 = mean(最近 5 次 outcome_utility)
状态：≥0.7 active；≥0.4 needs_revision；否则 deprecated
```
状态变化追加到 `learner/teaching-notes.md`。**不触碰 holdout/、model.CAUSES、判分标准、题目难度。**

### 5.3 build_study_plan(minutes)
1. FSRS-4.5（model.mastery）给出各知识点保持率 `r_now` 与状态；
2. 复习优先级 `= weight×(1−r_now) + 0.15×错因严重度 + 0.3×[weak]`，
   错因严重度 `= min(Σ CAUSES[cause]×n, 2)`；费用 `min(10+5×错题数, 25)` 分钟；
3. 新学按前置 DAG 的 Kahn 拓扑序（平局按 ID）；前置未掌握且不排在计划前面时跳过该知识点；
4. 预算内贪心：先复习/订正（按优先级），再新学（拓扑序，每个 25 分钟）；
5. 融合高证据（high/medium）前人经验（弱项相关优先）与 active 高效用技能推荐。
返回 `pack / minutes / prior_experiences / bottlenecks / recommended_skills / review_tasks / next_actions`。

## 6. 判分与验算口径补充（v0.3 修复后）

- choice：只取 ASCII A~Z 字母去重排序比对（列表答案、中文修饰语均规范化）；
- judge：字符串答案（"错"/"false"…）先经词表规范化再比对；
- SQL：语句切分与顶层 ORDER BY 判定在**字面量/注释掩码**后的文本上进行；
- `verify.pick` 支持点号嵌套路径（`dist.B`、`subnets.0.network`、`trace.6.cwnd`）；
- 含 verify 或 SQL 的题在 `Data.add_question` 落盘前强制验算，失败拒绝入库（所有入库路径共用）。

## 7. 计算机组成原理求解器（co_algos，v0.3 扩展）

### 7.1 co.ieee754(value/bits, precision, op, other)
- single=binary32（8 阶 23 尾，偏置 127）、double=binary64（11 阶 52 尾，偏置 1023）。
- 编码：精确有理数 `Fraction` 求规格化指数与尾数，量化用 **RNE**（`_rne`：余数 >½ 进、<½ 舍、=½ 取偶）；
  覆盖规格化、subnormal（阶码全 0）、±0、±Inf（阶码全 1 尾 0）、NaN（阶码全 1 尾非 0）、上溢→Inf。
- 解码：按字段还原精确值（single 值在 double 中精确可表示）。
- 加减：先各自舍入到目标精度，再对阶（小阶右移，sticky 由精确余数导出）→ 尾数加减 → 规格化 → RNE → 编码；
  特殊值：NaN 传播、Inf−Inf→NaN、异号相消得 +0（−0+−0 得 −0）。与 `struct.pack('>f'/'d')` 逐位对拍。

### 7.2 co.booth(multiplicand, multiplier, bits, algo)
- booth：n 位补码（含符号），n 轮按 Q0Q-1（01 +M / 10 −M / 00,11 不变）算术右移，积 2n 位补码。
- original：n 位原码（1 符号 + n−1 数值），符号异或，{P,Q} 右移一位乘。
- restore：原码恢复余数除法，左移减除数，负则恢复商 0、否则商 1；商溢出/除零抛 ValueError；余数符号同被除数。

### 7.3 co.hamming(data_bits, parity, sec_ded, received_bits)
- 校验位在 1,2,4,… 号位（1 起编号），第 i 个覆盖位号第 i 位为 1 的位；r 满足 2^r ≥ k+r+1。
- parity even/odd 显式；odd 时 syndrome 各位取反。SEC-DED 总体校验位置于码字最前（0 号位）。
- 纠错：syndrome≠0 定位单比特错并翻转；SEC-DED 下 syndrome≠0 且总体校验通过 → 双错（不可纠）；
  syndrome=0 且总体校验失败 → 总体位自身错。全比特位单错遍历 + 全双比特对遍历验证。

### 7.4 co.cache(address_bits, cache_size, block_size, mapping, ways, addresses, policy, hit_time_ns, miss_penalty_ns)
- mapping direct（ways=1）/ full（ways=块数）/ set（N 路，ways 整除块数）；字节地址。
- offset=log2(块大小)，index=log2(组数)，tag=剩余位；FIFO/LRU 替换；AMAT=命中时间+失效率×缺失开销。

### 7.5 co.pipeline(instructions, forwarding)
- 5 级 IF/ID/EX/MEM/WB，单发射顺序；WB 前半写、ID 后半读（同拍可先写后读）。
- 无转发 RAW：`f_i ≥ f_j+3`（相邻 2 停顿）；有转发 ALU：`f_i ≥ f_j+1`（相邻 0 停顿），
  load：`f_i ≥ f_j+2`（load-use 相邻 1 停顿）。WAR/WAW 检测但顺序单发射下不停顿。
- 总周期=末条 WB；CPI=总周期/指令数；吞吐率=指令数/总周期；加速比=5n/总周期。

### 7.6 co.storage(mode, ...)
- expand：芯片数=(target_words/chip_words)×(target_bits/chip_bits)；字扩展组数→k-2^k 译码器；片内地址=log2(chip_words)。
- interleave：low 低位交叉启动间隔 max(bus, cycle/banks)，连续 words 字总时间=cycle+(words−1)×间隔；
  high 高位顺序=words×cycle；带宽=words×word_bits/总时间。

## 8. 编译原理求解器（compiler_algos，v0.3 扩展）

### 8.1 compiler.regex_dfa(regex, input, minimize)
- 支持 连接、`|`、`*`、`+`、`?`、`()`、`ε`；拒绝空分支（||、首尾 |、(|、|)）。
- Thompson NFA（ε 边）→ 子集构造 DFA（ε-闭包 + move，BFS 确定性编号）→ Hopcroft 最小化（按符号分裂块）。
- 最小化前后状态数不增、语言等价（随机串对拍）；input 给定时在最小 DFA 上判定匹配。

### 8.2 compiler.first_follow(grammar, start, factor=True)
- 文法 {非终结符: [产生式]}，空格分隔符号，ε/epsilon 为空；终结符=非键符号。
- 消除间接左递归（按 [start]+排序 代入）+ 直接左递归（引入 A'）；factor=True 再提左公因子。
- FIRST/FOLLOW 不动点迭代；SELECT(α)=FIRST(α)\{ε} ∪（ε∈FIRST(α) 时 FOLLOW(A)）。

### 8.3 compiler.ll1(grammar, start, input)
- 在**消除左递归但不提左公因子**的文法上判冲突（factor=False），同一非终结符 SELECT 相交即冲突。
- 预测分析表 table[A][t]=产生式号（冲突存列表）；栈分析逐步 trace，冲突格中止。

### 8.4 compiler.lr_slr(grammar, start, input)
- 增广 S'→S（0 号产生式）；closure/goto 构造 LR(0) 规范项目集族与 DFA（BFS 确定性编号）。
- LR(0) 表：归约对所有终结符；SLR(1) 表：归约仅对 FOLLOW(A)。同格移进+归约=移进-归约冲突，两归约=归约-归约冲突。
- 移进-归约栈模拟（状态栈+符号栈），冲突格中止。

### 8.5 compiler.dataflow_dag(tac, blocks, edges, registers)
- tac：基本块 TAC → DAG（叶=变量/常量版本，内部节点=运算；相同 (op,子节点) 复用 → 公共子表达式消除，
  重赋值产生新叶避免误复用）；输出优化 TAC（复用改拷贝）与消除计数。
- blocks+edges：活跃变量 IN/OUT 逆向不动点（OUT=∪后继 IN，IN=use∪(OUT−def)）；
  干涉图=各程序点同时活跃变量两两干涉（含 def 点与块入口/出口团）；registers=k 时回溯精确 k-着色（>24 节点 DSATUR 上界）。

## 9. 新学科接入指纹与生成（pipeline）

- `_canon_args` 新增：co.pipeline 寄存器按首现重命名；compiler.regex_dfa 字母表双射重命名（含 input）；
  compiler.first_follow/ll1/lr_slr 非终结符（start 优先）与终结符双射重命名；compiler.dataflow_dag TAC 变量/块名重命名。
  重命名同构判重、结构/数值变化可分。
- TEMPLATES：co 7 类可验算（ieee754 编/译/加减、booth、hamming、cache、pipeline、storage）+ 非计算变体；
  compiler 6 类可验算（regex_dfa、first_follow、ll1、lr_slr、dataflow DAG、dataflow 活跃变量）+ 非计算变体。
- 蓝图槽位/最大余数/再分配/同 seed 复现/count=100 压力机制与 §4 一致；co、compiler 均 100 题零重复、100% 过验算。

## 10. v1.0 数据结构 / 规范标号 / 校准 / 检索 / 自检

### 10.1 六科算子总览（REGISTRY 共 58 个确定性求解器）
- **os**：page_replace、cpu_sched、banker、disk_sched、deadlock_detect、page_addr、seg_addr、file_alloc、io_sched 等。
- **db**：closure、keys、decompose_3nf、serializable、sql 执行/重写、关系代数、范式判定、证明器。
- **cn**：routing（Dijkstra/Bellman-Ford）、crc、hamming_cn、subnet/VLSM、tcp_packet_des、sliding_window、csma_cd。
- **co**：ieee754、booth、hamming、cache、pipeline、storage（RAID）、浮点加减。
- **compiler**：regex_dfa、first_follow、ll1、lr_slr、dataflow_dag、活跃变量/寄存器分配。
- **ds**（v1.0 新增 8 个）：ds.avl、ds.rbtree、ds.btree、ds.kmp、ds.huffman、ds.mst_aoe、ds.shortest_flow、ds.sort_trace。

### 10.2 ds 八求解器口径
- **ds.avl**：插入/删除全 LL/RR/LR/RL 旋转显式记录；每步 `_avl_check` 强制 |bf|≤1 与 BST 序；中序/层序/平衡因子轨迹。
- **ds.rbtree**：NIL 哨兵 + CLRS 插入/删除双黑修复全分支；每步校验红黑 5 性质。
- **ds.btree**：CLRS 最小度 t=ceil(m/2)（maxk=2t-1, mink=t-1）；B/B+ 插入分裂、删除借位/合并；B+ 叶删除后刷新分隔键。
- **ds.kmp**：前缀函数 pi 做标准匹配（正确含重叠），next[0]=-1 口径与修正 nextval；比较计数；与 str.find 全位置一致。
- **ds.huffman**：堆 (weight,seq,node) 确定性平局；WPL=Σ权重×码长；前缀无关 + 编解码可逆校验。
- **ds.mst_aoe**：Prim/Kruskal MST（切分性质校验）；AOE 拓扑 ve/vl/e/l 关键路径（有环抛 ValueError）。
- **ds.shortest_flow**：Bellman-Ford（负环提取）/Floyd/Dinic；Dinic 校验最大流=最小割。
- **ds.sort_trace**：insertion/shell/heap/quick/merge/radix 逐趟序列 + 精确比较/移动计数（快排取首元素枢轴）。

### 10.3 规范标号（canonical.py）
- 图：Weisfeiler-Lehman 颜色细化（须达稳定不动点）+ 个体化-回溯最小邻接编码；marks 保持 source/sink 角色优先个体化。
  顶点任意置换（含对称自同构、多边权）命中同一编码；非同构绝不碰撞。审计：1000 置换不变 0 失败、500 非同构对 0 碰撞。
- 树：AHU 规范编码（有根 canonical_tree / 无根 canonical_undirected_tree 取所有根最小）。
- 修复记录：simulate_schedule 策略 rng 种子原用 `hash(strat)`（PYTHONHASHSEED 随机化）→ 改 `zlib.crc32`，保证跨进程/跨解释器同种子确定性。

### 10.4 IRT 校准对比（calibration_benchmark.json，5 种子）
| 模型 | max b-RMSE | max ECE | 阈值 | 结论 |
|---|---|---|---|---|
| 1PL Rasch | 0.0484 | 0.0064 | RMSE<0.06, ECE<0.04 | 通过 |
| 2PL | 0.0560 | 0.0050 | RMSE<0.06, ECE<0.04 | 通过 |
- Elo 基线与 IRT θ 相关系数 0.9852；冷启动（全对/全错/小样本）L2 收缩 b∈[-2.829,2.829] 全有限。
- 盲测零读取（n=2000）：MAE 0.4403 / RMSE 0.4698 / Brier 0.2207 / ECE 0.0225 / 保守分 0.4856；holdout 原文读取违规 0。

### 10.5 检索对比（retrieval_benchmark.json，64 查询 / 30 文档）
| 方法 | MRR@10 | NDCG@10 | Recall@10 |
|---|---|---|---|
| 基线 BM25（朴素分词） | 0.5312 | 0.5193 | 0.5156 |
| BM25+ 高级分词（δ 下界） | 1.0000 | 0.9880 | 0.9844 |
| 多源 RRF | 0.9766 | 0.9707 | 0.9844 |
- BM25+ 与多源 RRF 均显著优于基线；高级分词支持中英文 + 驼峰/下划线/缩写；倒排索引带查询缓存（重建即失效）+ 空文档保护。

### 10.6 差分模糊与变异（v1.0）
- 模糊：reports/fuzz_final.json，39 模块 10880 组（含 ds 树 100–300 步混合操作、规范标号 1000 置换专项、最大流=最小割、KMP vs find、MST 切分、校准冷启动、检索 BM25+ 独立预言机）→ 0 反例。
- 变异：reports/mutation_v1_baseline.json（有效杀伤 0.6667）→ mutation_v1_final.json（298 变异体，257 杀伤，30 等价证明，11 超时，0 真实存活；各模块有效杀伤 1.0，总 1.0）。等价证明见 reports/equivalent_mutants.md §8。
