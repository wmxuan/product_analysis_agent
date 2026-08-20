# 项目文档索引

> 本目录是项目文档入口，链接到工作目录中的源文档。

## 源文档

| 文档 | 位置 | 说明 |
|---|---|---|
| 产品需求文档 (PRD) v1.0 | [../竞品研究Agent_PRD_v1.0.md](../竞品研究Agent_PRD_v1.0.md) | 需求基准，开发与验收依据 |
| 产品逻辑总览 | （待补充） | 叙事性产品说明 |
| 技术架构 | （待补充） | 技术方案设计 |
| 里程碑与学习映射 | （待补充） | 实施计划 |

## 目录说明

| 目录 | 阶段 | 用途 |
|---|---|---|
| `backend/app/infra/` | M1 | 基础设施（config/db/llm/search/fetch/embedding） |
| `backend/app/agent/` | M2-M3 | Agent 核心（intent/planner/tools/rag/memory/task/qc） |
| `backend/app/api/` | M4 | FastAPI 路由 + SSE |
| `backend/app/schemas/` | M4 | Pydantic 数据模型 |
| `backend/tests/` | M1 起 | 测试 |
| `backend/scripts/` | M3/M6 | 冒烟/评测脚本 |
| `frontend/` | M5 | React 前端 |
| `eval/dataset/` | M6 | 评测集（golden 基准） |
| `data/` | 运行时 | SQLite/日志（gitignore，不入库） |
