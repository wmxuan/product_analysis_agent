// 报告视图（共享组件）—— 被 TaskDetailPage 和 KnowledgeDetailPage 复用。
// 组合：[可选 覆盖度卡片] + 报告卡片（含 ReportViewer + 版本切换器）。
// 设计原则：本组件是**只读展示**，不含操作按钮（确认/反馈）——
//   操作按钮由调用方在 ReportView 外部追加，避免本组件与具体业务耦合。
//
// showCoverage：
//   - true（默认，KnowledgeDetailPage 用）：覆盖度+报告 一起渲染
//   - false（TaskDetailPage 用）：只渲染报告，覆盖度由调用方自行放置
//     （TaskDetailPage 把覆盖度放到右侧栏，与本组件布局解耦）

import type { Report } from "../types";
import { Card } from "./ui";
import { CoveragePanel } from "./CoveragePanel";
import { ReportViewer } from "./ReportViewer";

export function ReportView({
  report,
  reportVersion,
  versions,
  coverage,
  onSwitchVersion,
  latestSectionStep,
  showVersionBadge = true,
  showCoverage = true,
  className,
}: {
  report: Report | null;
  reportVersion: number;
  versions: number[];
  coverage: Record<string, number>;
  onSwitchVersion: (v: number) => void;
  latestSectionStep?: string;
  showVersionBadge?: boolean;
  showCoverage?: boolean;
  /** 附加到报告卡片的 className（用于布局控制，如 flex 撑满） */
  className?: string;
}) {
  return (
    <>
      {/* 覆盖度卡片（可选，调用方决定是否在此渲染） */}
      {showCoverage ? (
        <Card title="覆盖度" icon="🧠" className="full">
          <CoveragePanel coverage={{ ...coverage, ...(report?.coverage ?? {}) }} />
        </Card>
      ) : null}

      {/* 报告卡片 */}
      <Card
        title="研究报告"
        icon="📝"
        className={`full ${className ?? ""}`}
        right={
          showVersionBadge && reportVersion > 1 ? (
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
          onSwitchVersion={onSwitchVersion}
          latestSectionStep={latestSectionStep}
        />
      </Card>
    </>
  );
}
