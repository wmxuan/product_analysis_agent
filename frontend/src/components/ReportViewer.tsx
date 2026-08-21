// 报告查看器 + 版本切换器。
// section 事件逐节拼装（store 维护 draft 报告），report_ready 后 refreshReport 拿全量。
// 引用 URL 渲染为链接（target=_blank）；数据不足节标记；最新节高亮。

import { useEffect, useRef } from "react";
import type { Report, ReportSection } from "../types";

interface Props {
  report: Report | null;
  reportVersion: number;
  versions: number[];
  onSwitchVersion: (v: number) => void;
  latestSectionStep?: string;
}

function VersionSwitcher({
  version,
  versions,
  onSwitch,
}: {
  version: number;
  versions: number[];
  onSwitch: (v: number) => void;
}) {
  if (versions.length <= 1) return null;
  return (
    <div className="ver-switch">
      <span className="muted">版本</span>
      <select value={version} onChange={(e) => onSwitch(Number(e.target.value))}>
        {versions.map((v) => (
          <option key={v} value={v}>
            v{v}
          </option>
        ))}
      </select>
    </div>
  );
}

export function ReportViewer({
  report,
  reportVersion,
  versions,
  onSwitchVersion,
  latestSectionStep,
}: Props) {
  const topRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // 新版本切换时滚到顶
    topRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [reportVersion]);

  if (!report || report.sections.length === 0) {
    return (
      <div className="report-empty">
        <div>📝 报告将在研究完成后逐节生成</div>
        <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
          写作阶段每生成一节即在此展示
        </div>
      </div>
    );
  }

  return (
    <div>
      <div ref={topRef} />
      {report.sections.map((sec, i) => (
        <SectionBlock key={(sec.step ?? sec.title) + i} section={sec} isNew={sec.step === latestSectionStep} />
      ))}
      <VersionSwitcher version={reportVersion} versions={versions} onSwitch={onSwitchVersion} />
    </div>
  );
}

function SectionBlock({ section, isNew }: { section: ReportSection; isNew?: boolean }) {
  const cites = section.citations ?? [];
  return (
    <div className={`sec${isNew ? " new" : ""}`}>
      <div className="sec-title">
        {section.step ? <span className="sec-step">{section.step}</span> : null}
        <span>{section.title}</span>
        {section.insufficient ? <span className="sec-insufficient">数据不足</span> : null}
      </div>
      <div className="sec-body">{section.content || "（暂无正文）"}</div>
      {cites.length > 0 ? (
        // Perplexity 式引用气泡：[1] [2] [3]，hover 显示 host，点击跳转
        <div className="cites cites-bubbles">
          {cites.map((c, i) => (
            <a
              key={i}
              className="cite-bubble"
              href={c}
              target="_blank"
              rel="noreferrer noopener"
              title={c}
            >
              {i + 1}
              <span className="cite-host">{hostOf(c)}</span>
            </a>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url.length > 30 ? url.slice(0, 30) + "…" : url;
  }
}
