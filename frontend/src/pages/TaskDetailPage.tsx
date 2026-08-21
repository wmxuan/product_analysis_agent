// 未定稿任务详情页（路由 /taskList/details/:id）。
// 职责：恢复任务状态 + 按 status 开 SSE/拉报告 + 组装未定稿才能用的面板
//   （进度流 / 动态库 / 反馈线 / 确认定稿）。
// 与 KnowledgeDetailPage 共用 ReportView（报告+覆盖度+版本切换），各自加独有操作。
//
// 状态守卫：
//   - 进入时若任务已 DONE → 已落库，重定向到 /knowledge/details/:id
//   - 用户在 REVIEW 时点「确认定稿」→ task.status 变 DONE → 立即重定向到知识库详情
//     （方案2B：确认后自动跳转，避免用户面对"刚确认但页面没变"的困惑）

import { useEffect, useMemo, useState, type CSSProperties } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useTaskStore } from "../store/taskStore";
import { ProgressStream } from "../components/ProgressStream";
import { DynamicLibrary } from "../components/DynamicLibrary";
import { ReportViewer } from "../components/ReportViewer";
import { COVERAGE_STEPS } from "../types";
import { FeedbackThread, ConfirmBar } from "../components/FeedbackThread";
import { KnowledgePanel } from "../components/KnowledgePanel";
import { Card, StatusBadge, Toast } from "../components/ui";

/** 6 维覆盖度 → 配色 CSS 变量（与 CoveragePanel 的 STEP_COLOR 一致） */
const COV_COLOR_VAR: Record<string, string> = {
  background: "var(--step-bg)",
  solution: "var(--step-solution)",
  technology: "var(--step-technology)",
  decision: "var(--step-decision)",
  business: "var(--step-business)",
  risk: "var(--step-risk)",
};

