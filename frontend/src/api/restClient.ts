// REST 客户端：fetch 封装，全部用相对路径 /api/v1（Vite dev proxy → 后端 8000）。
// 错误处理：400/404/409 → 抛 ApiError（含状态码 + 后端 detail 消息）。

import type {
  Feedback,
  KnowledgeSearchHit,
  Report,
  ReportMeta,
  ReportVersion,
  SSEEvent,
  Task,
  TaskLibrary,
  TaskListItem,
  Depth,
  SettingsInfo,
  SettingsUpdateReq,
  VerifyResult,
} from "../types";

const BASE = "/api/v1";

/** 后端错误（携带状态码与可读消息）。 */
export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(`[${status}] ${detail}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/** 网络错误（后端不可达 / 连接中断）。 */
export class NetworkError extends Error {
  constructor(message = "无法连接到后端服务") {
    super(message);
    this.name = "NetworkError";
  }
}

async function parseErr(res: Response): Promise<string> {
  try {
    const body = await res.json();
    return body?.detail ?? body?.message ?? res.statusText;
  } catch {
    return res.statusText || `HTTP ${res.status}`;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch {
    throw new NetworkError();
  }
  if (!res.ok) {
    throw new ApiError(res.status, await parseErr(res));
  }
  return (await res.json()) as T;
}

export interface CreateResearchReq {
  topic: string;
  depth?: Depth;
}

export const api = {
  /** POST /research → {task_id} */
  createResearch: (body: CreateResearchReq) =>
    request<{ task_id: string }>("/research", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  /** GET /tasks 列表
   *  @param excludeDone true → 不返回 DONE 任务（已落知识库），任务列表页只显示"未落库"任务
   */
  listTasks: (excludeDone = false) =>
    request<{ tasks: TaskListItem[] }>(
      `/tasks${excludeDone ? "?exclude_done=true" : ""}`,
    ),

  /** GET /tasks/{id} 详情 */
  getTask: (id: string) => request<Task>(`/tasks/${id}`),

  /** GET /tasks/{id}/report?version= */
  getReport: (id: string, version?: number) =>
    request<Report>(`/tasks/${id}/report${version ? `?version=${version}` : ""}`),

  /** GET /tasks/{id}/report_versions（版本列表，版本切换下拉用） */
  listReportVersions: (id: string) =>
    request<{ task_id: string; versions: ReportVersion[] }>(`/tasks/${id}/report_versions`),

  /** GET /tasks/{id}/feedbacks */
  listFeedbacks: (id: string) =>
    request<{ feedbacks: Feedback[] }>(`/tasks/${id}/feedbacks`),

  /** GET /tasks/{id}/library（动态素材：sources/notes/summary，不依赖事件回放） */
  getLibrary: (id: string) => request<TaskLibrary>(`/tasks/${id}/library`),

  /** GET /tasks/{id}/event_history（P3：历史事件流 JSON 接口，终态任务也能显示进度流）。
   *  注意：SSE 实时推送仍走 `EventSource /tasks/{id}/events`（StreamingResponse 长连接），
   *  不要把两个接口混成一个路径。
   */
  getEvents: (id: string, limit = 500) =>
    request<{ events: SSEEvent[] }>(`/tasks/${id}/event_history?limit=${limit}`),

  /** POST /tasks/{id}/feedback */
  submitFeedback: (id: string, message: string) =>
    request<{ ok: boolean; new_round: number; limit_reached: boolean }>(
      `/tasks/${id}/feedback`,
      { method: "POST", body: JSON.stringify({ message }) },
    ),

  /** POST /tasks/{id}/confirm?version=（指定版本进知识库，省略取最新） */
  confirm: (id: string, version?: number) =>
    request<{ ok: boolean }>(
      `/tasks/${id}/confirm${version != null ? `?version=${version}` : ""}`,
      { method: "POST" },
    ),

  /** POST /tasks/{id}/cancel */
  cancel: (id: string) =>
    request<{ ok: boolean }>(`/tasks/${id}/cancel`, { method: "POST" }),

  /** DELETE /tasks/{id}（软删除，任务列表/知识库统一端点；运行中任务先停后删） */
  deleteTask: (id: string) =>
    request<{ ok: boolean; task_id: string; deleted: boolean }>(
      `/tasks/${id}`,
      { method: "DELETE" },
    ),

  /** GET /knowledge/search?q=&top_k= */
  searchKnowledge: (q: string, topK = 5) =>
    request<{ results: KnowledgeSearchHit[] }>(
      `/knowledge/search?q=${encodeURIComponent(q)}&top_k=${topK}`,
    ),

  /** GET /knowledge/reports（M5 新增） */
  listReports: () => request<{ reports: ReportMeta[] }>("/knowledge/reports"),

  /** POST /knowledge/{report_id}/mark-stale */
  markStale: (reportId: number) =>
    request<{ ok: boolean; report_id: number; freshness_status: string }>(
      `/knowledge/${reportId}/mark-stale`,
      { method: "POST" },
    ),

  /** GET /settings（当前模式 + Key 配置状态，不含 Key 本身） */
  getSettings: () => request<SettingsInfo>("/settings"),

  /** POST /settings（模式切换 + Key 配置；Key 为空 = 不改动） */
  updateSettings: (body: SettingsUpdateReq) =>
    request<SettingsInfo>("/settings", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  /** POST /settings/verify（用当前 Key 调一次最小 LLM 请求） */
  verifyKey: () =>
    request<VerifyResult>("/settings/verify", { method: "POST" }),
};
