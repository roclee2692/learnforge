# LearnForge 确定性出题、去重与蓝图分配规格（GENERATION_SPEC）

## 1. 同构指纹与高速查重（`pipeline.py`）

- **`exact_hash`**：对题干、选项与关键参数执行 NFKC 全半角、空白、标点规范化后的 SHA-256。
- **`param_hash`**：剥离表层实体命名差异（进程名 `A/B/C ↔ P1/P2/P3`、函数依赖属性字母双射重命名、网络节点标签规范化）后的结构与数值同构哈希。
- **`skeleton_hash`**：由 `pack`、`type`、`concept` 与验算器名构成的题型骨架标识，仅用于多样性统计，**不单独作为判重拒绝条件**。
- **倒排快照缓存索引**：按 `bank/*.jsonl` 文件快照 `(name, size, mtime_ns)` 缓存 `exact_map`、`param_map` 及非计算题词元倒排表，实现 O(1) 精确/同构判重与亚毫秒级 Jaccard 近重过滤。

## 2. 旧版盲测卷与五态防撞索引协议

- 仅 `lf holdout add` 与 `lf holdout reindex [pack]` 允许读取 `holdout/*.jsonl`，并向 `holdout_index/<pack>.json` 写入单向哈希摘要与文件系统元数据签名（不含题号、题干、参数、答案）。
- 非盲测操作只读索引与目录元数据，准确判定五态：`none`、`fresh`、`missing`、`corrupt`、`stale`：
  - `none` / `fresh` → `holdout_verified=True`；碰撞时 `duplicate=True, holdout_collision=True, matched_ids=[]` 且原因零泄露。
  - `missing` / `corrupt` / `stale` → `holdout_verified=False`；普通读/练命令正常，所有写盘路径（`ingest_questions(..., dry_run=False)`、`generate_questions(..., save=True)`、`service.add_question`）一律 **fail-closed 拒绝写盘**并提示运行 `lf holdout reindex`。

## 3. 分值/题量蓝图与最大余数槽位分配

- `build_blueprint` 默认仅统计 `source == "real"`（`include_seed=True` 纳入 `seed`），严禁纳入 `gen` 与 `holdout/`。
- 区分分值权重 `weights`（多知识点均摊 `score / m`）与题量权重 `count_weights`（多知识点均摊 `1 / m`）；零样本时返回 `source="insufficient"` 且绝不覆盖原 `blueprint.yaml`。
- `generate_questions` 将权重投影到过滤子集并重归一化，采用确定性 **最大余数法（Largest Remainder，平局按知识点 ID 字典序）** 分配整数槽位；缺口按可行槽位再分配，耗尽则如实计入 `skipped` 与 `shortfall_reasons`。
- 每道生成题自动附带按验算器/题型定制的 2~3 级 `hints`，所有计算题与双数据集 SQL 题 100% 通过 `grading.verify` 后方能进入结果集。
