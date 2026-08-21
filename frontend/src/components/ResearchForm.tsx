// 研究输入表单（纯表单，无外壳）。
// 复用方：NewResearchModal（弹窗内）、历史 ResearchInput（已移除）。
// 设计：自己只管 topic/depth 的输入态；提交后调 startResearch，把生成的 taskId
//   通过 onCreated 回调交给外层（外层决定是 navigate 还是别的）。

import { useState } from "react";
import type { Depth } from "../types";
import { useTaskStore } from "../store/taskStore";

const DEPTHS: { v: Depth; label: string; hint: string }[] = [
  { v: "light", label: "轻量", hint: "快速概览" },
  { v: "standard", label: "标准", hint: "6 步完整" },
  { v: "deep", label: "深度", hint: "多轮搜索" },
];

export function ResearchForm({
  onCreated,
  submitLabel = "开始研究 →",
  autoFocus = true,
}: {
  onCreated: (taskId: string) => void;
  submitLabel?: string;
  autoFocus?: boolean;
}) {
  const [topic, setTopic] = useState("");
  const [depth, setDepth] = useState<Depth>("standard");
  const startResearch = useTaskStore((s) => s.startResearch);
  const submitting = useTaskStore((s) => s.submitting);
  const error = useTaskStore((s) => s.error);

  const trimmed = topic.trim();
  const canSubmit = trimmed.length > 0 && !submitting;

  const submit = async () => {
    if (!canSubmit) return;
    const id = await startResearch(trimmed, depth);
    if (id) onCreated(id);
  };

  return (
    <div className="row-flex" style={{ marginBottom: 12, gap: 12, flexWrap: "wrap" }}>
      <input
        className="input"
        style={{ flex: 1, minWidth: 260 }}
        placeholder="输入要研究的竞品，例如「研究 Coze」"
        value={topic}
        onChange={(e) => setTopic(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && canSubmit) void submit();
        }}
        disabled={submitting}
        autoFocus={autoFocus}
      />
      <button className="btn" disabled={!canSubmit} onClick={() => void submit()}>
        {submitting ? "提交中…" : submitLabel}
      </button>
      <div className="row-flex" style={{ gap: 12, flexWrap: "wrap", marginTop: 4 }}>
        <span className="muted" style={{ fontSize: 12 }}>
          研究深度：
        </span>
        <div className="segmented">
          {DEPTHS.map((d) => (
            <button
              key={d.v}
              className={depth === d.v ? "active" : ""}
              onClick={() => setDepth(d.v)}
              disabled={submitting}
              title={d.hint}
            >
              {d.label}
            </button>
          ))}
        </div>
        <span className="muted" style={{ fontSize: 12 }}>
          {DEPTHS.find((d) => d.v === depth)?.hint}
        </span>
      </div>
      {error ? (
        <div className="error-text" style={{ marginTop: 10, fontSize: 13 }}>
          ⚠️ {error}
        </div>
      ) : null}
    </div>
  );
}
