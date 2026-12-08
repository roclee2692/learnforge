# LearnForge v0.2

**简体中文** · [English](README_EN.md) · [Deutsch](README_DE.md)

**本地优先的学习引擎**：题库、作答、错因和笔记保存在你选择的目录中，换聊天宿主不必搬学习记录。程序负责客观判分、验算、记账和复习排序；AI 可用于讲解、引导和按评分细则批改主观题。首批学科包是操作系统（OS）和数据库原理（DB）。

## 五分钟上手：不需要模型账号

先安装 Git 和 uv，然后运行下列命令。项目声明 Python ≥ 3.11；示例选择 3.13。可选的 `book` 依赖用于读取带文字层的 PDF。这里是可编辑安装，请保留源码目录。

```bash
git clone https://github.com/roclee2692/learnforge.git
cd learnforge
uv tool install --python 3.13 -e '.[book]'
```

若找不到 `lf`，运行 `uv tool update-shell` 后重新打开终端。首次使用才运行 `lf init-data`：它会安装两套中文学科包和诊断卷，并重写用户级 LearnForge 配置（包括默认数据位置，已有全局模型设置也会被清除）。**已有数据请跳过初始化**，在原数据目录内运行，或用 `LF_DATA=/已有数据目录 lf where` 确认路径、再用同一变量启动网页。

```bash
lf init-data "$HOME/learnforge-data"
lf serve --open
```

打不开自动弹出的页面时，手动访问[单题试做](http://127.0.0.1:8765/?view=quiz&ids=os-seed-0001)。提交一道题，再打开「复习面板」，就能看到程序判分和记录的流程。默认只监听本机；端口被占用可用 `lf serve --open --port 8766`，并将链接端口改为 8766。按 Ctrl+C 停止服务。本文档有三种语言，界面与自带题目主要是中文。

## 一个引擎，一份数据，几种入口

| 入口 | 怎么开始 |
| --- | --- |
| 本地网页 | `lf serve --open`，无需聊天宿主 |
| 命令行 | `lf --help` 查看命令，`lf where` 查看当前数据位置 |
| MCP 聊天宿主 | 在支持本地 stdio MCP 的宿主中配置 `lf`（必要时填绝对路径），参数 `mcp`；[桌面扩展源文件](packaging/mcpb/)只启动已安装的引擎，不会自动安装。聊天内题卡取决于宿主支持，并非所有宿主都可用。 |

网页使用已配置的兼容模型接口时，讲解和主观题批改可能向该服务发送题目、作答或评分素材；未配置密钥时，可以先查看再复制提示词。在聊天宿主中，宿主也可能处理工具输出。**本地优先指数据存储和核心学习流程，不代表启用 AI 后所有内容都留在本机。**

## 学习流程与边界

- **先做再看。** 练习卡默认不显示答案；可按题目提供的提示逐步推进。两套诊断卷各 20 题、满分 100；主观题未批改不算自动完成。
- **先验算再讲解。** 计算题可调用验算器；SQL 判分实际执行课程包配置的 SQLite 样例，不证明所有数据或其他数据库上的语义等价。
- **用作答安排复习，不用复习分数预测成绩。** 作答和订正按事件记录；同一知识点同一天的练习合并计算。复习建议只在打开时给出，`--minutes` 是目标时长而非硬上限。面板上的掌握度是估计，不等于诊断卷实得分。
- **练习与考核分开。** 把有权使用的真题通过盲测流程留作独立作答，不放进练习题库。题目隔离依赖引擎的读写路径和宿主约束，不是系统级沙箱。v0.2 的题库导入会在写入后返回验算结果；不要把它当入库前的拦截。自动生成、去重和更强的盲测隔离是后续工作。

## 命令示例

以下是可按需单独运行的示例，不是一键安装脚本。考试日期那条会更新当前学科包设置；运行盲测前，先用 `lf holdout add os ./held-out-paper.jsonl` 导入单独准备的 JSONL 卷。请在终端独立作答，不把试卷交给聊天宿主。

```bash
lf today --minutes 60
lf stats --pack os
lf paper db
lf calc os.page_replace '{"frames":3,"refs":[1,2,3,1,4],"algo":"LRU"}'
lf sql db "SELECT Sname FROM Student WHERE NOT EXISTS (SELECT 1 FROM SC WHERE SC.Sno=Student.Sno AND Cno='1')" --dataset school_edge
lf pack os set exam_date 2027-01-10
lf book add os ./textbook.pdf --name os-textbook --offset 12
lf book find os "银行家算法" --json
lf holdout run os
```

教材导入示例采用你有权使用的带文字层 PDF。页码关系为「印刷页码 = PDF 阅读器页码 − 偏移」；示例 `12` 仅用于印刷第 1 页在阅读器第 13 页的情形。扫描件先做 OCR；用 `book find` 核对实际引文页码。自带考点权重为估计，可用你自己的教材和范围校准。

## 开发与项目资料

在源码目录执行以下命令；`lf verify` 检查当前数据目录中有验算入口的题，不等于测试了全部题目。

```bash
uv run --python 3.13 python -m unittest discover tests
lf verify --json
```

- [项目上下文与设计目标](CONTEXT.md) · [设计决定与历史接入记录](docs/decisions.md)
- [引擎源码](src/learnforge/) · [测试](tests/) · [练习](skills/lf-quiz/SKILL.md) · [讲解](skills/lf-teach/SKILL.md) · [复习](skills/lf-review/SKILL.md) · [备考规划](skills/lf-plan/SKILL.md)
- 学科包和资料卡：[操作系统](src/learnforge/packs/os/sources.md) · [数据库原理](src/learnforge/packs/db/sources.md)
