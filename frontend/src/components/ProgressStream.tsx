// 实时进度流（核心可视化）。
// 按 type 渲染 emoji + 文案；自动滚到底部；事件上限 500（store 已裁剪）；错误高亮。

import { useEffect, useRef } from "react";
import type { SSEEvent } from "../types";

const TYPE_META: Record<string, { icon: string; label: string }> = {
  status: { icon: "🟢", label: "状态" },
  plan: { icon: "📋", label: "规划" },
  replan: { icon: "🔁", label: "重规划" },
  search: { icon: "🔄", label: "搜索" },
  fetch: { icon: "📥", label: "抓取" },
  index: { icon: "📚", label: "入库" },
  note: { icon: "📝", label: "笔记" },
  coverage: { icon: "🧠", label: "覆盖" },
  section: { icon: "✍️", label: "写作" },
  freshness: { icon: " freshness", label: "新鲜度" },
  report_ready: { icon: "✅", label: "报告就绪" },
  done: { icon: "🎉", label: "完成" },
  error: { icon: "❌", label: "错误" },
};

function describe(ev: SSEEvent): string {
  switch (ev.type) {
    case "status":
      return `进入 ${ev.state ?? ""}`;
    case "plan":
      return `关键词：${(ev.keywords ?? []).join("、") || "—"}`;
    case "replan":
      return `补充：${(ev.keywords_added ?? []).join("、") || ""}${
        ev.gaps?.length ? `（缺口：${ev.gaps.join("、")}）` : ""
      }`;
    case "search":
      return ev.url ? `搜索 ${ev.url}` : "搜索一轮";
    case "fetch":
      return ev.url ? `抓取 ${ev.url}` : "抓取来源";
    case "index":
      return `入库 ${ev.total_chunks ?? 0} 块，来源 ${ev.total_sources ?? 0} 个`;
    case "note":
      return ev.message ?? "";
    case "coverage":
      return `覆盖度更新`;
    case "section":
      return `生成节：${ev.section?.title ?? ev.step ?? ""}`;
    case "freshness":
      return `策略 ${ev.strategy ?? ""}${ev.reason ? " — " + ev.reason : ""}`;
    case "report_ready":
      return `报告 v${ev.version ?? ""} 就绪，等待确认`;
    case "done":
      return "任务完成";
    case "error":
      return ev.message ?? "执行错误";
    default:
      return JSON.stringify(ev);
  }
}

function relTime(ts?: string): string {
  if (!ts) return "";
  try {
    const d = new Date(ts);
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  } catch {
    return "";
  }
}

function pad(n: number): string {
  return String(n).padStart(2, "0");
}

export function ProgressStream({ events }: { events: SSEEvent[] }) {
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [events.length]);

  if (events.length === 0) {
    return (
      <div className="state">
        <div className="ico">⏳</div>
        <div className="msg">等待事件流…提交后实时显示研究进度</div>
      </div>
    );
  }

  return (
    <div className="stream">
      {events.map((ev, i) => {
        const meta = TYPE_META[ev.type] ?? { icon: "•", label: ev.type };
        const isError = ev.type === "error";
        return (
          <div key={i} className={`stream-row${isError ? " err" : ""}`}>
            <span className="t">{relTime(ev.ts)}</span>
            <span className="ico">{meta.icon}</span>
            <span className="txt">
              <strong>{meta.label}</strong> {describe(ev)}
            </span>
          </div>
        );
      })}
      <div ref={endRef} />
    </div>
  );
}
