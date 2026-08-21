// 知识库页。GET /knowledge/reports 列表 + 搜索框 + 标记过时（乐观更新徽标）。

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError, NetworkError } from "../api/restClient";
import type { KnowledgeSearchHit, ReportMeta } from "../types";
import { COVERAGE_STEPS } from "../types";
import { ConfirmDialog, ErrorState, Spinner, Toast, freshnessBadge } from "../components/ui";

export function KnowledgeLibraryPage() {
  const [reports, setReports] = useState<ReportMeta[] | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const [q, setQ] = useState("");
  const [results, setResults] = useState<KnowledgeSearchHit[] | null>(null);
  const [searching, setSearching] = useState(false);

  // 删除二次确认
  const [delTarget, setDelTarget] = useState<ReportMeta | null>(null);
  const [deleting, setDeleting] = useState(false);
  // 删除失败的错误：留在弹窗内展示，不抹掉知识库列表
  const [delErr, setDelErr] = useState<string | null>(null);
  // 删除成功 toast（全区 fixed 定位）
  const [toast, setToast] = useState<{ kind: "ok" | "err"; msg: string } | null>(null);
  const flash = (kind: "ok" | "err", msg: string) => {
    setToast({ kind, msg });
    setTimeout(() => setToast(null), 2400);
  };

  const navigate = useNavigate();

  const load = async () => {
    setErr(null);
    setReports(null);
    try {
      const { reports } = await api.listReports();
      setReports(reports);
    } catch (e) {
      setErr(msg(e));
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const onSearch = async () => {
    if (!q.trim()) return;
    setSearching(true);
    try {
      const { results } = await api.searchKnowledge(q.trim());
      setResults(results);
    } catch (e) {
      setErr(msg(e));
    } finally {
      setSearching(false);
    }
  };

  const onMarkStale = async (reportId: number) => {
    // 乐观更新：立即变 🔴，失败回滚
    const prev = reports;
    setReports((cur) =>
      (cur ?? []).map((r) =>
        r.report_id === reportId ? { ...r, freshness_status: "stale" } : r,
      ),
    );
    try {
      await api.markStale(reportId);
    } catch (e) {
      setReports(prev);
      setErr(msg(e));
    }
  };

  const onDeleteConfirm = async () => {
    if (!delTarget) return;
    setDeleting(true);
    setDelErr(null);
    try {
      await api.deleteTask(delTarget.task_id);
      // 本地立即移除
      setReports((cur) => (cur ?? []).filter((r) => r.task_id !== delTarget.task_id));
      setDelTarget(null);
      flash("ok", "知识已删除");
    } catch (e) {
      // 失败：保留弹窗，把原因展示在弹窗内，不抹掉列表
      setDelErr(msg(e));
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="page">
      <div className="page-head">
        <h1>知识库</h1>
        <span className="muted" style={{ fontSize: 13 }}>
          已确认报告沉淀为长期记忆，供后续研究复用
        </span>
      </div>

      {/* 搜索 */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-body">
          <div className="lib-search">
            <input
              className="input"
              placeholder="搜索知识库（如 Coze、定价、技术栈）"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void onSearch();
              }}
            />
            <button className="btn" disabled={!q.trim() || searching} onClick={() => void onSearch()}>
              {searching ? "搜索中…" : "搜索"}
            </button>
          </div>
          {results ? (
            <div className="search-results">
              {results.length === 0 ? (
                <div className="muted" style={{ fontSize: 13 }}>
                  无命中结果
                </div>
              ) : (
                results.map((r, i) => (
                  <div key={i} className="sr-item">
                    <div className="src">
                      {r.type === "report" ? "📄 报告块" : "🧩 知识块"} · score{" "}
                      {r.score.toFixed(4)} · {r.title ?? r.task_id.slice(0, 8)}
                    </div>
                    <div className="snippet">{r.content.slice(0, 200)}</div>
                  </div>
                ))
              )}
            </div>
          ) : null}
        </div>
      </div>

      {/* 报告列表 */}
      {err ? (
        <ErrorState message={err} onRetry={() => void load()} />
      ) : reports === null ? (
        <Spinner label="加载知识库…" />
      ) : reports.length === 0 ? (
        <div className="card">
          <div className="card-body">
            <div className="state">
              <div className="ico">📚</div>
              <div className="msg">
                <strong>知识库为空</strong>
                <div className="muted">确认研究报告后，它会沉淀到这里</div>
              </div>
            </div>
          </div>
        </div>
      ) : (
        <div className="report-list">
          {reports.map((r) => {
            const fb = freshnessBadge(r.freshness_status);
            const cov = avgCoverage(r.coverage);
            return (
              <div key={r.report_id} className={`report-card ${r.freshness_status}`}>
                <div className="topic">{r.topic}</div>
                <div className="row">
                  <span className={fb.cls}>{fb.icon} {fb.label}</span>
                  <span className="tag">v{r.version}</span>
                  <span>· 覆盖 {cov}%</span>
                </div>
                <div className="row">
                  <span>研究于 {fmt(r.researched_at)}</span>
                </div>
                <div className="actions">
                  <button
                    className="btn btn-ghost btn-sm"
                    onClick={() => navigate(`/knowledge/details/${r.task_id}`)}
                  >
                    查看详情
                  </button>
                  <button
                    className="btn btn-ghost btn-sm"
                    onClick={() => void onMarkStale(r.report_id)}
                    disabled={r.freshness_status === "stale"}
                  >
                    标记过时
                  </button>
                  <button
                    className="btn btn-ghost btn-sm btn-danger-ghost"
                    onClick={() => {
                      setDelErr(null);
                      setDelTarget(r);
                    }}
                    title="删除此知识"
                  >
                    删除
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={delTarget !== null}
        title="删除知识"
        danger
        loading={deleting}
        confirmLabel="删除"
        message={
          delErr ? (
            <span className="error-text">{delErr}</span>
          ) : (
            <>
              确定要删除知识「{delTarget?.topic}」吗？
              <br />
              <span className="muted" style={{ fontSize: 12 }}>
                删除后该内容将从知识库移除，不再显示，也不会回到任务列表。
              </span>
            </>
          )
        }
        onConfirm={() => void onDeleteConfirm()}
        onClose={() => (deleting ? undefined : setDelTarget(null))}
      />

      {toast ? <Toast kind={toast.kind} message={toast.msg} /> : null}
    </div>
  );
}

function avgCoverage(cov: Record<string, number>): number {
  const vals = COVERAGE_STEPS.map((s) => cov[s.key] ?? 0);
  if (vals.length === 0) return 0;
  return Math.round(vals.reduce((a, b) => a + b, 0) / vals.length);
}

function fmt(iso: string | null): string {
  if (!iso) return "—";
  try {
    const d = new Date(iso);
    return `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()}`;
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
