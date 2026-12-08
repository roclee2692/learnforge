---
name: lf-plan
description: LearnForge 规划学科包。用户说“我要备考 XX”“新建一门课”“我有教材/目录/往年题”“导入试卷”“设置考试日期/范围”时使用。把学习目标编译成学科包：能力地图（知识点与前置）、考点权重、资料卡、题库和盲测卷，并定好验收标准。
---

# lf-plan：把学习目标编译成学科包

学科包在数据仓库的 `packs/<pack>/`：

| 文件 | 内容 |
|---|---|
| `pack.yaml` | 目标、模式（exam / growth）、考试日期、教材、老师划的范围 |
| `map.yaml` | 能力地图：章节 → 知识点（id、名字、prereq 前置） |
| `blueprint.yaml` | 考点权重 `weights`（相对值，引擎会归一化）、题型分值 `types`、来源 `source: estimate/real` |
| `sources.md` | 资料卡：来源、可信度、对应知识点；“前人踩过的坑”单独列 |
| `datasets/` | SQL 题的判分数据集（至少两个：教材样例 + 边界数据） |

已经有 `os`（操作系统）、`db`（数据库原理）、`cn`（计算机网络）、`co`（计算机组成原理）、`compiler`（编译原理）与 `ds`（数据结构与算法）六个内置包。新课或任意通用技能领域：`lf init <pack> --name <课程名> --domain <general|exam|growth>`。

## 前人经验、技能沉淀与 NotebookLM 研读（Human Skill）

1. 先收集前人经验、优质资源、技巧与避坑教训：`lf skill add-exp <pack> --file <exp.json>`（`kind` 取 `resource/method/tip/pitfall/insight`，`evidence_level` 取 `high/medium/low/anecdotal`）。
2. 把高/中证据经验封装为个人可执行技能卡：`lf skill compile <pack> --file <skill.json>`，通过 `lf skill feedback` 实测效用、`lf skill rollback` 无损回滚。
3. 需要多源研读时导出离线知识包给 Google NotebookLM：`lf notebooklm export <pack>`（零盲测泄露、密钥自动脱敏），研读后用 `lf notebooklm import <pack> <path>`（默认 dry-run，加 `--save` 入库）回流经验。

## 先问清楚（只问缺的）

考试日期、教材（书名版本）、老师划的范围、有没有往年题。拿到一个就落一个：

```bash
lf pack os set exam_date 2027-01-10
lf pack db set textbook "王珊《数据库系统概论》第六版"
```

## 有教材时：目录比全文先用

1. `lf book add <pack> <教材.pdf> --offset <PDF页码与书上页码之差>` 导入，按页存文字。
2. `lf book toc <pack>` 看 PDF 书签目录。没有书签就让用户拍目录页，你直接看图读出来。
3. 按目录对齐 `map.yaml`：章节名和顺序跟用户的教材一致，知识点 id 已经被题库引用的**不要改名**，只改 `name` 或新增。
4. 讲解时 lf-teach 用 `lf book find <pack> "<术语>"` 检索页码。返回“扫描版”警告时，先让有视觉的模型把页面转成文字，存成 .md 再 `lf book add`。

## 有往年题时

1. 试卷是图片或扫描 PDF：直接用你的视觉能力读，逐题切开，写成题目 JSON（`source: "real"`，带 `concept`、`type`、`score`、`stem`、`answer`、来源年份 `origin`）。
2. **切完给用户确认一遍**（题目边界、题型、分值、答案）。这一步错了后面全错。
3. 确认后入库：`lf q add --jsonl --file <切好的题.jsonl>`。计算题配上 `verify`，入库时会自动验算。
4. **留一套最新的不练，作为盲测卷**：`lf holdout add <pack> <那套题.jsonl>`。之后你不再读这套题，也不再看 `holdout/` 目录。
5. 按真题重新估 `blueprint.yaml` 的权重（统计每个知识点的分值占比），把 `source` 改成 `real`。

## 没有往年题时

用教材章节和课后题代替：权重按章节篇幅和常见考法估（`source: estimate`），并在 `sources.md` 写明是估计。

## 验收标准

- 考试模式：盲测卷分数（`lf holdout run <pack>`，用户本人在终端做）。练习分数和预测分都只是过程指标。
- 成长模式：能独立完成的项目和模拟面试表现。

## 不要做

- 不要读或改 `holdout/`；不要改错因词表；不要为了让预测分好看去调低权重。
- 改 `map.yaml` 时不要删除已被作答记录引用的知识点 id。

## v2.0 增量

- 规划前先取 `lf_briefing`（零上下文快照）与 `lf_diagnostics`（去偏趋势、错因收敛、最弱 Rubric 维度）；把“为什么现在学这个”建立在真实账本上。
- 技能卡是否继续用，交给 `lf_skill_ab` 的 `winner/inconclusive` 与 `keep/promote/needs_revision/deprecated`，不要凭感觉淘汰。
- 语块复习量来自 `lf_chunk_review` 的到期数；不推送、不催促。
