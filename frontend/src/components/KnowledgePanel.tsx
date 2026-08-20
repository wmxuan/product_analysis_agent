// 知识库面板（KNOWLEDGE 阶段）。
// 数据来源（定死）：GET /tasks/{id}.knowledge_hits —— 历史知识命中列表。
// 每条含 报告标题/版本/新鲜度徽标（🟢🟡🔴）/复用策略 reuse|verify|refresh。

import type { KnowledgeHit } from "../types";
import { EmptyState, freshnessBadge } from "./ui";

export function KnowledgePanel({ hits }: { hits: KnowledgeHit[] }) {
  if (hits.length === 0) {
    return (
      <EmptyState
        icon="🗃️"
        title="无历史知识命中"
        hint="首次研究此对象，采用 refresh 策略全面刷新"
      />
    );
  }

  return (
    <div className="kh-list">
      {hits.map((h, i) => {
        const fb = freshnessBadge(h.freshness_status);
        return (
          <div key={h.task_id + i} className="kh-item">
            <span className="title">{h.title ?? h.task_id.slice(0, 8)}</span>
            <span className="v">v{h.version ?? "—"}</span>
            <span className={fb.cls}>{fb.icon} {fb.label}</span>
            <span className={`kh-strategy ${h.strategy}`}>{labelOf(h.strategy)}</span>
          </div>
        );
      })}
    </div>
  );
}

function labelOf(s: string): string {
  if (s === "reuse") return "复用";
  if (s === "verify") return "核查";
  return "刷新";
}
