// 覆盖度面板：6 步进度条（coverage 事件更新）。
// 覆盖 <70% 的节灰色标记（low class）。

import { COVERAGE_STEPS } from "../types";

const STEP_COLOR: Record<string, string> = {
  background: "var(--step-bg)",
  solution: "var(--step-solution)",
  technology: "var(--step-technology)",
  decision: "var(--step-decision)",
  business: "var(--step-business)",
  risk: "var(--step-risk)",
};

export function CoveragePanel({ coverage }: { coverage: Record<string, number> }) {
  return (
    <div className="cov-grid">
      {COVERAGE_STEPS.map((s) => {
        const v = coverage[s.key] ?? 0;
        const low = v < 70;
        return (
          <div key={s.key} className={`cov-item${low ? " low" : ""}`}>
            <div className="top">
              <span>{s.label}</span>
              <span className="pct">{v}%</span>
            </div>
            <div className="cov-bar">
              <div
                className="fill"
                style={{ width: `${Math.min(100, v)}%`, background: low ? undefined : STEP_COLOR[s.key] }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}
