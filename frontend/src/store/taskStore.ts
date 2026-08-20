// 任务详情页全局状态（zustand）。
// 持有：当前任务、事件流（≤500）、覆盖度、报告（section 事件逐节拼装 + report_ready 拉全量）、
// 反馈历史、SSE 句柄。SSE 事件通过 appendEvent 入库，UI 订阅渲染。

import { create } from "zustand";
import { api, ApiError, NetworkError } from "../api/restClient";
import { useTaskEvents, type EventHandlers } from "../api/sseClient";
import type { Depth, Feedback, Report, ReportSection, SSEEvent, Task, TaskStatus } from "../types";

const MAX_EVENTS = 500;

interface TaskStoreState {
  taskId: string | null;
  task: Task | null;
  events: SSEEvent[];
  coverage: Record<string, number>;
  report: Report | null;
  reportVersion: number;
  feedbacks: Feedback[];
  status: TaskStatus | null;

  loading: boolean;
  submitting: boolean;
  error: string | null;
  sseActive: boolean;
  lastEventTs: number;

  // SSE 句柄（非响应式）
  _sse: { stop: () => void } | null;

  // actions
  reset: () => void;
  startResearch: (topic: string, depth: Depth) => Promise<string | null>;
  loadTask: (id: string) => Promise<void>;
  refreshReport: (version?: number) => Promise<void>;
  loadFeedbacks: (id: string) => Promise<void>;
  appendEvent: (event: SSEEvent) => void;
  submitFeedback: (message: string) => Promise<boolean>;
  confirm: () => Promise<boolean>;
  cancel: () => Promise<boolean>;
  startSSE: (taskId: string) => void;
  stopSSE: () => void;
}