export function TaskDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();

  const task = useTaskStore((s) => s.task);
  const status = useTaskStore((s) => s.status);
  const events = useTaskStore((s) => s.events);
  const coverage = useTaskStore((s) => s.coverage);
  const report = useTaskStore((s) => s.report);
  const reportVersion = useTaskStore((s) => s.reportVersion);
  const versions = useTaskStore((s) => s.versions);
  const feedbacks = useTaskStore((s) => s.feedbacks);
  const loading = useTaskStore((s) => s.loading);
  const error = useTaskStore((s) => s.error);
  const sseActive = useTaskStore((s) => s.sseActive);

  const loadTask = useTaskStore((s) => s.loadTask);
  const switchVersion = useTaskStore((s) => s.switchVersion);
  const cancel = useTaskStore((s) => s.cancel);
  const reset = useTaskStore((s) => s.reset);

  // 卸载时清状态 / 关 SSE
  useEffect(() => {
    return () => {
      reset();
    };
  }, [reset]);

  // 路由 id → 加载（用 loadedRef 防重复加载；切换任务时 loadTask 会重置）
  const loadedRef = useState<{ current: string | null }>({ current: null })[0];
  useEffect(() => {
    if (id && loadedRef.current !== id) {
      loadedRef.current = id;
      void loadTask(id);
    }
  }, [id, loadTask, loadedRef]);

  // 状态守卫：已 DONE（已落库）→ 跳知识库详情（不应该再走未定稿页）
  useEffect(() => {
    if (status === "DONE" && id) {
      navigate(`/knowledge/details/${id}`, { replace: true });
    }
  }, [status, id, navigate]);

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

  // 覆盖度：6 维分别展示（背景/方案/技术/决策/商业/风险），用于进度流标题内联
  const covVals = useMemo(
    () =>
      COVERAGE_STEPS.map((s) => ({
        key: s.key,
        label: s.label,
        v: Math.max(0, Math.min(100, Number(coverage[s.key] ?? 0))),
      })),
    [coverage],
  );

  const [toast, setToast] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);
  const flash = (kind: "ok" | "err", msg: string) => {
    setToast({ kind, msg });
    setTimeout(() => setToast(null), 2400);
  };

  // 右栏抽屉状态：默认展开，可收起隐藏到右侧
  const [railOpen, setRailOpen] = useState(true);
  // 顶部进度流展开状态：true=完全展开（占满中间区），false=收缩为 3 行（默认）
  // 内嵌报告区顶部，参考市面 AI 产品（如 ChatGPT/Claude 思考过程）的折叠展开模式
  const [streamExpanded, setStreamExpanded] = useState(false);

  const onCancel = async () => {
    const ok = await cancel();
    flash(ok ? "ok" : "err", ok ? "已取消任务" : "取消失败");
    if (ok) setTimeout(() => navigate("/taskList"), 800);
  };

  if (loading && !task) {
    return (
      <div className="workspace-detail">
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
    <div className={`workspace-detail${railOpen ? "" : " rail-closed"}`}>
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
          {/* 抽屉切换按钮：展开时显示收起，收起时显示展开 */}
          <button
            className="btn btn-sm rail-toggle"
            onClick={() => setRailOpen((v) => !v)}
            title={railOpen ? "收起右侧栏" : "展开右侧栏"}
          >
            {railOpen ? "⟩" : "⟨"}
          </button>
        </div>
      </div>

      {error ? (
        <div className="error-text" style={{ marginBottom: 12 }}>
          ⚠️ {error}
        </div>
      ) : null}

      {/* 三栏式工作区：
          中栏：进度流内嵌报告区顶部（默认 3 行，可完全展开） + Perplexity 式报告居中 + 反馈底
          右栏：Notion 式垂直堆叠 + 可收起抽屉 */}
      <div className="detail-workspace">
        {/* ===== 中栏：进度流（顶，内嵌报告区） + 报告（中） + 反馈（底） ===== */}
        <div className="detail-center">
          {/* 单一大模块：研究报告（进度流 + 报告 + 反馈 全部内嵌，单一滚动条）
              中间区域不再切分三个模块——进度流在顶部、报告在中部、反馈在底部，
              共用卡片 body 的唯一滚动条 */}
          <Card
            title="研究报告"
            icon="📝"
            className="report-card-embed"
            right={
              <>
                {/* {sseActive ? <span className="tag">● SSE 实时</span> : null} */}
                {reportVersion > 1 ? (
                  <span className="muted" style={{ fontSize: 12 }}>
                    当前 v{reportVersion}
                  </span>
                ) : null}
              </>
            }
          >
            {/* 进度流：内嵌顶部（市面常见风格，参考 ChatGPT/Claude 思考过程）
                collapsed=3 行实时尾部（overflow hidden，无滚动条，自动滚到最新）；
                expanded=完全打开行内铺开（由卡片 body 统一滚动，不产生第二个滚动条） */}
            <div className={`stream-strip${streamExpanded ? " expanded" : " collapsed"}`}>
              <div
                className="stream-head"
                role="button"
                tabIndex={0}
                onClick={() => setStreamExpanded((v) => !v)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setStreamExpanded((v) => !v);
                  }
                }}
                title={streamExpanded ? "收缩为 3 行" : "完全展开"}
              >
                <div className="stream-left">
                  <span className="stream-title">
                    {sseActive ? (
                      <span className="stream-live" title="实时研究中" />
                    ) : (
                      <span className="stream-done" title="已停止">✓</span>
                    )}
                    <span className="stream-label">
                      {sseActive ? "研究中" : "研究进度"}
                    </span>
                    {events.length > 0 ? (
                      <span className="stream-count">{events.length} 条</span>
                    ) : null}
                  </span>
                  {/* 覆盖度：6 维分别内联展示（标题内），不单独占卡片 */}
                  <span className="stream-cov" title="覆盖度（6 维）">
                    {covVals.map((d) => {
                      const positive = d.v > 0;
                      return (
                        <span
                          key={d.key}
                          className={`cov-dim${positive ? " positive" : ""}`}
                          style={{ "--dim-color": COV_COLOR_VAR[d.key] } as CSSProperties}
                          title={`${d.label} ${d.v}%`}
                        >
                          <span className="dot" />
                          <span className="lbl">{d.label}</span>
                          <span className="pct">{d.v}%</span>
                        </span>
                      );
                    })}
                  </span>
                </div>
                <span className="stream-toggle">
                  <span className={`caret-rot${streamExpanded ? " open" : ""}`}>▾</span>
                </span>
              </div>
              <ProgressStream events={events} compact expanded={streamExpanded} />
            </div>

            {/* 报告内容（Perplexity 式居中，逐节生成） */}
            <ReportViewer
              report={report}
              reportVersion={reportVersion}
              versions={versions}
              onSwitchVersion={(v) => void switchVersion(v)}
              latestSectionStep={latestSectionStep}
            />

            {/* 反馈与确认：内嵌底部 */}
            <div className="report-feedback">
              <div className="rf-head">
                <span className="ico">💬</span>
                <span className="rf-title">反馈与确认</span>
                {reportReady ? (
                  <span className="rf-ready">报告已就绪，可反馈或确认定稿</span>
                ) : (
                  <span className="rf-wait">研究进行中，报告就绪后可反馈</span>
                )}
              </div>
              <FeedbackThread
                feedbacks={feedbacks}
                status={status}
                reportReady={reportReady}
              />
              <ConfirmBar
                status={status}
                reportReady={reportReady}
                versions={versions}
                reportVersion={reportVersion}
              />
            </div>
          </Card>
        </div>

        {/* ===== 右栏抽屉：两模块各占一半，内部滚动 ===== */}
        <aside className="detail-rail">
          {/* 动态素材库 */}
          <Card title="动态素材库" icon="🗂️" className="rail-card rail-library">
            <DynamicLibrary events={events} />
          </Card>

          {/* 历史知识命中 */}
          <Card title="历史知识命中" icon="🗃️" className="rail-card rail-knowledge">
            <KnowledgePanel hits={task?.knowledge_hits ?? []} />
          </Card>
        </aside>
      </div>

      {toast ? <Toast kind={toast.kind} message={toast.msg} /> : null}
    </div>
  );
}

function isTerminalStatus(s: string): boolean {
  return s === "DONE" || s === "FAILED" || s === "CANCELLED";
}
