// SSE 客户端：EventSource 封装（PRD §3.2 实时进度流）。
// 防坑要点：
// 1. report_ready 不关连接（等用户确认/反馈）
// 2. status DONE/FAILED/CANCELLED → 主动 close()（防死循环重连）
// 3. EventSource 自动重连（约 3s）+ 后端历史回放兜底（刷新不丢进度）
// 4. 连续 3 次重连失败 → 转轮询兜底（GET /tasks/{id} 5s），终态或恢复则停
// 5. 组件卸载 → stop()（close + 清理 interval）

import type { SSEEvent, TaskStatus } from "../types";
import { TERMINAL_STATUSES } from "../types";
import { api, NetworkError } from "./restClient";

export interface EventHandlers {
  onEvent: (event: SSEEvent) => void;
  onTerminal?: (state: TaskStatus) => void;
  onError?: (err: Error) => void;
  onFallback?: (polling: boolean) => void;
}

interface SSEClient {
  stop: () => void;
}

const MAX_RETRIES = 3;
const POLL_INTERVAL_MS = 5000;

/** 订阅任务事件流。返回 {stop}。 */
export function useTaskEvents(taskId: string, handlers: EventHandlers): SSEClient {
  let es: EventSource | null = null;
  let stopped = false;
  let retryCount = 0;
  let pollTimer: ReturnType<typeof setInterval> | null = null;

  const isTerminal = (state?: TaskStatus) =>
    state !== undefined && TERMINAL_STATUSES.has(state);

  function clearPoll(): void {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function teardown(): void {
    stopped = true;
    clearPoll();
    if (es) {
      es.onmessage = null;
      es.onerror = null;
      es.close();
      es = null;
    }
  }

  // 轮询兜底：连续重连失败或后端短暂不可达时使用。
  async function poll(): Promise<void> {
    if (stopped) return;
    try {
      const task = await api.getTask(taskId);
      if (stopped) return;
      handlers.onFallback?.(false);
      // 到达终态 → 通知并停止
      if (TERMINAL_STATUSES.has(task.status)) {
        handlers.onTerminal?.(task.status);
        teardown();
        return;
      }
      // 否则继续轮询；同时尝试恢复 SSE
      retryCount = 0;
      open();
    } catch (err) {
      if (err instanceof NetworkError) {
        handlers.onError?.(err);
      }
    }
  }

  function startPolling(): void {
    clearPoll();
    handlers.onFallback?.(true);
    void poll();
    pollTimer = setInterval(() => void poll(), POLL_INTERVAL_MS);
  }

  function open(): void {
    if (stopped) return;
    // 先关旧连接，避免重连累积
    if (es) {
      es.onmessage = null;
      es.onerror = null;
      es.close();
    }
    es = new EventSource(`/api/v1/tasks/${taskId}/events`);

    es.onmessage = (msg: MessageEvent) => {
      retryCount = 0; // 收到任意消息说明连接健康
      let event: SSEEvent;
      try {
        event = JSON.parse(msg.data as string) as SSEEvent;
      } catch {
        // 解析失败：跳过，不崩
        // eslint-disable-next-line no-console
        console.error("[sse] 无法解析事件：", msg.data);
        return;
      }
      // 终态事件 → 主动关闭，防 EventSource 死循环重连
      if (event.type === "status" && isTerminal(event.state)) {
        try {
          handlers.onEvent(event);
        } finally {
          handlers.onTerminal?.(event.state!);
          teardown();
        }
        return;
      }
      handlers.onEvent(event);
    };

    es.onerror = () => {
      if (stopped) return;
      retryCount += 1;
      handlers.onError?.(new Error("SSE 连接中断"));
      if (retryCount >= MAX_RETRIES) {
        // 重连连续失败 → 轮询兜底
        if (es) {
          es.onmessage = null;
          es.onerror = null;
          es.close();
          es = null;
        }
        startPolling();
      }
      // 否则 EventSource 内置自动重连（约 3s）继续
    };
  }

  open();

  return { stop: teardown };
}
