"""竞品研究 Agent 后端应用包。

模块划分（与里程碑对应）：
- infra/   : 基础设施（config/db/llm/search/fetch/embedding）—— M1
- agent/   : Agent 核心（intent/planner/tools/rag/memory/task/qc）—— M2-M3
- api/     : FastAPI 路由与 SSE —— M4
- schemas/ : Pydantic 数据模型 —— M4
"""

__version__ = "0.1.0"
