// 研究控制台（核心页）。
// 双模式：/task/new → 仅 ResearchInput；/task/:id → 挂载后 loadTask 恢复 + 按状态开 SSE/拉报告。
// 组装 7 个面板：进度流 / 覆盖度 / 动态库 / 报告 / 反馈 / 确认 / 知识库。

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useTaskStore } from "../store/taskStore";
import { ResearchInput } from "../components/ResearchInput";
import { ProgressStream } from "../components/ProgressStream";
import { CoveragePanel } from "../components/CoveragePanel";
import { DynamicLibrary } from "../components/DynamicLibrary";
import { ReportViewer } from "../components/ReportViewer";
import { ConfirmBar, FeedbackThread } from "../components/FeedbackThread";
import { KnowledgePanel } from "../components/KnowledgePanel";
import { Card, StatusBadge, Toast } from "../components/ui";

export function TaskDetailPage() {
  const { id } = useParams<{ id?: string }>();
  const navigate = useNavigate();

  const task = useTaskStore((s) => s.task);
  const status = useTaskStore((s) => s.status);
  const events = useTaskStore((s) => s.events);
  const coverage = useTaskStore((s) => s.coverage);
  const report = useTaskStore((s) => s.report);
  const reportVersion = useTaskStore((s) => s.reportVersion);
  const feedbacks = useTaskStore((s) => s.feedbacks);
  const loading = useTaskStore((s) => s.loading);
  const error = useTaskStore((s) => s.error);
  const sseActive = useTaskStore((s) => s.sseActive);

  const loadTask = useTaskStore((s) => s.loadTask);
  const refreshReport = useTaskStore((s) => s.refreshReport);
  const cancel = useTaskStore((s) => s.cancel);
  const reset = useTaskStore((s) => s.reset);

  // 卸载时清状态 / 关 SSE
  useEffect(() => {
    return () => {
      reset();
    };
  }, [reset]);

  // /task/:id → 加载（避免 startResearch 已设置后重复加载）
  const loadedRef = useRef<string | null>(null);
  useEffect(() => {
    if (id && loadedRef.current !== id) {
      loadedRef.current = id;
      void loadTask(id);
    }
  }, [id, loadTask]);

  // reportReady：report_ready 事件 或 status===REVIEW
  const reportReady = useMemo(
    () => events.some((e) => e.type === "report_ready") || status === "REVIEW",
    [events, status],
  );

  // 最近一节 step（高亮）
  const latestSectionStep = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.type === "section" && e.section?.step) return e.section.step;
    }
    return undefined;
  }, [events]);

  const versions = useMemo(() => {
    const arr: number[] = [];
    for (let v = 1; v <= reportVersion; v++) arr.push(v);
    return arr;
  }, [reportVersion]);

  const [toast, setToast] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);
  const flash = (kind: "ok" | "err", msg: string) => {
    setToast({ kind, msg });
    setTimeout(() => setToast(null), 2400);
  };

  const onCancel = async () => {
    const ok = await cancel();
    flash(ok ? "ok" : "err", ok ? "已取消任务" : "取消失败");
    if (ok) setTimeout(() => navigate("/"), 800);
  };

  // /task/new 且尚未提交 → 仅显示输入区
  const isNew = !id && !task;
  if (isNew) {
    return (
      <div className="page">
        <ResearchInput
          onCreated={(tid) => {
            loadedRef.current = tid;
            navigate(`/task/${tid}`, { replace: true });
          }}
        />
      </div>
    );
  }

  if (loading && !task) {
    return (
      <div className="page">
        <div className="page-head">
          <h1>研究控制台</h1>
        </div>
        <Card title="加载任务" icon="⏳">
          <div className="state">
            <div className="spinner" />
            <div className="msg">正在恢复任务状态…</div>
          </div>
        </Card>
      </div>
    );
  }

  const active = status != null && !isTerminalStatus(status);
  const showCancel = active && status !== "REVIEW";

  return (
    <div className="page">
      <div className="page-head">
        <h1>{task?.entity ?? task?.topic ?? "研究控制台"}</h1>
        <div className="row-flex">
          {status ? <StatusBadge status={status} /> : null}
          {sseActive ? <span className="tag">● SSE 实时</span> : null}
          {showCancel ? (
            <button className="btn btn-danger btn-sm" onClick={() => void onCancel()}>
              取消任务
            </button>
          ) : null}
        </div>
      </div>

      {error ? (
        <div className="error-text" style={{ marginBottom: 12 }}>
          ⚠️ {error}
        </div>
      ) : null}

      <div className="detail-grid">
        {/* 左列：进度流 + 动态库 */}
        <Card title="研究进度流" icon="📡">
          <ProgressStream events={events} />
        </Card>

        {/* 右列上：覆盖度 + 知识库 */}
        <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
          <Card title="覆盖度" icon="🧠">
            <CoveragePanel coverage={{ ...coverage, ...(report?.coverage ?? {}) }} />
          </Card>
          <Card title="历史知识命中" icon="🗃️">
            <KnowledgePanel hits={task?.knowledge_hits ?? []} />
          </Card>
        </div>

        {/* 全宽：动态库 */}
        <Card title="动态素材库" icon="🗂️" className="full">
          <DynamicLibrary events={events} />
        </Card>

        {/* 全宽：报告 + 反馈/确认 */}
        <Card
          title="研究报告"
          icon="📝"
          className="full"
          right={
            reportVersion > 1 ? (
              <span className="muted" style={{ fontSize: 12 }}>
                当前 v{reportVersion}
              </span>
            ) : null
          }
        >
          <ReportViewer
            report={report}
            reportVersion={reportVersion}
            versions={versions}
            onSwitchVersion={(v) => void refreshReport(v)}
            latestSectionStep={latestSectionStep}
          />
          <FeedbackThread feedbacks={feedbacks} status={status} reportReady={reportReady} />
          <ConfirmBar status={status} reportReady={reportReady} />
        </Card>
      </div>

      {toast ? <Toast kind={toast.kind} message={toast.msg} /> : null}
    </div>
  );
}

function isTerminalStatus(s: string): boolean {
  return s === "DONE" || s === "FAILED" || s === "CANCELLED";
}
