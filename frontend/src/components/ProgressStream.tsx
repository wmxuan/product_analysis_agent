// 实时进度流（核心可视化）。
// 按 type 渲染 emoji + 文案；自动滚到底部；事件上限 500（store 已裁剪）；错误高亮。
// 支持 search_hit / fetch / index 等细粒度事件点击展开详情。
//
// 滚动模型（关键，杜绝双滚动条）：
//   组件自带 .stream-scroll 滚动容器，用 scrollTop=scrollHeight 自动 tail 到最新，
//   不使用 scrollIntoView（会冒泡到祖先，导致报告区跟着跳）。
//   - collapsed（默认 3 行）：.stream-scroll overflow:hidden，无滚动条，持续动态滚动显示最新 3 行。
//   - expanded（完全打开）：.stream-scroll overflow-y:auto，单一滚动条翻历史。

import { useEffect, useRef, useState, useMemo } from "react";
import type { SSEEvent, SearchHitItem, KnowledgeHit } from "../types";
import { freshnessBadge } from "./ui";

const TYPE_META: Record<string, { icon: string; label: string; expandable?: boolean }> = {
  status: { icon: "🟢", label: "状态" },
  plan: { icon: "📋", label: "规划" },
  replan: { icon: "🔁", label: "重规划" },
  search: { icon: "🔄", label: "搜索" },
  search_round: { icon: "🔍", label: "搜索轮" },
  search_hit: { icon: "🎯", label: "搜索命中", expandable: true },
  search_fail: { icon: "⚠️", label: "搜索失败" },
  fetch_fail: { icon: "⚠️", label: "抓取失败" },
  fetch: { icon: "📥", label: "抓取成功", expandable: true },
  index: { icon: "📚", label: "入库", expandable: true },
  note: { icon: "📝", label: "笔记" },
  coverage: { icon: "🧠", label: "覆盖" },
  section: { icon: "✍️", label: "写作" },
  judge: { icon: "🧠", label: "覆盖度" },
  knowledge_hits: { icon: "🧭", label: "知识命中", expandable: true },
  freshness: { icon: "🆕", label: "新鲜度" },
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
    case "search_hit":
      return `"${ev.keyword ?? ""}" → 命中 ${ev.total ?? 0} 条`;
    case "search_round":
      return `"${ev.keyword ?? ""}" → 抓取 ${ev.fetched ?? 0} 条${
        ev.new_urls != null ? `（新 URL ${ev.new_urls}）` : ""
      }${ev.hits_count ? ` 命中${ev.hits_count}条` : ""}`;
    case "search_fail":
      return `"${ev.keyword ?? ""}" 失败：${ev.error ?? ""}`;
    case "fetch_fail":
      return `${ev.url ?? ""} — ${ev.error ?? ""}`;
    case "judge": {
      const cov = ev.coverage ?? {};
      const parts = Object.entries(cov)
        .map(([k, v]) => `${k}:${v}`)
        .join(" ");
      return `${parts} | 充分=${ev.sufficient ? "是" : "否"} | 步${ev.steps ?? ""} | 搜${ev.searches ?? ""}`;
    }
    case "fetch":
      return `${ev.title ? (ev.title.length > 50 ? ev.title.slice(0, 50) + "…" : ev.title) : ev.url ?? "抓取来源"}`;
    case "index":
      return `切块 ${ev.chunks ?? 0} 个，累计块 ${ev.total_chunks ?? 0}`;
    case "note":
      return ev.message ?? "";
    case "coverage":
      return `覆盖度更新`;
    case "section":
      return `生成节：${ev.section?.title ?? ev.step ?? ""}`;
    case "freshness":
      return `策略 ${ev.strategy ?? ""}${ev.reason ? " — " + ev.reason : ""}`;
    case "knowledge_hits": {
      const total = ev.total ?? (Array.isArray(ev.hits) ? ev.hits.length : 0);
      if (total === 0) return "无历史知识命中，首次研究采用 refresh 策略";
      return `命中 ${total} 条历史研究，点击展开查看具体条目`;
    }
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

/** 把 bytes 数格式化为 KB 字符串。 */
function fmtKB(n?: number): string {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  return `${(n / 1024).toFixed(1)} KB`;
}

/** 渲染 search_hit 事件的展开详情：命中列表（title/url/snippet） */
function SearchHitDetail({ ev }: { ev: SSEEvent }) {
  const items = (ev.hits ?? []) as SearchHitItem[];
  if (items.length === 0) return <div className="detail-empty">无命中结果</div>;
  return (
    <ol className="detail-list">
      {items.map((h, i) => (
        <li key={i} className="detail-item">
          <div className="detail-title">
            <a href={h.url} target="_blank" rel="noopener noreferrer">
              {h.title || "(无标题)"}
            </a>
          </div>
          <div className="detail-url">{h.url}</div>
          {h.snippet ? <div className="detail-snippet">{h.snippet}</div> : null}
        </li>
      ))}
    </ol>
  );
}

/** 渲染 fetch 事件的展开详情：标题 / URL / 文本长度 / 切块数 */
function FetchDetail({ ev }: { ev: SSEEvent }) {
  const rows: { k: string; v: React.ReactNode }[] = [];
  if (ev.title) rows.push({ k: "标题", v: ev.title });
  if (ev.url)
    rows.push({
      k: "URL",
      v: (
        <a href={ev.url} target="_blank" rel="noopener noreferrer">
          {ev.url}
        </a>
      ),
    });
  if (ev.keyword) rows.push({ k: "来源关键词", v: ev.keyword });
  if (ev.text_len != null) rows.push({ k: "文本长度", v: fmtKB(ev.text_len) });
  if (ev.chunks != null) rows.push({ k: "切块数", v: `${ev.chunks} 块` });
  if (ev.total_chunks != null) rows.push({ k: "累计切块", v: `${ev.total_chunks} 块` });
  return (
    <table className="detail-table">
      <tbody>
        {rows.map((r) => (
          <tr key={r.k}>
            <td className="detail-k">{r.k}</td>
            <td className="detail-v">{r.v}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** 渲染 index 事件的展开详情 */
function IndexDetail({ ev }: { ev: SSEEvent }) {
  const rows: { k: string; v: React.ReactNode }[] = [];
  if (ev.url)
    rows.push({
      k: "来源URL",
      v: (
        <a href={ev.url} target="_blank" rel="noopener noreferrer">
          {ev.url}
        </a>
      ),
    });
  if (ev.chunks != null) rows.push({ k: "本次切块", v: `${ev.chunks} 块` });
  if (ev.total_chunks != null) rows.push({ k: "切块总数", v: `${ev.total_chunks} 块` });
  if (ev.total_sources != null) rows.push({ k: "来源总数", v: `${ev.total_sources} 个` });
  return (
    <table className="detail-table">
      <tbody>
        {rows.map((r) => (
          <tr key={r.k}>
            <td className="detail-k">{r.k}</td>
            <td className="detail-v">{r.v}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** 复用策略徽标文案。 */
function strategyLabel(s: string): string {
  if (s === "reuse") return "复用";
  if (s === "verify") return "核查";
  return "刷新";
}

/** 渲染 knowledge_hits 事件的展开详情：结构与 KnowledgePanel 完全一致 */
function KnowledgeHitsDetail({ ev }: { ev: SSEEvent }) {
  const items = (ev.hits ?? []) as KnowledgeHit[];
  if (items.length === 0) {
    return (
      <div className="detail-empty">
        🗃️ 无历史知识命中，首次研究此对象，采用 refresh 策略全面刷新
      </div>
    );
  }
  return (
    <ol className="detail-list">
      {items.map((h, i) => {
        const fb = freshnessBadge(h.freshness_status);
        return (
          <li key={i} className="detail-item">
            <div className="detail-title">
              {h.title ?? h.task_id.slice(0, 8)}
              <span className="detail-sub">v{h.version ?? "—"}</span>
            </div>
            <div className="detail-url">任务 ID：{h.task_id}</div>
            <div className="detail-snippet">
              <span className={fb.cls}>
                {fb.icon} {fb.label}
              </span>
              <span
                className={`kh-strategy ${h.strategy}`}
                style={{ marginLeft: 8, fontWeight: 600 }}
              >
                {strategyLabel(h.strategy)}
              </span>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function renderDetail(ev: SSEEvent): React.ReactNode {
  switch (ev.type) {
    case "search_hit":
      return <SearchHitDetail ev={ev} />;
    case "fetch":
      return <FetchDetail ev={ev} />;
    case "index":
      return <IndexDetail ev={ev} />;
    case "knowledge_hits":
      return <KnowledgeHitsDetail ev={ev} />;
    default:
      return null;
  }
}

export function ProgressStream({
  events,
  compact = false,
  expanded = false,
}: {
  events: SSEEvent[];
  /** 紧凑模式（ChatGPT 式时间线）：去掉顶部 chip 统计，行高更小，更聚焦事件本身。
   *  用于 TaskDetailPage 顶部进度流。默认 false（详细模式，独立 Card 用）。 */
  compact?: boolean;
  /** 展开状态：true=完全展开（可滚动历史，单一滚动条）；
   *  false=收缩为 ~3 行实时尾部（overflow hidden，无滚动条，持续动态滚动到最新）。
   *  默认 false。 */
  expanded?: boolean;
}) {
  // 滚动容器 ref：自动 tail 时只滚本容器（scrollTop=scrollHeight），
  // 不用 scrollIntoView（会冒泡到祖先滚动容器，导致报告区跟着跳）。
  const scrollRef = useRef<HTMLDivElement>(null);
  // key: event index, value: 该行是否展开详情
  const [expandedRows, setExpandedRows] = useState<Record<number, boolean>>({});

  // 可折叠事件：search_hit / fetch / index / knowledge_hits 四类
  const isExpandable = (ev: SSEEvent) =>
    ev.type === "search_hit" ||
    ev.type === "fetch" ||
    ev.type === "index" ||
    ev.type === "knowledge_hits";

  const toggle = (i: number) =>
    setExpandedRows((prev) => ({ ...prev, [i]: !prev[i] }));

  // 自动滚到最新（持续动态滚动）：
  // - collapsed（3 行尾部）：始终 tail 到底（overflow hidden，无滚动条，窗口恒显最新 3 行）
  // - expanded：仅当用户已停在底部附近时才 tail，避免打断用户向上翻历史
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const nearBottom = expanded
      ? el.scrollTop + el.clientHeight >= el.scrollHeight - 48
      : true;
    if (nearBottom) {
      el.scrollTop = el.scrollHeight;
    }
  }, [events.length, expanded]);

  const summary = useMemo(() => {
    const by: Record<string, number> = {};
    events.forEach((e) => {
      by[e.type] = (by[e.type] ?? 0) + 1;
    });
    return by;
  }, [events]);

  if (events.length === 0) {
    return (
      <div className={`state${compact ? " state-sm" : ""}`}>
        <div className="ico">⏳</div>
        <div className="msg">等待事件流…提交后实时显示研究进度</div>
      </div>
    );
  }

  return (
    <div className={`stream-wrap${compact ? " compact" : ""}`}>
      {/* 紧凑模式不显示 chip 统计（节省空间，让事件本身占满） */}
      {!compact ? (
        <div className="stream-summary" title="事件按类型计数">
          {Object.entries(summary)
            .sort((a, b) => b[1] - a[1])
            .slice(0, 8)
            .map(([t, n]) => (
              <span key={t} className="chip">
                {(TYPE_META[t]?.icon ?? "•")} {TYPE_META[t]?.label ?? t} {n}
              </span>
            ))}
        </div>
      ) : null}

      {/* 滚动容器：collapsed=overflow hidden(3 行实时尾部，无滚动条)；
          expanded=overflow auto(完全打开，可滚历史，单一滚动条) */}
      <div className="stream-scroll" ref={scrollRef}>
        <div className="stream">
          {events.map((ev, i) => {
            const meta = TYPE_META[ev.type] ?? { icon: "•", label: ev.type };
            const expandable = isExpandable(ev);
            const open = expandedRows[i];
            const isError =
              ev.type === "error" ||
              ev.type === "search_fail" ||
              ev.type === "fetch_fail";
            return (
              <div
                key={i}
                className={`stream-row${isError ? " err" : ""}${open ? " open" : ""}${
                  expandable ? " expandable" : ""
                }${compact ? " compact" : ""}`}
                onClick={() => expandable && toggle(i)}
              >
                {compact ? (
                  // 紧凑模式：圆点 + 时间 + icon + 摘要（一行，不显示 label 前缀）
                  <>
                    <span className="dot" />
                    <span className="t">{relTime(ev.ts)}</span>
                    <span className="ico">{meta.icon}</span>
                    <span className="txt">{describe(ev)}</span>
                  </>
                ) : (
                  // 详细模式：时间 + icon + label + 摘要
                  <>
                    <span className="t">{relTime(ev.ts)}</span>
                    <span className="ico">{meta.icon}</span>
                    <span className="txt">
                      <strong>{meta.label}</strong> {describe(ev)}
                    </span>
                  </>
                )}
                {expandable ? (
                  <span className={`caret ${open ? "up" : "down"}`}>
                    {open ? "▾" : "▸"}
                  </span>
                ) : null}
                {expandable && open ? (
                  <div className="detail-wrap">{renderDetail(ev)}</div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
