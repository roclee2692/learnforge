# LearnForge 3.8.1 排版验收

## 交付与体验

- 成品：[LearnForge-Typography.app](../dist/LearnForge-Typography.app)，使用现有 `desktop/.venv` 和 `desktop/build.py`，从独立目录 `desktop/.build/type-package-final` 构建。
- 改前备份：`desktop/.build/type-before`。既有 `desktop/release` 未参与写入；原 `dist` 五个文件逐项 SHA-256 核对未变。未覆盖任何旧发行包。
- 进入「AI 学习会话」，输入区上方点击 **一键精排示例**。无需连接 API，使用与 AI 回复完全相同的 `LessonText` 渲染器。标题与正文明确标为离线示例，不计成绩、不发送对话。
- 连接模型后，在「普通对话」中输入 `请用精排讲解德语 Tier 和 Tür`。这是普通 `mentor.handle` 的真实提示词接入，不是仅靠前端识别关键词。普通问答仍默认 Markdown；实验、world、life、追问、辩论、连接探测不附加精排指令，其他结构化输出契约优先。

## 审查与集成

按 `desktop/.build/type5.jsonl` 的 id 读取 response，先作为不可信源码审查、精简与修正，再构建和运行通过审查的实现；没有直接执行 response 或再派单。

| 提交 | 保留与修正 |
|---|---|
| type-1 | 保留受限 schema、字段枚举、对象检查及大小上限；添加短版离线示例。 |
| type-2 | 保留语义化片段渲染，复用类型而非重复定义；支持两种顶层字段顺序的流式等待。全条引用/质疑转为可见纯文本，保留用户选区。 |
| type-3 | 保留作用域内字号、色彩、高亮、红删绿改、引文与例子样式；沿用主题变量。去掉删除文字透明度，增加聊天区可见按钮。 |
| type-4 | 删除未被使用的冗长 Python 示例，精简指令，双端同名文件一致；真实接入 mentor 且限定普通非特殊模式。 |
| type-5 | 原测试默认本地模拟却等待 mentor，无法证明接入。改为真实聊天 UI → 本地 HTTP → 真实 mentor.handle → mock rpc；补安全、引用、流式及回归。 |

德语示例采用常见的元音化词尾读法 `Tier [tiːɐ̯]` / `Tür [tyːɐ̯]`，单音节不额外标重音。删去词面前的重音符号、“不可卷舌”的绝对化说法及无关错误读音，说明地域变体。核心只讲 `iː` 舌位与收圆双唇得到 `yː`。

## 验证结果

以下均在临时学习库运行，没有访问真实库或系统钥匙串。模型调用使用固定虚构凭据和本地桩，不连接真实模型服务、不产生 API 费用。

| 命令 / 检查 | 结果与证据 |
|---|---|
| `npm --prefix web run build` | PASS，TypeScript 与 Vite 构建完成。`desktop/.build/lesson-build.log` |
| `PYTHONPATH=desktop python3.14 tests/test_lesson.py` | PASS，Chrome 实际聊天入口、真实 mentor.handle 的模拟模型精排回复、全条引用/质疑与选区、Markdown、坏 JSON 文本恢复、XSS、离线示例、GenUI。`desktop/.build/lesson-test.log` |
| 同一测试的流式检查 | React 实际渲染器逐个测试完整示例的所有未完成前缀，覆盖 kind-first / blocks-first、完整与带围栏 JSON、普通 Markdown/代码块；协议说明中的内嵌 JSON 不被误吞。浏览器还实际运行本地模拟逐字生成。 |
| 主题与布局 | Chrome 1280×900 深浅色、390×844 手机；字号不同、文字颜色不同、底纹、删除线、下划线均经 computed style 断言；文档与讲义横向溢出均为 0。详见 [结构化测试结果](lesson-test-results.json)。 |
| `PYTHONPATH=desktop python3.14 tests/test_cards_focus.py` | PASS，18 个 Enter/Space 边界、中间、直接跳题场景。焦点源码与备份逐字节相同。[焦点证据](focus-proof/after/active-elements.json) |
| `PYTHONPATH=desktop python3.14 tests/test_dialogue.py` | PASS，旧对话选区、草稿、引用、笔记、追问、反思、重启恢复、跨会话。`desktop/.build/lesson-dialogue.log` |
| `PYTHONPATH=desktop python3.14 tests/test_cards.py` | PASS，隐藏答案、草稿恢复、4/5 判分、解析、模拟模型结构化批改、手机、重置。`desktop/.build/lesson-cards.log` |
| `PYTHONPATH=desktop python3.14 tests/test_guidance.py` | PASS，11 项策略检查。`desktop/.build/lesson-guidance.log` |
| `PYTHONPATH=desktop python3.14 tests/probe.py` | PASS，离线模型契约、三种模式、6 个危险表达式、实验参数、预测验证、结果引用追问和目标草稿。仅更新普通模式提示词的精确契约断言，改前已备份。`desktop/.build/lesson-lab.log` |
| 双端同步 | `verify_learnforge_sync` PASS；src 与 desktop 包一致。旧哈希静态资产不删除，新 index 指向本次新资产。 |
| `dist/LearnForge-Typography.app/Contents/MacOS/LearnForge --check` | PASS，最终交付路径原位运行，覆盖桌面启动、本地访问、9 学科包、答题卡、life/world 与学习进度重启恢复。`desktop/.build/lesson-app-check.log` |

### 截图

- [浅色](lesson.png)
- [深色](lesson-dark.png)
- [390px 手机](lesson-mobile.png)

已查看截图：同一句内字号、强调色、底纹和红删绿改可辨，手机无横向溢出。手机聊天正文可纵向滚动，输入区和示例按钮保持可达。

### 安全与回退

只渲染白名单枚举对应的 React 文本节点与语义标签，不使用 `innerHTML`、执行器、自定义 CSS 或模型提供的 URL。`<img onerror>` / `<script>` 作为文字显示，DOM 无对应元素，脚本未执行。拒绝未知属性、非法枚举、原型字段和超限结构。

格式损坏的讲义只恢复 `text` 字符串；无可恢复正文时显示重新生成提示。普通文本继续使用原 Markdown。全条引用与质疑没有裸协议 JSON，选区引用保持所选原文。

## 修复与遗留

- 补测首次失败来自测试转译器未启用 `esModuleInterop`，不是产品故障；修正测试配置后，完整排版测试重跑通过。
- Vite 有单 JS 超过 500 kB 的体积警告（本次约 540.16 kB，gzip 179.21 kB），不影响构建。本次未扩大到拆包重构。
- 未调用真实远程模型，真实供应商是否始终遵循精排 JSON 契约不在离线验证范围；异常输出已有安全回退。
- 本次不新增 Windows/Linux 发行包，不做公证或对外发布；只交付独立 macOS app。

文件哈希与保护核对：[lesson-integrity.json](lesson-integrity.json)。
