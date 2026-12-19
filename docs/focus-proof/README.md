# LF-focus 验证证据

## 实际结果

- 修前：18 项中 4 项失败，分别是 Enter / Space 的 Q5→Q6、Q2→Q1。`activeElement` 从导航按钮掉到 `BODY`。
- 修后：18 项全部通过。上述边界切题后焦点为可见的 `H2#cards-question`，上一题 / 下一题仍保留原生 `disabled`。
- 两种按键均覆盖：正反边界、中间前进后退、离开首末题、题号直选到首题 / 末题 / 中间题。非边界导航保持原按钮焦点，题号直选保持所选题号按钮焦点。
- 使用 `tests/test_cards.py` 同样的 `TemporaryDirectory`、`serve(Path(td) / "lab")` 和 Playwright `channel="chrome"`；浏览器阻断非本地测试服务请求，无真实学习库。
- 构建和原 Cards 回归均通过；Vite 仅提示 JS chunk 超过 500 kB，无构建错误。
- `src/learnforge/ui/dist` 已同步到 `desktop/learnforge/ui/dist`，逐文件 SHA-256 与文件名集合一致。未修改现有发行包。

## 证据

- [修前 activeElement 记录](before/active-elements.json)：18 项，各含按键前后状态和截图路径。
- [修后 activeElement 记录](after/active-elements.json)：18 项，各含按键前后状态和截图路径。
- [修前 Q5→Q6，焦点掉到 body](before/enter-next-q5-q6-after.png)
- [修后 Q5→Q6，焦点在标题](after/enter-next-q5-q6-after.png)
- [修后 Q2→Q1，Space](after/space-previous-q2-q1-after.png)
- [原 Cards 回归的新截图](cards-regression.png)

共保存 72 张键盘测试截图，另有 1 张原 Cards 回归截图。

## 执行命令

均在项目根目录执行：

```sh
# 修改 Cards.tsx 前执行，预期退出码 1，实际为 4 项边界焦点失败。
LF_CARDS_FOCUS_PHASE=before PYTHONPATH=desktop python3.14 tests/test_cards_focus.py

# 修改后执行，退出码均为 0。
npm --prefix web run build
# 构建后先备份并同步 UI dist，再运行：
PYTHONPATH=desktop python3.14 tests/test_cards_focus.py
LF_CARDS_SCREENSHOT=docs/focus-proof/cards-regression.png PYTHONPATH=desktop python3.14 tests/test_cards.py
```

原 Cards 回归通过：隐藏答案、草稿恢复、4/5 评分、解析、模拟 AI 批改、移动布局、重置。

## 修改与备份

- [Cards.tsx](../../web/src/components/Cards.tsx)
- [test_cards_focus.py](../../tests/test_cards_focus.py)
- [修前备份](../../desktop/.build/focus-before/)：原组件、原 Cards 测试、两份原 UI dist；`desktop-dist-at-sync` 保留同步时移出的原桌面构建目录，没有删除原构建文件。

未遇权限限制；未委派，未下载依赖。
