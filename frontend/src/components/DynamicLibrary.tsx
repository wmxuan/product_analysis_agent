// 动态素材卡片：从 GET /tasks/{id}/library 直接读 DB（刷新后也不空）。
//
// 设计：本组件是**纯内容**（不带 Card 外壳），由调用方包 <Card> 提供标题/边框。
//   旧版用了 Tailwind 类（rounded-xl border-slate-200 等），但项目无 Tailwind，
//   样式全失效（空态/布局/滚动都丢）。现改用项目 CSS 类（.dlib-* / .src-list 等）。
//
// 数据源：GET /tasks/{id}/library（核心，稳定不丢）；SSE index 事件做轻闪 + 立即刷新。

import { useEffect, useState } from "react";
import { api } from "../api/restClient";
import type { TaskLibrary, SSEEvent } from "../types";
import { useTaskStore } from "../store/taskStore";

interface Props {
  compact?: boolean;
  /** 兼容旧传参（实际内部从 store 订阅 events 做 SSE 装饰） */
  events?: SSEEvent[];
}

export function DynamicLibrary({ compact = false, events: _events }: Props) {
  const taskId = useTaskStore((s) => s.taskId);
  const events = useTaskStore((s) => s.events);
  const [data, setData] = useState<TaskLibrary | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [flash, setFlash] = useState<0 | 1 | 2>(0); // 1=入库闪绿, 2=抓取闪蓝

  // 404 降级：孤儿 task_id 不显示红色错误，等同于"暂无入库素材"空态
  const treatAsNotFound = (e: unknown): boolean => {
    if ((e as { status?: number })?.status === 404) return true;
    const msg = e instanceof Error ? e.message : String(e ?? "");
    return /\[404\]/.test(msg) || /not found/i.test(msg);
  };

  // (A) 任务变化 → 拉一次 /library
  useEffect(() => {
    let cancelled = false;
    if (!taskId) {
      setData(null);
      setErr(null);
      return;
    }
    setErr(null);
    api
      .getLibrary(taskId)
      .then((lib: TaskLibrary) => {
        if (!cancelled) {
          setData(lib);
          setErr(null);
        }
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        if (treatAsNotFound(e)) {
          setData(null);
          setErr(null);
        } else {
          setErr(e instanceof Error ? e.message : String(e));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [taskId]);

  // (B) SSE 增量装饰：index → 闪绿 + 立即刷新；fetch → 闪蓝
  useEffect(() => {
    if (!events.length) return;
    const last = events[events.length - 1];
    if (!last?.type) return;
    if (last.type === "index") {
      setFlash(1);
      window.setTimeout(() => setFlash(0), 320);
      if (taskId)
        void api
          .getLibrary(taskId)
          .then((lib: TaskLibrary) => {
            setData(lib);
            setErr(null);
          })
          .catch((e: unknown) => {
            if (treatAsNotFound(e)) {
              setData(null);
              setErr(null);
            } else {
              setErr(e instanceof Error ? e.message : String(e));
            }
          });
    } else if (last.type === "fetch") {
      setFlash(2);
      window.setTimeout(() => setFlash(0), 300);
    }
  }, [events, taskId]);

  if (!taskId) return null;

  if (err) {
    return (
      <div className="dlib-error">
        <span>动态素材加载失败</span>
        <div className="muted">{err}</div>
      </div>
    );
  }

  const summary = data?.summary ?? null;
  const sources = data?.sources ?? [];
  const notes = data?.notes ?? [];

  const totalSources = summary?.total_sources ?? 0;
  const totalChunks = summary?.total_chunks ?? 0;
  const confirmed = summary?.confirmed_chunks ?? 0;

  const empty = totalSources === 0 && totalChunks === 0 && notes.length === 0;

  return (
    <div className={`dlib ${flash === 1 ? "flash-in" : ""} ${flash === 2 ? "flash-fetch" : ""}`}>
      {/* 顶部统计条 */}
      <div className="dlib-stats">
        {summary ? (
          <>
            <span className="dlib-stat-item">
              来源 <strong>{totalSources}</strong>
            </span>
            <span className="dlib-stat-item">
              切块 <strong>{totalChunks}</strong>
            </span>
            <span className="dlib-stat-item ok">
              已入库 <strong>{confirmed}</strong>
            </span>
          </>
        ) : (
          <span className="muted dlib-loading">加载中…</span>
        )}
      </div>

      {empty ? (
        <div className="dlib-empty">
          <div className="ico">🗂️</div>
          <div className="msg">暂无入库素材</div>
          <div className="hint">
            研究开始后，命中的 URL、切块片段、调研笔记会显示在这里，刷新也不会清空。
          </div>
        </div>
      ) : (
        <div className="dlib-body">
          {/* 调研笔记 */}
          {notes.length > 0 ? (
            <section className="dlib-section">
              <div className="dlib-sec-title">调研笔记（{notes.length}）</div>
              <ul className="dlib-notes">
                {notes.slice(0, compact ? 3 : notes.length).map((n) => (
                  <li key={n.id} className="dlib-note">
                    <div className="content">{n.content}</div>
                    {n.created_at ? <div className="ts">{n.created_at}</div> : null}
                  </li>
                ))}
                {compact && notes.length > 3 ? (
                  <li className="muted more">（还有 {notes.length - 3} 条省略）</li>
                ) : null}
              </ul>
            </section>
          ) : null}

          {/* 抓取来源 */}
          {sources.length > 0 ? (
            <section className="dlib-section">
              <div className="dlib-sec-title">抓取来源（{sources.length}）</div>
              <ul className="dlib-sources">
                {(compact ? sources.slice(0, 5) : sources).map((s) => (
                  <li key={s.id ?? s.url} className="dlib-src">
                    <a
                      href={s.url}
                      target="_blank"
                      rel="noreferrer"
                      className="src-link"
                      title={s.title || s.url}
                    >
                      {s.title || s.url}
                    </a>
                    <div className="src-meta">
                      <span className="url">{s.url}</span>
                      <span className="chunks">切块 {s.chunk_count}</span>
                      {s.fetched_at ? <span className="ts">{s.fetched_at}</span> : null}
                      {s.status && s.status !== "fetched" ? (
                        <span className="badge-warn">{s.status}</span>
                      ) : null}
                    </div>
                  </li>
                ))}
                {compact && sources.length > 5 ? (
                  <li className="muted more">（还有 {sources.length - 5} 条省略）</li>
                ) : null}
              </ul>
            </section>
          ) : null}
        </div>
      )}
    </div>
  );
}
