// 应用外壳：顶部导航（含设置 + 模式徽标）+ 首跑提示条 + 路由。
//
// 路由（按"任务状态生命周期"分区，避免未定稿/已落库走错页）：
//   /taskList                 任务工作台外壳（左 sidebar + 右 Outlet）
//     index                   空态占位（外壳 useEffect 会跳到最近任务）
//     :id                     未定稿任务详情（SSE + 进度流 + 确认定稿按钮）
//   /knowledge                知识库（已确认定稿的 DONE 报告）
//   /knowledge/details/:id    已落库报告详情（只读，无 SSE）
//   /settings                 设置
//
// 「新建研究」入口在左栏 sidebar 顶部按钮（NewResearchModal）。
// 历史兼容：/taskList/details/:id 重定向到 /taskList/:id。

import { useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useParams } from "react-router-dom";
import { TaskListPage, TaskListEmptyRoute } from "./pages/TaskListPage";
import { TaskDetailPage } from "./pages/TaskDetailPage";
import { KnowledgeLibraryPage } from "./pages/KnowledgeLibraryPage";
import { KnowledgeDetailPage } from "./pages/KnowledgeDetailPage";
import { SettingsPanel } from "./components/SettingsPanel";
import { useSettingsStore } from "./store/settingsStore";

export default function App() {
  const { info, load } = useSettingsStore();
  const [bannerDismissed, setBannerDismissed] = useState(false);

  // 启动加载设置（驱动顶栏徽标 + 首跑提示）
  useEffect(() => {
    void load();
  }, [load]);

  // 首跑提示条：demo 模式且未配置 Key 时展示（设置页或已关闭则不展示）
  const showBanner =
    info && info.mode === "demo" && !info.llm_configured && !bannerDismissed;

  return (
    <div className="app-root">
      <header className="topbar">
        <div className="logo">
          <span className="dot">🔍</span>
          <span>竞品研究 Agent</span>
        </div>
        <nav>
          <NavLink to="/taskList">
            任务列表
          </NavLink>
          <NavLink to="/knowledge">知识库</NavLink>
          <NavLink to="/settings">设置</NavLink>
        </nav>
        <div className="topbar-right">
          {info ? (
            <span className={`mode-badge ${info.mode}`}>
              {info.mode === "agent" ? "Agent" : "Demo"}
            </span>
          ) : null}
          <span className="ver">v1.0.0</span>
        </div>
      </header>

      {showBanner ? (
        <div className="first-run-banner">
          <span>
            👋 当前为 demo 模式（零成本体验 UI）。如需真实研究能力，请到
            <NavLink to="/settings" className="banner-link">
              设置
            </NavLink>
            配置 DeepSeek Key 后切换 Agent 模式。
          </span>
          <button
            className="banner-close"
            onClick={() => setBannerDismissed(true)}
            aria-label="关闭提示"
          >
            ×
          </button>
        </div>
      ) : null}

      <main>
        <Routes>
          <Route path="/" element={<Navigate to="/taskList" replace />} />
          {/* 任务工作台：左 sidebar + 右 Outlet 嵌套 */}
          <Route path="/taskList" element={<TaskListPage />}>
            <Route index element={<TaskListEmptyRoute />} />
            <Route path=":id" element={<TaskDetailPage />} />
          </Route>
          {/* 历史兼容：旧 /taskList/details/:id → /taskList/:id */}
          <Route
            path="/taskList/details/:id"
            element={<RedirectToTaskList />}
          />
          {/* 旧 /task/:id 兼容（老链接）→ 跳未定稿详情 */}
          <Route path="/task/:id" element={<RedirectOldTaskRoute />} />
          <Route path="/knowledge" element={<KnowledgeLibraryPage />} />
          <Route path="/knowledge/details/:id" element={<KnowledgeDetailPage />} />
          <Route path="/settings" element={<SettingsPanel />} />
        </Routes>
      </main>
    </div>
  );
}

/** /taskList/details/:id → /taskList/:id 重定向。 */
function RedirectToTaskList() {
  const { id } = useParams<{ id: string }>();
  return <Navigate to={`/taskList/${id}`} replace />;
}

/** /task/:id（老链接）→ /taskList/:id 重定向。 */
function RedirectOldTaskRoute() {
  const { id } = useParams<{ id: string }>();
  return <Navigate to={`/taskList/${id}`} replace />;
}
