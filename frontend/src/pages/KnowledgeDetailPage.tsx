// 已落库报告详情页（路由 /knowledge/details/:id）。
// 与 TaskDetailPage 共用 ReportView，但只渲染报告文档本身（showCoverage=false，
// 不显示覆盖度卡片），并：
//   - 不开 SSE / 不显示进度流 / 不显示动态库 / 不显示反馈线 / 不显示确认定稿按钮
//
// 状态守卫：
//   - 进入时若任务未 DONE → 重定向到 /taskList/details/:id（避免已落库页渲染未定稿任务）
//
// 数据加载：
//   - 单独用 useState + api.* 拉数据，不复用 taskStore（taskStore 是为进行中任务的 SSE
//     流式更新设计的；已落库任务是只读快照，没必要污染全局 store）。

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, ApiError, NetworkError } from "../api/restClient";
import type { Report, ReportVersion, Task } from "../types";
import { normalizeCoverageKeys } from "../types";
import { ReportView } from "../components/ReportView";
import { Card, ErrorState, Spinner } from "../components/ui";

interface State {
  loading: boolean;
  error: string | null;
  task: Task | null;
  report: Report | null;
  reportVersion: number;
  versions: number[];
}

export function KnowledgeDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();

  const [state, setState] = useState<State>({
    loading: true,
    error: null,
    task: null,
    report: null,
    reportVersion: 1,
    versions: [],
  });

  // 拉数据：task + report + versions。三者独立。
  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    (async () => {
      setState((s) => ({ ...s, loading: true, error: null }));
      try {
        const [task, report, verResp] = await Promise.all([
          api.getTask(id),
          api.getReport(id),
          api.listReportVersions(id),
        ]);
        if (cancelled) return;
        const versions: number[] = (verResp.versions ?? []).map(
          (v: ReportVersion) => v.version,
        );
        setState({
          loading: false,
          error: null,
          task,
          report,
          reportVersion: report?.version ?? 1,
          versions,
        });
      } catch (e) {
        if (cancelled) return;
        setState((s) => ({ ...s, loading: false, error: msg(e) }));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [id]);

  // 状态守卫：非 DONE → 跳未定稿详情
  useEffect(() => {
    if (state.task && state.task.status !== "DONE" && id) {
      navigate(`/taskList/details/${id}`, { replace: true });
    }
  }, [state.task, id, navigate]);

  // 切换版本
  const onSwitchVersion = async (v: number) => {
    if (!id) return;
    try {
      const report = await api.getReport(id, v);
      setState((s) => ({ ...s, report, reportVersion: v }));
    } catch (e) {
      setState((s) => ({ ...s, error: msg(e) }));
    }
  };

  if (state.loading) {
    return (
      <div className="page">
        <div className="page-head">
          <h1>知识库</h1>
        </div>
        <Card title="加载报告" icon="⏳">
          <Spinner label="正在加载已落库报告…" />
        </Card>
      </div>
    );
  }

  if (state.error) {
    return (
      <div className="page">
        <div className="page-head">
          <h1>知识库</h1>
        </div>
        <ErrorState message={state.error} onRetry={() => window.location.reload()} />
      </div>
    );
  }

  const task = state.task;
  const report = state.report;
  // 覆盖度：优先用 report.coverage（带数字键归一化已在 store 层处理，这里也得归一）
  // 注意：KnowledgeDetailPage 没有走 taskStore.normalizeCoverageKeys，需要本地归一
  const coverage = normalizeCoverageKeys(report?.coverage ?? {});

  return (
    <div className="page">
      <div className="page-head">
        <div style={{display:'flex'}}>
                    <button
            className="btn btn-ghost btn-sm"
            onClick={() => navigate("/knowledge")}
          >
            ← 返回
          </button>
        <h1 style={{marginLeft:10}}>{task?.entity ?? task?.topic ?? "已落库报告"}</h1>
        </div>
      </div>

      <div className="detail-grid">
        <div className="full" style={{ display: "contents" }}>
          <ReportView
            report={report}
            reportVersion={state.reportVersion}
            versions={[]}
            coverage={coverage}
            onSwitchVersion={onSwitchVersion}
            showCoverage={false}
            showVersionBadge={false}
          />
        </div>
      </div>

    </div>
  );
}

/** 覆盖度键归一化已抽到 types.ts 共享（taskStore 也用同一份）。 */

function msg(e: unknown): string {
  if (e instanceof NetworkError) return e.message;
  if (e instanceof ApiError) return e.detail;
  if (e instanceof Error) return e.message;
  return "未知错误";
}
