// 任务工作台左栏：未归档任务列表（ChatGPT 式 sidebar）。
// 复用方：TaskListPage 双栏外壳。
// 职责：
//   - 拉 GET /tasks?exclude_done=true 列表（只显示未落库任务）
//   - 渲染可点击列表，点击 → navigate(/taskList/:id)
//   - 高亮当前路由选中的任务（active）
//   - 顶部「+ 新建研究」按钮 → 弹 NewResearchModal
//   - 空态引导

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, ApiError, NetworkError } from "../api/restClient";
import type { TaskListItem, TaskStatus } from "../types";
import { ConfirmDialog, Toast, statusLabel, taskCardClass } from "./ui";
import { NewResearchModal } from "./NewResearchModal";

export function TaskListSidebar() {
  const [items, setItems] = useState<TaskListItem[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [showNewModal, setShowNewModal] = useState(false);
  // 轮询刷新：进行中任务状态会变，每隔 10s 拉一次（轻量）
  const [tick, setTick] = useState(0);

  // 删除二次确认
  const [delTarget, setDelTarget] = useState<TaskListItem | null>(null);
  const [deleting, setDeleting] = useState(false);
  // 删除失败的错误：留在弹窗内展示，不抹掉任务列表
  const [delErr, setDelErr] = useState<string | null>(null);
  // 删除成功 toast（全区 fixed 定位）
  const [toast, setToast] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);
  const flash = (kind: "ok" | "err", msg: string) => {
    setToast({ kind, msg });
    setTimeout(() => setToast(null), 2400);
  };

  const navigate = useNavigate();
  const { id: activeId } = useParams<{ id: string }>();

  const load = async () => {
    setErr(null);
    try {
      const { tasks } = await api.listTasks(true);
      setItems(tasks);
    } catch (e) {
      setErr(msg(e));
    }
  };

  useEffect(() => {
    void load();
  }, [tick]);

  // 每 10s 轻量刷新一次（任务状态变化时左栏能跟上）
  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 10000);
    return () => clearInterval(t);
  }, []);

  const openDelete = (t: TaskListItem) => {
    setDelErr(null);
    setDelTarget(t);
  };

  const onDeleteConfirm = async () => {
    if (!delTarget) return;
    setDeleting(true);
    setDelErr(null);
    try {
      await api.deleteTask(delTarget.id);
      // 本地立即移除，避免等下一轮轮询
      setItems((cur) => (cur ?? []).filter((x) => x.id !== delTarget.id));
      // 若删的是当前打开的任务，跳回任务列表首页
      if (activeId === delTarget.id) navigate("/taskList");
      setDelTarget(null);
      flash("ok", "任务已删除");
    } catch (e) {
      // 失败：保留弹窗，把原因展示在弹窗内，不抹掉列表
      setDelErr(msg(e));
    } finally {
      setDeleting(false);
    }
  };

  return (
    <aside className="workspace-sidebar">
      <div className="sidebar-head">
        <span className="sidebar-title">任务列表</span>
        <button
          className="btn btn-sm sidebar-new"
          onClick={() => setShowNewModal(true)}
          title="新建研究"
        >
          + 新建
        </button>
      </div>

      <div className="sidebar-list">
        {err ? (
          <div className="sidebar-empty">
            <div className="muted" style={{ fontSize: 12 }}>⚠️ {err}</div>
            <button className="btn btn-ghost btn-sm" onClick={() => void load()}>
              重试
            </button>
          </div>
        ) : items === null ? (
          <div className="sidebar-empty">
            <div className="spinner" style={{ width: 18, height: 18 }} />
            <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>加载中…</div>
          </div>
        ) : items.length === 0 ? (
          <div className="sidebar-empty">
            <div className="ico">🔬</div>
            <div className="muted" style={{ fontSize: 12 }}>
              还没有未归档任务
            </div>
            <button className="btn btn-sm" onClick={() => setShowNewModal(true)}>
              开始第一份 →
            </button>
          </div>
        ) : (
          items.map((t) => (
            <div
              key={t.id}
              className={`sidebar-item ${activeId === t.id ? "active" : ""} ${taskCardClass(t.status).replace("task-card ", "")}`}
              role="button"
              tabIndex={0}
              onClick={() => navigate(`/taskList/${t.id}`)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  navigate(`/taskList/${t.id}`);
                }
              }}
            >
              <div className="topic">{t.entity ?? t.topic}</div>
              <div className="meta">
                <span className={`badge ${badgeCls(t.status)}`}>{statusLabel(t.status)}</span>
                <span className="muted">{fmt(t.updated_at || t.created_at)}</span>
              </div>
              <button
                className="sidebar-del"
                title="删除任务"
                aria-label="删除任务"
                onClick={(e) => {
                  e.stopPropagation();
                  openDelete(t);
                }}
              >
                ×
              </button>
            </div>
          ))
        )}
      </div>

      <NewResearchModal open={showNewModal} onClose={() => setShowNewModal(false)} />

      <ConfirmDialog
        open={delTarget !== null}
        title="删除任务"
        danger
        loading={deleting}
        confirmLabel="删除"
        message={
          delErr ? (
            <span className="error-text">{delErr}</span>
          ) : (
            <>
              确定要删除任务「{delTarget?.entity ?? delTarget?.topic}」吗？
              <br />
              <span className="muted" style={{ fontSize: 12 }}>
                删除后该任务将从列表移除，不再显示。
              </span>
            </>
          )
        }
        onConfirm={() => void onDeleteConfirm()}
        onClose={() => (deleting ? undefined : setDelTarget(null))}
      />

      {toast ? <Toast kind={toast.kind} message={toast.msg} /> : null}
    </aside>
  );
}

function badgeCls(status: TaskStatus): string {
  if (status === "FAILED") return "badge-failed";
  if (status === "REVIEW") return "badge-review";
  if (status === "CANCELLED") return "badge-cancel";
  return "badge-active";
}

function fmt(iso: string): string {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    const now = new Date();
    const sameDay = d.toDateString() === now.toDateString();
    if (sameDay) {
      return `今天 ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
    }
    return `${d.getMonth() + 1}/${d.getDate()}`;
  } catch {
    return iso;
  }
}

function msg(e: unknown): string {
  if (e instanceof NetworkError) return e.message;
  if (e instanceof ApiError) return e.detail;
  if (e instanceof Error) return e.message;
  return "未知错误";
}
