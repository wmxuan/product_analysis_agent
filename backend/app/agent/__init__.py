"""Agent 核心模块（M2）。

七个积木模块，各自可单测（mock LLM）：
- intent：意图识别
- planner：搜索规划
- tools：6 个工具注册表
- rag：双 scope 检索
- memory：工作记忆
- task：任务状态机
- qc：引用质检

M3 的 executor/writer/freshness 在本模块积木上组装。
"""
