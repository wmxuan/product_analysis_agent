// 共享 UI：状态徽标 + 三态（loading/empty/error）+ 新鲜度徽标。
// 9 组件与 3 页面复用，保持一致呈现。

import type { ReactNode } from "react";
import type { TaskStatus } from "../types";

/** 状态 → 徽标 class（对应 global.css）。 */
export function statusBadgeClass(status: TaskStatus): string {
  switch (status) {
    case "PENDING":
    case "INTENT":
    case "KNOWLEDGE":
    case "FRESHNESS":
    case "PLANNING":
    case "SEARCHING":
    case "JUDGING":
    case "WRITING":
      return "badge badge-active";
    case "REVIEW":
      return "badge badge-review";
    case "DONE":
      return "badge badge-done";
    case "FAILED":
      return "badge badge-failed";
    case "CANCELLED":
      return "badge badge-cancel";
    default:
      return "badge badge-unknown";
  }
}

/** 状态 → 中文标签。 */
export function statusLabel(status: TaskStatus): string {
  const m: Record<TaskStatus, string> = {
    PENDING: "排队中",
    INTENT: "理解意图",
    KNOWLEDGE: "检索知识",
    FRESHNESS: "评估新鲜度",
    PLANNING: "规划搜索",
    SEARCHING: "搜索中",
    JUDGING: "评估覆盖",
    WRITING: "撰写报告",
    REVIEW: "待确认",
    DONE: "已完成",
    FAILED: "失败",
    CANCELLED: "已取消",
  };
  return m[status] ?? status;
}

/** 状态 → 任务卡片 class（顶边框颜色）。 */
export function taskCardClass(status: TaskStatus): string {
  if (status === "DONE") return "task-card done";
  if (status === "FAILED") return "task-card failed";
  if (status === "CANCELLED") return "task-card";
  if (status === "REVIEW") return "task-card review";
  const active: TaskStatus[] = [
    "PENDING",
    "INTENT",
    "KNOWLEDGE",
    "FRESHNESS",
    "PLANNING",
    "SEARCHING",
    "JUDGING",
    "WRITING",
  ];
  return active.includes(status) ? "task-card active" : "task-card";
}

/** 新鲜度徽标。 */
export function freshnessBadge(status: string): { cls: string; icon: string; label: string } {
  if (status === "fresh") return { cls: "badge badge-fresh", icon: "🟢", label: "新鲜" };
  if (status === "stale") return { cls: "badge badge-stale", icon: "🔴", label: "过时" };
  return { cls: "badge badge-unknown", icon: "🟡", label: "未知" };
}

export function StatusBadge({ status }: { status: TaskStatus }) {
  return <span className={statusBadgeClass(status)}>{statusLabel(status)}</span>;
}

export function Spinner({ label = "加载中" }: { label?: string }) {
  return (
    <div className="state">
      <div className="spinner" />
      <div className="msg">{label}</div>
    </div>
  );
}

export function EmptyState({ icon = "📋", title, hint }: { icon?: string; title: string; hint?: string }) {
  return (
    <div className="state">
      <div className="ico">{icon}</div>
      <div className="msg">
        <strong>{title}</strong>
        {hint ? <div className="muted">{hint}</div> : null}
      </div>
    </div>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="state">
      <div className="ico">⚠️</div>
      <div className="msg error-text">{message}</div>
      {onRetry ? (
        <button className="btn btn-ghost btn-sm" onClick={onRetry}>
          重试
        </button>
      ) : null}
    </div>
  );
}

/** 简单 toast（单最终态：成功/失败）。 */
export function Toast({ kind, message }: { kind: "ok" | "err"; message: string }) {
  return (
    <div className={`toast ${kind}`} role="status">
      {message}
    </div>
  );
}

export function Card({
  title,
  icon,
  right,
  children,
  className,
}: {
  title?: string;
  icon?: string;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`card ${className ?? ""}`}>
      {title ? (
        <div className="card-head">
          {icon ? <span className="ico">{icon}</span> : null}
          <span>{title}</span>
          {right ? <div className="right">{right}</div> : null}
        </div>
      ) : null}
      <div className="card-body">{children}</div>
    </div>
  );
}
