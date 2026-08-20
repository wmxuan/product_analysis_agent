# 竞品研究 Agent（Research Agent）

> 输入竞品名 → Agent 自主研究 → 输出带引用的 6 步拆解报告，研究成果沉淀为个人知识库。

## 快速开始（占位，M6 完善）

```bash
# 1. 克隆仓库
git clone <repo-url> && cd agent-research

# 2. 复制配置并填写 API Key（或留空进入 mock 模式）
cp .env.example .env
#   填写 DEEPSEEK_API_KEY / EMBEDDING_API_KEY

# 3. 一键安装
bash install.sh

# 4. 一键启动（M5 后完整）
bash start.sh
```

> 无 API Key？设置 `MOCK_MODE=true` 即可用内置样例数据体验完整 UI，零成本。

## 文档

- [产品需求文档 PRD v1.0](./竞品研究Agent_PRD_v1.0.md) —— 需求基准，开发与验收依据
- [文档索引](./docs/README.md) —— 链接到 PRD / 架构 / 里程碑

## 配置

见 [.env.example](./.env.example)，全部配置项含中文注释。

关键项：

| 项 | 说明 |
|---|---|
| `DEEPSEEK_API_KEY` | DeepSeek API Key（空则 mock 模式） |
| `EMBEDDING_API_KEY` | Embedding 服务 Key（OpenAI 兼容） |
| `SEARCH_PROVIDER` | `duckduckgo`（免费）/ `serper` |
| `MOCK_MODE` | `true` = 全链路 mock（无 Key 可开发/体验） |

## 开发（backend）

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest            # 运行测试
ruff check backend/   # 代码检查
```

## 成本透明（BYOK）

跑一个 standard 档竞品研究约 **1 元以内**（DeepSeek 计费，BYOK 用户自付）。
依据：单次约 40-60 次 LLM 调用，输入约 150K + 输出约 60K token；
按输入 1.5 元/百万、输出 4.5 元/百万估算。

> 声明：搜索时关键词会发送给搜索服务商（duckduckgo/Serper）。

## 目录结构

```
agent-research/
├── backend/
│   ├── app/
│   │   ├── infra/      # 基础设施（M1）
│   │   ├── agent/      # Agent 核心（M2-M3）
│   │   ├── api/        # FastAPI 路由 + SSE（M4）
│   │   └── schemas/   # 数据模型（M4）
│   ├── tests/          # 测试（M1 起）
│   ├── scripts/        # 冒烟/评测脚本
│   └── pyproject.toml  # 在根目录（见根 pyproject.toml）
├── frontend/           # React 前端（M5）
├── eval/               # 评测集（M6）
├── data/               # 运行时数据（gitignore）
├── docs/               # 文档索引
├── .env.example        # 配置模板
├── install.sh          # 一键安装
├── start.sh            # 一键启动（M5 后完整）
└── docker-compose.yml  # M6 完善
```

## 里程碑

| M | 内容 |
|---|---|
| M0 | 项目工程化初始化（本阶段） |
| M1 | infra 骨架（config/db/llm/search/fetch/embedding） |
| M2 | Agent 核心模块（intent/planner/tools/rag/memory/task/qc） |
| M3 | 核心闭环（executor/freshness/writer/sse） |
| M4 | API + SSE + 任务管理 |
| M5 | 前端 React 三页面 |
| M6 | 打包 + 评测 + 分发 |

## License

MIT
