// 任务详情页全局状态（zustand）。
// 持有：当前任务、事件流（≤500）、覆盖度、报告（section 事件逐节拼装 + report_ready 拉全量）、
// 反馈历史、SSE 句柄。SSE 事件通过 appendEvent 入库，UI 订阅渲染。

import { create } from "zustand";
import { api, ApiError, NetworkError } from "../api/restClient";
import { useTaskEvents, type EventHandlers } from "../api/sseClient";
import type {
  Depth,
  Feedback,
  Report,
  ReportSection,
  SSEEvent,
  Task,
  TaskStatus,
} from "../types";
// coverage 键归一化：兼容后端历史的数字键 "1"-"6" 与标准字符串键。
// 后端 normalize_coverage_keys 做了相同映射，前端再兜底一次以防旧版本缓存/旧接口漏转。
// 函数从 types.ts 共享，避免在 store 和 KnowledgeDetailPage 两处重复实现。
import { normalizeCoverageKeys } from "../types";

const MAX_EVENTS = 500;

interface TaskStoreState {
  taskId: string | null;
  task: Task | null;
  events: SSEEvent[];
  coverage: Record<string, number>;
  report: Report | null;
  reportVersion: number;
  versions: number[]; // 可切换版本列表（来自 report_versions API）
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
  loadVersions: (id: string) => Promise<void>;
  switchVersion: (v: number) => Promise<void>;
  appendEvent: (event: SSEEvent) => void;
  submitFeedback: (message: string) => Promise<boolean>;
  confirm: (version?: number) => Promise<boolean>;
  cancel: () => Promise<boolean>;
  startSSE: (taskId: string, replay?: boolean) => void;
  stopSSE: () => void;
}

