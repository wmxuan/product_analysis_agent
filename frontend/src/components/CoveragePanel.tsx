// 覆盖度面板：6 步覆盖度。
// 两种模式：
//   - 默认（完整）：6 个进度条，每条带标签 + 百分比 + 长进度条。用于 KnowledgeDetailPage。
//   - compact：6 个小色块一行，每块显示维度首字 + 百分比，颜色填充表示完成度。
//     用于 TaskDetailPage 右栏进度流 card 顶部（节省空间，不单独占 card）。
//
// 覆盖度档位：0% / 40% / 80% / 100%；<40% 低、<80% 中、≥80% 高、≥100% 满。
// 空态：所有 coverage 为 0 时显示"研究进行中"说明（完整模式）；紧凑模式只显示灰块。

import { COVERAGE_STEPS } from "../types";

const STEP_COLOR: Record<string, string> = {
  background: "var(--step-bg)",
  solution: "var(--step-solution)",
  technology: "var(--step-technology)",
  decision: "var(--step-decision)",
  business: "var(--step-business)",
  risk: "var(--step-risk)",
};

export function CoveragePanel({
  coverage,
  compact = false,
}: {
  coverage: Record<string, number>;
  compact?: boolean;
}) {
  if (compact) {
    return (
      <div className="cov-compact">
        {COVERAGE_STEPS.map((s) => {
          const raw = Number(coverage[s.key] ?? 0);
          const v = Math.max(0, Math.min(100, raw));
          const low = v < 40;
          return (
            <div
              key={s.key}
              className={`cov-chip ${low ? "low" : ""}`}
              style={low ? undefined : { "--chip-color": STEP_COLOR[s.key] } as React.CSSProperties}
              title={`${s.label} ${v}%`}
            >
              <span className="lbl">{s.label}</span>
              <span className="num">{v}</span>
            </div>
          );
        })}
      </div>
    );
  }

  const anyPositive = COVERAGE_STEPS.some((s) => Number(coverage[s.key] ?? 0) > 0);

  return (
    <div className="cov-wrap">
      {!anyPositive ? (
        <div className="cov-hint">
          研究进行中：覆盖度会根据每节是否有引用、内容长度分档动态更新（
          <strong>0% → 40% → 80% → 100%</strong>）。当某节开始累积引用和内容，这里就会亮起。
        </div>
      ) : null}

      <div className="cov-grid">
        {COVERAGE_STEPS.map((s) => {
          const raw = Number(coverage[s.key] ?? 0);
          const v = Math.max(0, Math.min(100, raw));
          const low = v < 40;
          return (
            <div key={s.key} className={`cov-item ${low ? "low" : ""}`}>
              <div className="top">
                <span>{s.label}</span>
                <span className="pct">{v}%</span>
              </div>
              <div className="cov-bar">
                <div
                  className="fill"
                  style={{
                    width: `${v}%`,
                    background: low ? undefined : STEP_COLOR[s.key],
                  }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
