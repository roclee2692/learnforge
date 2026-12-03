# LearnForge v1.0

一个**本地优先、数据与宿主分离、结合 Human Skill Engine 的个人终身学习与技能演进引擎**（Python >= 3.11，核心运行依赖仅 `pyyaml>=6`，无 PyYAML 时自动切换纯标准库回退解析器）。

同一核心引擎同时驱动 **CLI（`lf`）**、**MCP 服务（`lf mcp`）** 与 **本地网页（`lf serve`）**，所有学习数据以普通 YAML / JSONL / Markdown 文件保存在本地，不绑定任何模型或平台。

## 核心能力

1. **六学科 66 个确定性验算器（能算的不让模型猜）**
   - 内置 `os`（操作系统）、`db`（数据库原理，含双数据集 SQLite 实跑判分）、`cn`（计算机网络）、`co`（计算机组成原理）、`compiler`（编译原理）、`ds`（数据结构与算法）六套学科包与诊断卷。
   - 默认 `lf init-data` 安装 `os`、`db`（共 40 题，保持 v0.2 向后兼容），可通过 `--packs os,db,cn,co,compiler,ds` 按需安装全部六科。
2. **真题预检、同构去重、蓝图分配与参数化出题**
   - `lf ingest`：Schema、知识点、同构指纹查重、盲测防撞与确定性验算预检，支持原子落盘（默认 `dry-run`）。
   - `lf dedup`：支持实体重命名不变性（进程名/属性字母/节点标签同构归一）与快照倒排索引加速。
   - `lf blueprint`：分值权重与题量权重双口径统计，排除生成题与盲测卷。
   - `lf gen`：投影重归一化 + 最大余数法槽位分配，生成 100% 通过验算的新题并附带 2~3 级提示，默认不泄露答案。
3. **Human Skill Engine（通用任意领域学习与技能进化）**
   - `lf init <pack> --name <名称> --domain <general|exam|growth>` 支持任意学科与技能领域。
   - `lf skill add-exp / compile / feedback / rollback / plan`：前人经验检索 → 证据筛选 → 版本化技能封装与无损回滚 → 0~1 确定性实证效用演进 → 融合 FSRS-4.5、前置 DAG、错因严重度与技能库的学习规划。
4. **Google NotebookLM 可插拔离线适配**
   - `lf notebooklm export <pack>`：导出知识地图、筛选前人经验、个人技能卡、教材目录与脱敏错因摘要（Markdown + `manifest.json`，零盲测读取、密钥自动脱敏）。
   - `lf notebooklm import <pack> <path>`：将 NotebookLM 导出的研读指南/FAQ（JSON/JSONL/Markdown）校验去重回流至 `experiences.jsonl`。
   - `lf notebooklm status [--mode offline|cli]`：离线优先，外部 CLI 不可用时优雅回退。
5. **CLI / MCP / Web 三端状态闭环与强安全隔离**
   - 盲测卷 `holdout/` 仅限 `lf holdout` 授权命令访问；非授权路径通过单向哈希索引防撞，零打开盲测原文；索引缺失/损坏/过期时写盘 fail-closed。
   - 本地网页支持**明暗主题自适应**（默认跟随系统/MCP 宿主深浅色，顶栏一键切换自动/深色/浅色并记忆），内置「复习面板」「蓝图与出题」「真题预检」「技能与 NotebookLM」四个联动界面；无 API Key 时自动生成可复制提示词，严禁从配置文件读取明文 `api_key`。

## 快速开始

```bash
# 1. 安装（可编辑模式）
pip install -e .

# 2. 初始化隔离数据仓库（默认 os + db；可加 --packs os,db,cn,co,compiler,ds 安装全部六科）
LF_DATA=./my-learnforge-data lf init-data ./my-learnforge-data --packs os,db,cn,co,compiler,ds

# 3. 验算全库内置可验算题 & 运行形式化自检
LF_DATA=./my-learnforge-data lf verify
LF_DATA=./my-learnforge-data lf selftest

# 4. 按蓝图参数化出题（默认不输出答案）
LF_DATA=./my-learnforge-data lf gen cn --count 5 --seed 42

# 5. 生成 Human Skill 学习计划 & 导出 NotebookLM 离线知识包
LF_DATA=./my-learnforge-data lf skill plan os --minutes 60
LF_DATA=./my-learnforge-data lf notebooklm export os

# 6. 启动本地网页端（支持深/浅色自动适配与一键切换）
LF_DATA=./my-learnforge-data lf serve --port 8765
```

## 离线测试

```bash
PYTHONPATH=src python3 -B -m unittest discover -s tests -v
```

## 文档索引

- 架构总览：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 算法与公式规格：[docs/ALGORITHM_SPEC.md](docs/ALGORITHM_SPEC.md)
- 出题、去重与蓝图规格：[docs/GENERATION_SPEC.md](docs/GENERATION_SPEC.md)
- 缺陷审计与修复清单：[docs/CHANGELOG_AUDIT.md](docs/CHANGELOG_AUDIT.md)
- 历史设计决定：[docs/decisions.md](docs/decisions.md)
