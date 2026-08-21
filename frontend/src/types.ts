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
  id: number | null;
  task_id: string;
  sections: ReportSection[];
  coverage: Record<string, number>;
  status: string;
  version: number;
  researched_at: string | null;
  volatility: string | null;
  freshness_status: "fresh" | "stale" | "unknown";
}

/** GET /tasks/{id}/report_versions 返回项。 */
export interface ReportVersion {
  version: number;
  saved_at: string | null;
  status: string;
}

/** GET /tasks/{id}/feedbacks 项。 */
export interface Feedback {
  id: number;
  task_id: string;
  message: string;
  round: number | null;
  created_at: string | null;
}

/** GET /tasks/{id}/library：动态素材接口返回结构。 */
export interface TaskLibrary {
  task_id: string;
  summary: {
    total_sources: number;
    total_chunks: number;
    confirmed_chunks: number;
  };
  notes: {
    id: number;
    content: string;
    created_at: string | null;
  }[];
  sources: {
    id: number | null;
    url: string;
    title: string | null;
    status: string | null;
    chunk_count: number;
    fetched_at: string | null;
  }[];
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

/** SSE 搜索命中项（search_hit 事件内的单条结果）。 */
export interface SearchHitItem {
  title: string;
  url: string;
  snippet: string;
}

/** SSE 事件（§5.2 协议）。按 type 分发，常用字段做可选。 */
export interface SSEEvent {
  type:
    | "status"
    | "plan"
    | "search"
    | "search_round"
    | "search_hit"
    | "search_fail"
    | "fetch_fail"
    | "fetch"
    | "index"
    | "note"
    | "coverage"
    | "section"
    | "freshness"
    | "report_ready"
    | "done"
    | "error"
    | "replan"
    | "judge"
    | "knowledge_hits";
  state?: TaskStatus;
  entity?: string;
  keywords?: string[];
  keyword?: string;
  url?: string;
  title?: string;
  total_chunks?: number;
  total_sources?: number;
  fetched?: number;
  new_urls?: number;
  fetched_urls?: string[];
  step?: string;
  coverage?: Record<string, number>;
  section?: ReportSection;
  version?: number;
  strategy?: "reuse" | "verify" | "refresh";
  hits?: KnowledgeHit[] | SearchHitItem[];
  total?: number;
  text_len?: number;
  chunks?: number;
  hits_count?: number;
  fetch_ok?: number;
  reason?: string;
  keywords_added?: string[];
  gaps?: string[];
  message?: string;
  error?: string;
  sufficient?: boolean;
  steps?: number;
  searches?: number;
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

/** 数字键 → 字符串键映射（后端历史数据用 "1"-"6"，前端用字符串键）。 */
const NUMERIC_STEP_MAP: Record<string, string> = {
  "1": "background",
  "2": "solution",
  "3": "technology",
  "4": "decision",
  "5": "business",
  "6": "risk",
};

/** 覆盖度键归一化：把数字键 "1"-"6" 转成字符串键 background/solution/...
 *  共享给 taskStore（事件流覆盖度合并）和 KnowledgeDetailPage（已落库报告展示），
 *  避免在两处重复实现同一逻辑。 */
export function normalizeCoverageKeys(
  raw: Record<string, number> | undefined | null,
): Record<string, number> {
  if (!raw) return {};
  const out: Record<string, number> = {};
  for (const [k, v] of Object.entries(raw)) {
    const mapped = NUMERIC_STEP_MAP[k];
    const key = mapped ?? k;
    out[key] = typeof v === "number" ? v : Number(v) || 0;
  }
  return out;
}
