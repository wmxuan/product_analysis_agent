// 全局类型定义（对齐后端 M4 响应字段 + §5.2 事件协议）

/** 研究深度。 */
export type Depth = "light" | "standard" | "deep";

/** 任务状态机（PRD §3.3）。 */
export type TaskStatus =
  | "PENDING"
  | "INTENT"
  | "KNOWLEDGE"
  | "FRESHNESS"
  | "PLANNING"
  | "SEARCHING"
  | "JUDGING"
  | "WRITING"
  | "REVIEW"
  | "DONE"
  | "FAILED"
  | "CANCELLED";

/** 进行中（非终态）的状态集合。 */
export const ACTIVE_STATUSES: ReadonlySet<TaskStatus> = new Set([
  "PENDING",
  "INTENT",
  "KNOWLEDGE",
  "FRESHNESS",
  "PLANNING",
  "SEARCHING",
  "JUDGING",
  "WRITING",
  "REVIEW",
]);

/** 终态：到达后应关闭 SSE。 */
export const TERMINAL_STATUSES: ReadonlySet<TaskStatus> = new Set([
  "DONE",
  "FAILED",
  "CANCELLED",
]);

/** GET /tasks/{id} 响应。 */
export interface Task {
  id: string;
  topic: string;
  entity: string | null;
  category: string | null;
  status: TaskStatus;
  depth: Depth;
  round: number;
  search_budget: number;
  searches_done: number;
  searches_remaining: number;
  max_steps: number | null;
  knowledge_hits: KnowledgeHit[];
  created_at: string;
  updated_at: string;
}

/** 列表项（GET /tasks）。 */
export interface TaskListItem {
  id: string;
  topic: string;
  entity: string | null;
  status: TaskStatus;
  depth: Depth;
  created_at: string;
  updated_at: string;
}

/** 报告单节。 */
export interface ReportSection {
  step?: string;
  title: string;
  content: string;
  citations?: string[];
  insufficient?: boolean;
}

/** GET /tasks/{id}/report 响应。 */
export interface Report {
  id: number;
  task_id: string;
  sections: ReportSection[];
  coverage: Record<string, number>;
  status: string;
  version: number;
  researched_at: string | null;
  volatility: string | null;
  freshness_status: "fresh" | "stale" | "unknown";
}

/** GET /tasks/{id}/feedbacks 项。 */
export interface Feedback {
  id: number;
  task_id: string;
  message: string;
  round: number | null;
  created_at: string | null;
}

/** 历史知识命中（GET /tasks/{id}.knowledge_hits）。 */
export interface KnowledgeHit {
  task_id: string;
  title: string | null;
  version: number | null;
  strategy: "reuse" | "verify" | "refresh";
  freshness_status: "fresh" | "stale" | "unknown";
}

/** 知识库搜索命中（GET /knowledge/search）。 */
export interface KnowledgeSearchHit {
  task_id: string;
  type: "chunk" | "report";
  content: string;
  source_url: string;
  score: number;
  title: string | null;
}

/** GET /knowledge/reports 列表项。 */
export interface ReportMeta {
  report_id: number;
  task_id: string;
  topic: string;
  researched_at: string | null;
  version: number;
  freshness_status: "fresh" | "stale" | "unknown";
  coverage: Record<string, number>;
}

/** SSE 事件（§5.2 协议）。按 type 分发，常用字段做可选。 */
export interface SSEEvent {
  type:
    | "status"
    | "plan"
    | "search"
    | "fetch"
    | "index"
    | "note"
    | "coverage"
    | "section"
    | "freshness"
    | "report_ready"
    | "done"
    | "error"
    | "replan";
  state?: TaskStatus;
  entity?: string;
  keywords?: string[];
  url?: string;
  title?: string;
  total_chunks?: number;
  total_sources?: number;
  fetched_urls?: string[];
  step?: string;
  coverage?: Record<string, number>;
  section?: ReportSection;
  version?: number;
  strategy?: "reuse" | "verify" | "refresh";
  hits?: KnowledgeHit[];
  reason?: string;
  keywords_added?: string[];
  gaps?: string[];
  message?: string;
  ts?: string;
}

/** GET/POST /settings 响应（绝不返回 Key 本身，仅是否已配置）。 */
export interface SettingsInfo {
  mode: "demo" | "agent";
  llm_configured: boolean;
  embedding_configured: boolean;
}

/** POST /settings 请求（mode/keys 均可选；Key 为空 = 不改动）。 */
export interface SettingsUpdateReq {
  mode?: "demo" | "agent";
  deepseek_key?: string;
  embedding_key?: string;
}

/** POST /settings/verify 响应。 */
export interface VerifyResult {
  valid: boolean;
  message: string;
}

/** 6 步覆盖度键（与后端 coverage 对齐）。 */
export const COVERAGE_STEPS: { key: string; label: string }[] = [
  { key: "background", label: "背景" },
  { key: "solution", label: "方案" },
  { key: "technology", label: "技术" },
  { key: "decision", label: "决策" },
  { key: "business", label: "商业" },
  { key: "risk", label: "风险" },
];
