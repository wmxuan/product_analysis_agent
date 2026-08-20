"""agent 模块：Agent 核心组件（M2-M3 实现）。

组件（对应 PRD §4.1 五大组件）：
- intent   : 意图识别（轻量模型，JSON mode）
- planner  : 规划（生成搜索关键词队列）
- tools    : 工具集（web_search/web_fetch/db_upsert/db_search/note_add/report_write）
- rag      : 检索增强（动态库 + 静态库双模式）
- memory   : 记忆（工作记忆 + 长期知识，防重复抓取）
- task     : 任务状态机（PENDING→...→DONE）
- qc       : 质检（引用校验 / 幻觉拦截 / 覆盖度门禁）
"""
