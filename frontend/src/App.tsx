// 应用外壳：顶部导航（含设置 + 模式徽标）+ 首跑提示条 + 路由。
// 路由：/ 列表、/task/new 新建、/task/:id 详情、/knowledge 知识库、/settings 设置。

import { useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { TaskListPage } from "./pages/TaskListPage";
import { TaskDetailPage } from "./pages/TaskDetailPage";
import { KnowledgeLibraryPage } from "./pages/KnowledgeLibraryPage";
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
    <>
      <header className="topbar">
        <div className="logo">
          <span className="dot">🔍</span>
          <span>竞品研究 Agent</span>
        </div>
        <nav>
          <NavLink to="/" end>
            任务历史
          </NavLink>
          <NavLink to="/task/new">新建研究</NavLink>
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
          <Route path="/" element={<TaskListPage />} />
          <Route path="/task/new" element={<TaskDetailPage />} />
          <Route path="/task/:id" element={<TaskDetailPage />} />
          <Route path="/knowledge" element={<KnowledgeLibraryPage />} />
          <Route path="/settings" element={<SettingsPanel />} />
        </Routes>
      </main>
    </>
  );
}
