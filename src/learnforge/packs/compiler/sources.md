# 资料卡：编译原理

- 主教材（假设，待作者确认）：陈火旺《程序设计语言编译原理》第3版，国防工业出版社；
  参考 Aho 等《编译原理》（龙书）。版本与页码未核对前不引用具体页码，讲解以验算器 trace 为准。
- 口径说明：正则支持 连接/|/*/+/?/()/ε；DFA 子集构造 + Hopcroft 最小化；
  FIRST/FOLLOW/SELECT 不动点；LL(1) 在消除左递归后的原文法上判冲突；
  LR(0)/SLR(1) 规范项目集族与分析表；TAC DAG 公共子表达式消除、活跃变量不动点、图着色可行性，
  见 `verifiers/compiler_algos.py` 与 docs/ALGORITHM_SPEC.md。
- 拿到往年真题后：lf ingest 入库，最新一套 lf holdout add compiler 锁成盲测卷。