export const useTaskStore = create<TaskStoreState>((set, get) => ({
  taskId: null,
  task: null,
  events: [],
  coverage: {},
  report: null,
  reportVersion: 1,
  versions: [],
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
      versions: [],
      feedbacks: [],
      status: null,
      error: null,
      sseActive: false,
    });
  },

  startResearch: async (topic, depth) => {
    set({ submitting: true, error: null });
    try {
      const { task_id } = await api.createResearch({
        topic,
        depth,
      });
      set({
        taskId: task_id,
        task: null, // 新建任务先不填，等 loadTask/首条事件补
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
    if (!id) return;
    set({ loading: true, error: null, taskId: id });
    try {
      const task = await api.getTask(id);
      // REVIEW/DONE/任何有报告状态的任务：先尝试拉报告+反馈+版本（页面刷新后直接可见）
      const showReport = task.status === "REVIEW" || task.status === "DONE";
      const pReport = showReport ? api.getReport(id) : Promise.resolve(null);
      // P3：历史事件流从接口拉取（无论是否终态），保证 DONE/REVIEW 任务进度流不为空
      // 失败静默：events 不是关键数据，SSE 仍可能通过回放补上正在进行中的任务
      const pEvents = api.getEvents(id).then((r) => r.events).catch(() => [] as SSEEvent[]);
      const [report, eventsFromDb] = await Promise.all([pReport, pEvents]);
      if (showReport) {
        void get().loadFeedbacks(id);
        void get().loadVersions(id);
      }
      // #5 覆盖度冷启动：保证刷新后 CoveragePanel 立即有数字，不依赖 SSE 事件回放
      // normalizeCoverageKeys：把后端历史数字键 "1"-"6" 转成 background/solution/...
      const reportCoverage = normalizeCoverageKeys(
        (report as { coverage?: Record<string, number> } | null)?.coverage ?? {},
      );
      const baseCov = normalizeCoverageKeys(get().coverage);
      const coverageFromReport = Object.keys(reportCoverage).length
        ? { ...baseCov, ...reportCoverage }
        : baseCov;
      // events: 先用接口拉的历史 events 填充（裁剪到 MAX_EVENTS）
      let trimmed = eventsFromDb.length > MAX_EVENTS ? eventsFromDb.slice(-MAX_EVENTS) : eventsFromDb;
      // 修复：详情页 KnowledgePanel 与 ProgressStream 知识命中不一致。
      // 旧任务（或后端在修复前跑的任务）task_events 中没有 knowledge_hits 事件，
      // 但详情接口 task.knowledge_hits 每次会实时复算。把复算结果作为合成事件插入 KNOWLEDGE status 之后，
      // 让进度流与 KnowledgePanel 的命中列表完全一致。
      const hasKnowledgeEv = trimmed.some((ev) => ev.type === "knowledge_hits");
      const knowledgeFromApi = task.knowledge_hits ?? [];
      if (!hasKnowledgeEv && knowledgeFromApi.length > 0) {
        const synthetic: SSEEvent = {
          type: "knowledge_hits",
          hits: knowledgeFromApi,
          total: knowledgeFromApi.length,
          ts: task.updated_at,
        };
        // 插入到 KNOWLEDGE / 最早的 status 事件后，模拟执行顺序
        const idx = trimmed.findIndex((ev) => ev.type === "status" && (ev.state === "KNOWLEDGE" || ev.state === "FRESHNESS"));
        const withSyn = [...trimmed];
        if (idx >= 0) withSyn.splice(idx + 1, 0, synthetic);
        else withSyn.unshift(synthetic);
        trimmed = withSyn.length > MAX_EVENTS ? withSyn.slice(-MAX_EVENTS) : withSyn;
      }
      // 另：如果进度流完全没事件（旧任务什么都没写入），但有 knowledge_hits，也要显示为"命中 N 条"的单条空进度流，
      // 避免 ProgressStream 显示 "等待事件流"，而 KnowledgePanel 却明明显示了命中 —— 完全矛盾。
      // 无需特殊处理：因为 trimmed 里已经有合成事件，长度>0 了。
      set({
        taskId: id, // 修复：StrictMode 双调用时 reset 会清空 taskId，
        // loadTask 异步完成后的 set 必须重新带上 taskId，否则 DynamicLibrary 等依赖 taskId 的组件读到 null
        task,
        status: task.status,
        report,
        reportVersion: report?.version ?? 1,
        coverage: coverageFromReport,
        events: trimmed,
        loading: false,
      });
      // 接口回填 events 完成后再启动 SSE：
      //   进行中任务：SSE 只推增量 replay=false（历史已通过 /event_history 回填到 events，
      //     防止"JSON 一遍 + SSE 重放一遍" → 每条历史事件显示两遍）
      //   终态任务：不启动 SSE（节省连接），进度流已由接口历史 events 渲染
      const needSse = !isTerminal(task.status);
      if (needSse) {
        get().startSSE(id, /* replay */ false);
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
        coverage: {
          ...normalizeCoverageKeys(get().coverage),
          ...normalizeCoverageKeys(report.coverage),
        },
        error: null,
      });
    } catch (err) {
      // 404 = 报告未生成（正常）；其余错误写 error 让用户看见
      const is404 = err instanceof ApiError && err.status === 404;
      if (!is404) {
        set({ error: `加载报告失败：${errMsg(err)}` });
      }
    }
  },

  loadFeedbacks: async (id) => {
    if (!id) return; // 防 tasks/null/feedbacks 404
    try {
      const { feedbacks } = await api.listFeedbacks(id);
      set({ feedbacks });
    } catch (err) {
      // 非关键，404 通常是 taskId 不存在（时序竞态），静默忽略；其它错误记日志
      const is404 = err instanceof ApiError && err.status === 404;
      if (!is404) {
        // eslint-disable-next-line no-console
        console.warn("[feedbacks] load failed:", err);
      }
    }
  },

  appendEvent: (event) => {
    // 后端事件不含 ts，在此盖到达时间戳（ISO），供前端显示相对时间
    if (!event.ts) event = { ...event, ts: new Date().toISOString() };
    const state0 = get();
    const events = [...state0.events, event];
    if (events.length > MAX_EVENTS) {
      events.splice(0, events.length - MAX_EVENTS);
    }
    const patch: Partial<TaskStoreState> = { events, lastEventTs: Date.now() };

    // status 事件 → 同步状态
    if (event.type === "status" && event.state) {
      patch.status = event.state;
    }
    // coverage 字段：judge / coverage / report_ready 事件都携带 → 统一合并
    // normalizeCoverageKeys：兼容数字键 "1"-"6"，前后端对齐 COVERAGE_STEPS 字符串键
    if (event.coverage) {
      patch.coverage = {
        ...normalizeCoverageKeys(state0.coverage),
        ...normalizeCoverageKeys(event.coverage as Record<string, number>),
      };
    }
    // section 事件 → 逐节拼装报告（draft），report_ready 时拉全量覆盖
    if (event.type === "section" && event.section) {
      patch.report = mergeSection(state0.report, event.section, state0.taskId);
    }
    set(patch);

    // report_ready → 拉全量报告（含引用 + version）+ 反馈历史
    // 必须在 set(patch) 之后再 await 拿最新 taskId，避免 reset/startResearch 切换后脏读
    if (event.type === "report_ready") {
      const cur = get();
      const id = cur.taskId;
      if (id) {
        void cur.refreshReport(event.version);
        void cur.loadFeedbacks(id);
        void cur.loadVersions(id); // 版本列表更新：反馈后 versions.length+1
      }
    }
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

  confirm: async (version) => {
    const id = get().taskId;
    if (!id) return false;
    set({ submitting: true, error: null });
    try {
      await api.confirm(id, version);
      set({ submitting: false, status: "DONE" });
      // confirm 后选定版本入库知识库，拉一次最新报告（已是选定版本内容）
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

  startSSE: (taskId, replay) => {
    get().stopSSE();
    const handlers: EventHandlers = {
      onEvent: (event) => get().appendEvent(event),
      onTerminal: (state) => set({ status: state, sseActive: false }),
      onFallback: (polling) => set({ sseActive: !polling }),
    };
    // replay=undefined 让 sseClient 用默认 true（保持 startResearch/其他调用方行为不变）
    const handle = useTaskEvents(taskId, handlers, replay ?? true);
    set({ _sse: handle, sseActive: true });
  },

  stopSSE: () => {
    const handle = get()._sse;
    if (handle) {
      handle.stop();
    }
    set({ _sse: null, sseActive: false });
  },

  loadVersions: async (id) => {
    if (!id) return;
    try {
      const { versions } = await api.listReportVersions(id);
      set({ versions: versions.map((v) => v.version) });
    } catch (err) {
      const is404 = err instanceof ApiError && err.status === 404;
      if (!is404) {
        // eslint-disable-next-line no-console
        console.warn("[report_versions] load failed:", err);
      }
    }
  },

  switchVersion: async (v) => {
    const id = get().taskId;
    if (!id) return;
    try {
      await get().refreshReport(v);
      // refreshReport 已把 version 写进 reportVersion，再覆盖保险
      set({ reportVersion: v });
    } catch (err) {
      set({ error: `切换到 v${v} 失败：${errMsg(err)}` });
    }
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
