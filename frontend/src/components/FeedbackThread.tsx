// 反馈线程 + 确认栏（人在环上）。
// FeedbackThread：反馈历史 + 输入框 → POST /feedback，等待增量 section 事件。
// ConfirmBar：report_ready 后出现「确认定稿」→ POST /confirm → DONE。
// 两者在 report_ready 后同时可用（反馈 or 确认，二选一）。

import { useState } from "react";
import type { Feedback, TaskStatus } from "../types";
import { useTaskStore } from "../store/taskStore";
import { Modal } from "./ui";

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
    <div className="fb-thread">
      <div className="muted fb-tip">
        反馈触发增量重写（round +1，最多 3 轮）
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
      ) : null}
      <div className="fb-input">
        <textarea
          className="textarea fb-textarea"
          rows={2}
          placeholder={canFeedback ? "补充意见，如「定价再细点」" : "报告就绪后可反馈"}
          value={msg}
          onChange={(e) => setMsg(e.target.value)}
          disabled={!canFeedback}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && canSubmit) void submit();
          }}
        />
        <button className="btn btn-sm" disabled={!canSubmit} onClick={() => void submit()}>
          {submitting ? "提交中…" : "反馈"}
        </button>
      </div>
    </div>
  );
}

export function ConfirmBar({
  status,
  reportReady,
  versions,
  reportVersion,
}: {
  status: TaskStatus | null;
  reportReady: boolean;
  /** 该任务全部版本号（升序），>1 时弹窗内让用户选要入库的版本 */
  versions: number[];
  /** 当前查看的版本号，作为弹窗默认选中 */
  reportVersion: number;
}) {
  const confirm = useTaskStore((s) => s.confirm);
  const submitting = useTaskStore((s) => s.submitting);

  // 确认定稿弹窗 + 选定版本
  const [showDialog, setShowDialog] = useState(false);
  const [sel, setSel] = useState<number>(reportVersion);

  if (!reportReady || status !== "REVIEW") return null;

  const multi = versions.length > 1;

  const openDialog = () => {
    // 默认选当前查看的版本（若无效则回退最新）
    setSel(versions.includes(reportVersion) ? reportVersion : versions[versions.length - 1]);
    setShowDialog(true);
  };

  const onConfirm = async () => {
    setShowDialog(false);
    await confirm(multi ? sel : undefined);
  };

  return (
    <>
      <div className="confirm-bar">
        <div className="txt">
          <strong>报告已就绪</strong>。确认定稿后将入库知识库，供后续研究复用。
        </div>
        <button className="btn" disabled={submitting} onClick={openDialog}>
          {submitting ? "处理中…" : "✅ 确认定稿"}
        </button>
      </div>

      <Modal
        open={showDialog}
        title="确认定稿"
        icon="✅"
        onClose={() => (submitting ? undefined : setShowDialog(false))}
        width={460}
      >
        <div className="confirm-dialog">
          {multi ? (
            <>
              <div className="confirm-message">
                请选择要<strong>保存进知识库</strong>的版本。
                仅选定版本入库，其余版本不在知识库显示：
              </div>
              <div className="version-pick">
                {versions.map((v) => (
                  <label
                    key={v}
                    className={`version-opt ${sel === v ? "selected" : ""}`}
                  >
                    <input
                      type="radio"
                      name="confirm-version"
                      checked={sel === v}
                      onChange={() => setSel(v)}
                      disabled={submitting}
                    />
                    <span>版本 {v}</span>
                    {v === reportVersion ? (
                      <span className="muted" style={{ fontSize: 12, marginLeft: 4 }}>
                        （当前查看）
                      </span>
                    ) : null}
                  </label>
                ))}
              </div>
            </>
          ) : (
            <div className="confirm-message">
              确认定稿版本 {sel}？确认后入库知识库，供后续研究复用。
            </div>
          )}
          <div className="confirm-actions">
            <button
              className="btn btn-ghost"
              onClick={() => setShowDialog(false)}
              disabled={submitting}
            >
              取消
            </button>
            <button
              className="btn"
              onClick={() => void onConfirm()}
              disabled={submitting}
            >
              {submitting ? "处理中…" : "确认定稿"}
            </button>
          </div>
        </div>
      </Modal>
    </>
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
