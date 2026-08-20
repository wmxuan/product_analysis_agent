// 反馈线程 + 确认栏（人在环上）。
// FeedbackThread：反馈历史 + 输入框 → POST /feedback，等待增量 section 事件。
// ConfirmBar：report_ready 后出现「确认定稿」→ POST /confirm → DONE。
// 两者在 report_ready 后同时可用（反馈 or 确认，二选一）。

import { useState } from "react";
import type { Feedback, TaskStatus } from "../types";
import { useTaskStore } from "../store/taskStore";

export function FeedbackThread({
  feedbacks,
  status,
  reportReady,
}: {
  feedbacks: Feedback[];
  status: TaskStatus | null;
  reportReady: boolean;
}) {
  const [msg, setMsg] = useState("");
  const submitFeedback = useTaskStore((s) => s.submitFeedback);
  const submitting = useTaskStore((s) => s.submitting);

  const canFeedback = reportReady && status === "REVIEW" && !submitting;
  const canSubmit = canFeedback && msg.trim().length > 0;

  const submit = async () => {
    if (!canSubmit) return;
    const ok = await submitFeedback(msg.trim());
    if (ok) setMsg("");
  };

  return (
    <div>
      <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
        反馈意见将触发增量重写（round +1，最多 3 轮）。每轮会逐节重建报告。
      </div>
      {feedbacks.length > 0 ? (
        <div className="fb-list">
          {feedbacks.map((f) => (
            <div key={f.id} className="fb-item">
              <div className="meta">
                第 {f.round ?? "—"} 轮 · {fmt(f.created_at)}
              </div>
              {f.message}
            </div>
          ))}
        </div>
      ) : (
        <div className="muted" style={{ fontSize: 12, marginBottom: 8 }}>
          暂无反馈记录
        </div>
      )}
      <div className="fb-input">
        <textarea
          className="textarea"
          placeholder={canFeedback ? "补充意见，如「定价再细点」「补充最新功能」" : "报告就绪后可在此反馈"}
          value={msg}
          onChange={(e) => setMsg(e.target.value)}
          disabled={!canFeedback}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && canSubmit) void submit();
          }}
        />
        <button className="btn" disabled={!canSubmit} onClick={() => void submit()}>
          {submitting ? "提交中…" : "反馈"}
        </button>
      </div>
    </div>
  );
}

export function ConfirmBar({
  status,
  reportReady,
}: {
  status: TaskStatus | null;
  reportReady: boolean;
}) {
  const confirm = useTaskStore((s) => s.confirm);
  const submitting = useTaskStore((s) => s.submitting);

  if (!reportReady || status !== "REVIEW") return null;

  return (
    <div className="confirm-bar">
      <div className="txt">
        <strong>报告已就绪</strong>。确认定稿后将入库知识库，供后续研究复用。
      </div>
      <button className="btn" disabled={submitting} onClick={() => void confirm()}>
        {submitting ? "处理中…" : "✅ 确认定稿"}
      </button>
    </div>
  );
}

function fmt(iso: string | null): string {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso;
  }
}

function pad(n: number): string {
  return String(n).padStart(2, "0");
}