export const useTaskStore = create<TaskStoreState>((set, get) => ({
  taskId: null,
  task: null,
  events: [],
  coverage: {},
  report: null,
  reportVersion: 1,
  feedbacks: [],
  status: null,
  loading: false,
  submitting: false,
  error: null,
  sseActive: false,
  lastEventTs: 0,
  _sse: null,

  reset: () => {
    get().stopSSE();
    set({
      taskId: null,
      task: null,
      events: [],
      coverage: {},
      report: null,
      reportVersion: 1,
      feedbacks: [],
      status: null,
      error: null,
      sseActive: false,
    });
  },

  startResearch: async (topic, depth) => {
    set({ submitting: true, error: null });
    try {
      const { task_id } = await api.createResearch({ topic, depth });
      set({
        taskId: task_id,
        status: "PENDING",
        events: [],
        coverage: {},
        report: null,
        reportVersion: 1,
        feedbacks: [],
        submitting: false,
        sseActive: true,
      });
      get().startSSE(task_id);
      return task_id;
    } catch (err) {
      set({ submitting: false, error: errMsg(err) });
      return null;
    }
  },

  loadTask: async (id) => {
    set({ loading: true, error: null, taskId: id });
    try {
      const task = await api.getTask(id);
      set({
        task,
        status: task.status,
        coverage: {},
        loading: false,
        // 报告未加载前 coverage 为空，等 coverage 事件 / refreshReport
      });
      // REVIEW/活跃 → 开 SSE（历史回放兜底）；REVIEW 还需报告 + 反馈
      const active = !isTerminal(task.status);
      if (active) {
        get().startSSE(id);
      }
      if (task.status === "REVIEW" || task.status === "DONE") {
        await get().refreshReport();
        await get().loadFeedbacks(id);
      }
    } catch (err) {
      set({ loading: false, error: errMsg(err) });
    }
  },

  refreshReport: async (version) => {
    const id = get().taskId;
    if (!id) return;
    try {
      const report = await api.getReport(id, version);
      set({
        report,
        reportVersion: report.version,
        coverage: { ...get().coverage, ...report.coverage },
      });
    } catch {
      // 报告尚未生成（404）→ 忽略，等 section 事件
    }
  },

  loadFeedbacks: async (id) => {
    try {
      const { feedbacks } = await api.listFeedbacks(id);
      set({ feedbacks });
    } catch {
      // 非关键
    }
  },

  appendEvent: (event) => {
    // 后端事件不含 ts，在此盖到达时间戳（ISO），供前端显示相对时间
    if (!event.ts) event = { ...event, ts: new Date().toISOString() };
    const events = [...get().events, event];
    if (events.length > MAX_EVENTS) {
      events.splice(0, events.length - MAX_EVENTS);
    }
    const patch: Partial<TaskStoreState> = { events, lastEventTs: Date.now() };

    // status 事件 → 同步状态
    if (event.type === "status" && event.state) {
      patch.status = event.state;
    }
    // coverage 事件 → 合并覆盖度
    if (event.type === "coverage" && event.coverage) {
      patch.coverage = { ...get().coverage, ...event.coverage };
    }
    // section 事件 → 逐节拼装报告（draft），report_ready 时拉全量覆盖
    if (event.type === "section" && event.section) {
      patch.report = mergeSection(get().report, event.section, get().taskId);
    }
    // report_ready → 拉全量报告（含引用 + version）
    if (event.type === "report_ready") {
      // 异步拉全量，不阻塞事件流
      void get().refreshReport(event.version);
      void get().loadFeedbacks(get().taskId!);
    }
    set(patch);
  },

  submitFeedback: async (message) => {
    const id = get().taskId;
    if (!id) return false;
    set({ submitting: true, error: null });
    try {
      const res = await api.submitFeedback(id, message);
      set({ submitting: false, error: null });
      // 进入新一轮写作，清空旧报告节以便逐节重建（version 由 report_ready 更新）
      const cur = get().report;
      if (cur) {
        set({ report: { ...cur, sections: [] } });
      }
      // 重新加载反馈历史（追加本轮意见）
      await get().loadFeedbacks(id);
      return res.ok;
    } catch (err) {
      set({ submitting: false, error: errMsg(err) });
      return false;
    }
  },

  confirm: async () => {
    const id = get().taskId;
    if (!id) return false;
    set({ submitting: true, error: null });
    try {
      await api.confirm(id);
      set({ submitting: false, status: "DONE" });
      // confirm 后报告版本入库 + 知识入库，拉一次最新报告
      await get().refreshReport();
      get().stopSSE();
      return true;
    } catch (err) {
      set({ submitting: false, error: errMsg(err) });
      return false;
    }
  },

  cancel: async () => {
    const id = get().taskId;
    if (!id) return false;
    try {
      await api.cancel(id);
      set({ status: "CANCELLED" });
      get().stopSSE();
      return true;
    } catch (err) {
      set({ error: errMsg(err) });
      return false;
    }
  },

  startSSE: (taskId) => {
    get().stopSSE();
    const handlers: EventHandlers = {
      onEvent: (event) => get().appendEvent(event),
      onTerminal: (state) => set({ status: state, sseActive: false }),
      onFallback: (polling) => set({ sseActive: !polling }),
    };
    const handle = useTaskEvents(taskId, handlers);
    set({ _sse: handle, sseActive: true });
  },

  stopSSE: () => {
    const handle = get()._sse;
    if (handle) {
      handle.stop();
    }
    set({ _sse: null, sseActive: false });
  },
}));

// ===== 辅助 =====

function isTerminal(status: TaskStatus): boolean {
  return status === "DONE" || status === "FAILED" || status === "CANCELLED";
}

function errMsg(err: unknown): string {
  if (err instanceof NetworkError) return err.message;
  if (err instanceof ApiError) return err.detail || err.message;
  if (err instanceof Error) return err.message;
  return "未知错误";
}

/** 把 section 事件并入 draft 报告（按 step 去重替换，保持顺序）。 */
function mergeSection(
  report: Report | null,
  section: ReportSection,
  taskId: string | null,
): Report {
  const base = report ?? {
    id: 0,
    task_id: taskId ?? "",
    sections: [],
    coverage: {},
    status: "draft",
    version: 1,
    researched_at: null,
    volatility: null,
    freshness_status: "unknown",
  };
  const step = section.step ?? section.title;
  const sections = base.sections.filter((s) => (s.step ?? s.title) !== step);
  sections.push(section);
  return { ...base, sections };
}
