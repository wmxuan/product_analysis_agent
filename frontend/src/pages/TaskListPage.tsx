// 任务历史列表页。GET /tasks 列表 + 状态徽标 + 新建按钮。
// 三态：加载中 / 空状态（引导） / 错误（重试）。

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError, NetworkError } from "../api/restClient";
import type { TaskListItem, TaskStatus } from "../types";
import { statusLabel, taskCardClass } from "../components/ui";
import { ErrorState, Spinner } from "../components/ui";

export function TaskListPage() {
  const [items, setItems] = useState<TaskListItem[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const navigate = useNavigate();

  const load = async () => {
    setErr(null);
    setItems(null);
    try {
      const { tasks } = await api.listTasks();
      setItems(tasks);
    } catch (e) {
      setErr(msg(e));
    }
  };

  useEffect(() => {
    void load();
  }, []);

  return (
    <div className="page">
      <div className="page-head">
        <h1>任务历史</h1>
        <button className="btn" onClick={() => navigate("/task/new")}>
          + 新建研究
        </button>
      </div>

      {err ? (
        <ErrorState message={err} onRetry={load} />
      ) : items === null ? (
        <Spinner label="加载任务列表…" />
      ) : items.length === 0 ? (
        <div className="card">
          <div className="card-body">
            <div className="state">
              <div className="ico">🔬</div>
              <div className="msg">
                <strong>还没有研究任务</strong>
                <div className="muted">点击「新建研究」开始第一次竞品研究</div>
              </div>
              <button className="btn" onClick={() => navigate("/task/new")} style={{ marginTop: 8 }}>
                开始第一份研究 →
              </button>
            </div>
          </div>
        </div>
      ) : (
        <div className="task-list">
          {items.map((t) => (
            <div
              key={t.id}
              className={taskCardClass(t.status)}
              onClick={() => navigate(`/task/${t.id}`)}
            >
              <div className="topic">{t.entity ?? t.topic}</div>
              <div className="meta">
                <span className={`badge ${badgeCls(t.status)}`}>{statusLabel(t.status)}</span>
                <span className="tag">{t.depth}</span>
                <span>· {fmt(t.updated_at || t.created_at)}</span>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function badgeCls(status: TaskStatus): string {
  if (status === "DONE") return "badge-done";
  if (status === "FAILED") return "badge-failed";
  if (status === "REVIEW") return "badge-review";
  if (status === "CANCELLED") return "badge-cancel";
  return "badge-active";
}

function fmt(iso: string): string {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(
      d.getMinutes(),
    ).padStart(2, "0")}`;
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
