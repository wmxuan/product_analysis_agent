# 竞品研究 Agent

> 输入竞品名 → Agent 自主研究 → 输出带引用的 6 步拆解报告，研究成果沉淀为个人知识库。

**功能亮点**：6 步框架报告（背景/方案/技术/决策/商业/风险）· 引用溯源（每条结论带来源 URL）· 个人知识库（跨任务复用）· 多轮反馈迭代（增量重写不重跑）· 新鲜度管理（复用/核查/刷新三策略）· 实时过程可视化（SSE 事件流）· 本地部署 BYOK。

GitHub 开源 · MIT · 本地部署 · 数据本地存储 · BYOK（自备 API Key）。

---

## 快速开始

两种方式，任选其一。

### 方式一：Docker（推荐，零环境配置）

```bash
git clone <repo-url> && cd competing_products_agent
docker compose up -d --build
```

浏览器打开 <http://localhost:8000>。首次进入默认 **demo（mock）模式**，可完整体验 UI（不耗 token）；如需真实研究能力，在「设置」页配置 DeepSeek Key 后切换 Agent 模式。

### 方式二：一键脚本（本地 Python + Node）

```bash
git clone <repo-url> && cd competing_products_agent
bash install.sh    # 创建 .venv + 装后端依赖 + 构建前端
bash start.sh      # 后台启动 → 自动打开浏览器
```

停止服务：`bash stop.sh`。

> 环境要求：Python ≥3.10（install.sh 自动探测）、Node ≥20（仅方式二构建前端需要；Docker 方式无需本地装 Node）。

---

## 首次使用引导

首次启动若未配置 Key，应用以 **demo（mock）模式**运行：

- 可完整体验三页面（研究 / 控制台 / 知识库）与全部交互（实时事件流、报告、反馈、确认）。
- 不调用真实 LLM / 搜索，**零 token 成本**。

切换到 **Agent 模式**（真实研究）：

1. 浏览器右上角「设置」→ 粘贴 DeepSeek Key（password 输入，留空 = 不改动）→ 保存。
2. 顶部「模式」切换到 **Agent**（无 Key 时切 Agent 会被拦截并提示先配置 Key）。
3. 点击「测试连接」验证 Key 有效性。
4. 保存后**立即生效**（无需刷新/重启）；运行中的任务不受影响，新任务用新配置。

> **Key 存在哪**：设置页的 Key 持久化到 `data/agent.db` 的 `settings` 表（Docker 数据卷，**容器重建不丢失**），而非 `.env`（容器重建会丢镜像内写入）。优先级：设置表 > .env > 默认值。GET /settings **绝不返回 Key 本身**，仅返回是否已配置的布尔值。

---

## 配置（.env 全项）

见 [.env.example](./.env.example)。关键项：

| 项 | 说明 | 默认 |
|---|---|---|
| `DEEPSEEK_API_KEY` | DeepSeek API Key（空则 mock；推荐走设置页配置） | 空 |
| `LLM_BASE_URL` | LLM 接口（OpenAI 兼容） | `https://api.deepseek.com/v1` |
| `MODEL_FLASH` | 轻量模型（意图/关键词规划） | `deepseek-V4-Flash` |
| `MODEL_PRO` | 强模型（覆盖度判断/写作） | `deepseek-V4-Pro` |
| `EMBEDDING_API_KEY` | Embedding 服务 Key（OpenAI 兼容，如硅基流动） | 空 |
| `EMBEDDING_BASE_URL` / `EMBEDDING_MODEL` / `EMBEDDING_DIM` | Embedding 接口/模型/维度 | `BAAI/bge-m3` / `1024` |
| `SEARCH_PROVIDER` | `duckduckgo`（免费）/ `serper` | `duckduckgo` |
| `SERPER_API_KEY` | Serper Key（用 serper 时必填） | 空 |
| `MAX_SEARCH_BUDGET` | 每任务搜索次数上限 | `12` |
| `MAX_STEPS` | 每任务推理步数上限 | `20` |
| `MAX_CONCURRENCY` | 同时运行任务数 | `3` |
| `MOCK_MODE` | `true` = 全链路 mock | `false` |
| `DB_PATH` / `LOG_DIR` | SQLite 路径 / 日志目录 | `data/agent.db` / `data/logs` |
| `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M` | 成本单价（元/百万 token） | `1.5` / `4.5` |

---

## 成本透明（BYOK）

跑一个 **standard** 档竞品研究约 **1 元以内**（DeepSeek 计费，BYOK 用户自付）。

依据（PRD §4.5）：单次约 40-60 次 LLM 调用（意图/规划/判断/6 节写作），输入约 150K + 输出约 60K token；按 DeepSeek 输入 1.5 元/百万、输出 4.5 元/百万估算 ≈ 0.5–1.0 元。搜索（duckduckgo）与 embedding 极低（≈0.01 元级）。

> **隐私声明**：本地部署，API Key 用户自持，数据本地存储不上传；**搜索时关键词会发送给搜索服务商（duckduckgo/Serper）**——这是搜索服务的固有行为，特此明示。

---

## 使用指南

三页面：

- **任务历史**（`/`）：全部任务列表（主题/状态/日期），点进详情；空态引导新建。
- **新建研究 / 控制台**（`/task/new`、`/task/:id`）：输入竞品名 → 实时事件流（意图→搜索→抓取→覆盖度→报告）+ 动态库面板 + 覆盖度进度条 + 报告（版本切换）+ 反馈对话 + 确认栏。
- **知识库**（`/knowledge`）：已确认报告列表（🟢🟡🔴 新鲜度徽标）+ 报告全文 + 知识搜索 + 标记过时。

