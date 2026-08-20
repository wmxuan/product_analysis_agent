// 动态库状态：已入库块数 + 已抓来源列表（可点击）。
// 数据源：index 事件 total_chunks + fetch 事件 url（从事件流聚合）。

import type { SSEEvent } from "../types";

export function DynamicLibrary({ events }: { events: SSEEvent[] }) {
  let totalChunks = 0;
  let totalSources = 0;
  const urls: string[] = [];

  for (const ev of events) {
    if (ev.type === "index") {
      totalChunks = ev.total_chunks ?? totalChunks;
      totalSources = ev.total_sources ?? totalSources;
    }
    if (ev.type === "fetch" && ev.url && !urls.includes(ev.url)) {
      urls.push(ev.url);
    }
  }

  if (totalChunks === 0 && urls.length === 0) {
    return (
      <div className="state">
        <div className="ico">🗂️</div>
        <div className="msg">暂无入库素材</div>
      </div>
    );
  }

  return (
    <div>
      <div className="dlib-stats">
        <div className="dlib-stat">
          <div className="num">{totalChunks}</div>
          <div className="lbl">已入库文本块</div>
        </div>
        <div className="dlib-stat">
          <div className="num">{totalSources || urls.length}</div>
          <div className="lbl">已抓来源</div>
        </div>
      </div>
      {urls.length > 0 ? (
        <>
          <div className="muted" style={{ fontSize: 12, marginBottom: 6 }}>
            来源列表（{urls.length}）
          </div>
          <div className="src-list">
            {urls.map((u, i) => (
              <a key={i} href={u} target="_blank" rel="noreferrer noopener">
                {u}
              </a>
            ))}
          </div>
        </>
      ) : null}
    </div>
  );
}
