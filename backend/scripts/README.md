# scripts

运行脚本目录（M3/M6 逐步填充）：

| 脚本 | 阶段 | 用途 |
|---|---|---|
| `smoke.py` | M3 | CLI 冒烟：跑通一次 Agent 闭环，输出 6 节报告 |
| `eval.py` | M6 | 评测集回归：跑 `eval/dataset/*.json`，对比基线指标 |