关键交互：

- **反馈迭代**：在报告区提修改意见（如「定价再详细一点」）→ Agent 增量研究（只补对应节资料，不重跑全流程）→ 产出 v2；**最多 3 轮**（防成本失控）。
- **确认定稿**：报告满意后点「确认」→ 报告入库知识库（chunks 标记 confirmed），后续可跨任务复用。
- **标记过时**：知识库某报告点「标记过时」→ Agent 下次复用跳过它（用户是知识最终权威）。
- **重新研究**：对旧竞品发起研究时，Agent 检查新鲜度，自动复用稳定结论 + 增量核查易变维度（如定价）。

---

## 评测

```bash
# mock 评测（无 Key 可用，CI 友好，验证全链路）
.venv/bin/python backend/scripts/eval.py --mock

# 真实评测（需配置 Key，约 1 元/主题）
.venv/bin/python backend/scripts/eval.py --real

# 对比基线（回归：任一指标劣化标 RED）
.venv/bin/python backend/scripts/eval.py --mock --baseline --topics coze,trae
```

门禁阈值（PRD §1.6 目标线）：引用准确率 ≥90% · 幻觉率 ≤5% · 6 步覆盖 ≥5/6 · 端到端成功率 ≥95%。

**当前指标（mock 基线，M6 首版）**：

| topic | 覆盖 | 引用准确率 | 幻觉率 | 耗时 |
|---|---|---|---|---|
| Coze | 6/6 | 100% | 0% | ~0.2s |
| Trae | 6/6 | 100% | 0% | ~0.1s |
| Dify | 6/6 | 100% | 0% | ~0.1s |
| **聚合** | **6.0** | **100%** | **0%** | **0.1s** |

> ⚠️ mock 指标仅验证链路通畅与门禁逻辑，不代表真实研究质量。真实指标需 `--real`（待用户提供 Key 后执行，README 表将更新）。评测集仅 3 主题，样本小，统计意义有限（PRD §4.4 已诚实标注），上线后以真实 confirm 数据为准。

---

## 常见错误自查表

| 现象 | 排查 |
|---|---|
| 切 Agent 模式被拦截 | 先在设置页配置 DeepSeek Key（无 Key 不能切 Agent） |
| 「测试连接」返回 valid=false | Key 无效 / 网络异常 / LLM_BASE_URL 不通；检查 Key 与 base_url |
| 研究卡住不出报告 | 搜索限流（duckduckgo 偶发 429）→ 换 `SEARCH_PROVIDER=serper`；或 Key 失效 |
| 端口 8000 被占用 | `PORT=8080 bash start.sh` 或 `PORT=8080 docker compose up` |
| 容器数据丢失 | 确认 `./data` 卷已挂载（compose 已配）；Key 应走设置页（持久化到 data 卷），勿写镜像内 .env |
| 前端路由刷新白屏 | 后端未启用 SPA fallback？确保用最新代码（main.py 已挂 404→index.html） |
| `--real` 评测无真实指标 | 未配置 Key，已自动回退 mock（脚本会打印警告） |

---

## FAQ

- **为什么需要 Key？** 真实研究要调 LLM（DeepSeek）生成报告；embedding 需向量化。BYOK 自付，成本透明（约 1 元/次）。无 Key 可 demo 模式体验。
- **数据存在哪？** 本地 `data/agent.db`（SQLite）+ `data/logs/`。Docker 下挂载 `./data` 卷，重建容器不丢。
- **知识库会过期吗？** 报告带 `researched_at` + `volatility`，Agent 复用前做新鲜度检查（复用/核查/刷新）；用户可手动标记过时。
- **多轮反馈会一直烧钱吗？** 不会，硬上限 3 轮（US-13），超过提示重新研究。
- **mock 模式是什么？** 用预设假数据代替真实 LLM/搜索/embedding，零成本体验完整 UI；也用于单测与 CI。

---

## 开发

### 架构与里程碑

- [产品需求文档 PRD v1.0](./竞品研究Agent_PRD_v1.0.md) —— 需求基准
- [文档索引](./docs/README.md) —— PRD / 架构 / 里程碑
- 里程碑：M0 工程化 → M1 infra → M2 Agent 模块 → M3 核心闭环 → M4 API+SSE → M5 前端 → **M6 打包+评测+分发**

### 测试与检查

```bash
.venv/bin/pytest                 # 后端测试（242 passed）
.venv/bin/ruff check backend/    # 代码检查
cd frontend && npm run build     # 前端构建（tsc --noEmit + vite build）
.venv/bin/python -m app.agent.demo --topic Coze --mock   # CLI 冒烟（6 节报告）
```

### 目录结构

```
competing_products_agent/
├── backend/
│   ├── app/
│   │   ├── infra/     # M1：config/db/llm/search/fetch/embedding/mock
│   │   ├── agent/     # M2-M3：intent/planner/tools/rag/memory/task/qc/executor/writer/freshness
│   │   ├── api/       # M4：sse/task_manager/routes_*（research/tasks/knowledge/settings）
│   │   └── main.py    # FastAPI 装配 + SPA fallback
│   ├── tests/         # pytest（242 passed）
│   └── scripts/eval.py  # M6 评测脚本
├── frontend/          # M5：React + TS + Zustand（三页面）
├── eval/              # M6：dataset（golden）+ baseline.json
├── data/              # 运行时：SQLite/日志（gitignore）
├── Dockerfile / docker-compose.yml / install.sh / start.sh / stop.sh
├── pyproject.toml / .env.example
└── 竞品研究Agent_PRD_v1.0.md
```

---

## License

MIT © 王敏旋
