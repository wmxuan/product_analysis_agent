# Changelog

本文件记录竞品研究 Agent 的版本演进。版本号遵循语义化版本（SemVer）。

## [1.0.0] — 2026-08-20（收官版）

首个可分发产品版本：Docker 一键启动 + 评测达标 + GitHub Release 就绪。

### M6 · 打包 + 评测 + 分发（本版本）

- **评测脚本** `backend/scripts/eval.py`：跑评测集 → 计算指标（6 步覆盖/引用准确率/幻觉率/成功率/耗时）→ 门禁判定 + 基线回归对比；`--mock`（CI/无 Key）与 `--real`（真实）双模式。评测集 3 主题（coze/trae golden + dify 模板占位）+ baseline.json。
- **Docker**：多阶段 Dockerfile（node 前端构建 → python 运行时）+ docker-compose.yml（单服务，`./data` 卷持久化）+ HEALTHCHECK。
- **SPA fallback**：main.py 挂 404→index.html，前端路由（/task/:id、/knowledge）刷新不白屏。
- **设置 API + 模式切换（产品化关键）**：
  - 数据层：`settings` 表（持久化到 data 卷，容器重建不丢 Key）。
  - GET/POST /api/v1/settings（模式切换 + Key 配置，绝不返回 Key 本身）+ POST /settings/verify（连通性验证）。
  - 配置热更新：patch_settings 改内存单例 + reset_dependencies（新任务用新配置，运行中任务不受影响）。
  - 前端 SettingsPanel：模式徽标 + Key 输入（password）+ 保存 + 测试连接 + 首跑提示条。
- **本地脚本**：install.sh（venv + 依赖 + 前端构建）+ start.sh（后台 uvicorn + 自动开浏览器 + Key 引导）+ stop.sh。
- **文档**：README 重写（用户视角，含成本透明/评测表/常见错误/FAQ）+ CHANGELOG + 版本号 1.0.0。

### M5 · 前端 React 三页面

- Vite + React + TypeScript，最小依赖（fetch 原生、纯 CSS、Zustand）。
- 三页面：任务历史 / 研究控制台（输入+事件流+覆盖度+动态库+报告+反馈+确认）/ 知识库。
- SSE 客户端：EventSource + 终态关闭 + 重连失败转轮询兜底。
- 后端适配：GET /knowledge/reports；GET /tasks/{id} 增 knowledge_hits（freshness 复算策略）。

### M4 · API + SSE + 任务管理

- TaskBroker：按 task_id 隔离事件中心，多订阅者 + 历史回放 + 心跳 + 慢消费者丢弃。
- TaskManager：并发槽控制（Semaphore）、协作式取消、服务重启恢复（进行中→FAILED interrupted）。
- REST 路由：research / tasks / knowledge / settings / sse，状态码规范（400/404/409）。

### M3 · 核心闭环

- executor.run_task：状态机 PENDING→…→REVIEW（auto_confirm 到 DONE+知识入库）。
- SEARCHING⇄JUDGING 循环受 search_budget/max_steps 双护栏；关键词耗尽按 gaps replan。
- apply_feedback：增量重写，version+1，round≤3 上限。
- freshness.evaluate：reuse/verify/refresh 三策略。
- writer.write_report：6 节逐节检索→生成→引用校验→upsert。

### M2 · Agent 核心模块

- intent（意图识别）/ planner（关键词规划）/ tools（6 工具）/ rag（切分+双 scope 检索）/ memory（防重复）/ task（状态机）/ qc（引用质检）。

### M1 · infra 基础设施层

- config（pydantic-settings，三档 mock 判定）/ db（SQLite WAL 六表 + 余弦检索）/ llm（DeepSeek 封装，JSON mode + 重试降级 + token 记账）/ search（duckduckgo+serper 双适配器）/ fetch（httpx+bs4 并发抓取）/ embedding（OpenAI 兼容批量）/ mock（确定性全链路 mock）。

### M0 · 工程化初始化

- pyproject.toml（项目根，packages.find where=["backend"]）、ruff、pytest 配置、install.sh、冒烟测试、.gitignore。
