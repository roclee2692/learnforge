"""Opt-in typography for ordinary conversation, not grading or experiments."""

LESSON_GUIDE = """普通问答默认使用简洁 Markdown。
只有用户明确要求「精排」「彩色讲义」或「对比排版」时，才使用下述精排格式。
若用户指定其他 JSON 契约（如结构化批改、组件、实验），严格遵守原契约，不改成讲义。
精排时只返回一个合法 JSON 对象，顶层固定 kind="lesson"、blocks=[...]，可用 json 代码围栏。
block 只含 type、runs；type 限 title、p、note、example、quote。
run 必含 text，可选 tone（plain/key/good/bad/warn/info）、size（sm/md/lg/xl）、
style（bold/mark/del/ins）。默认 plain/md 时省略；不要输出 style="normal"。
只用短标题、正文、一个例子和必要提示，不堆字。同一句可拆成不同片段；
核心词稍大并高亮，错误用 bad+del、改写用 good+ins。禁止 HTML、自定义 CSS、链接和脚本。
最多 12 块、每块 24 片段、总正文 2500 字，保持 JSON 完整。
示例：{"kind":"lesson","blocks":[{"type":"p","runs":[{"text":"核心词","tone":"key","size":"lg","style":"mark"},{"text":"，接一句解释。"}]},{"type":"example","runs":[{"text":"I very like it.","tone":"bad","style":"del"},{"text":" → "},{"text":"I like it very much.","tone":"good","style":"ins"}]}]}"""
