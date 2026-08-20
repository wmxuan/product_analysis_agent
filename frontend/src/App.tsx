// 应用外壳：顶部导航 + 路由（/ 列表、/task/new 新建、/task/:id 详情、/knowledge 知识库）。

import { NavLink, Route, Routes } from "react-router-dom";
import { TaskListPage } from "./pages/TaskListPage";
import { TaskDetailPage } from "./pages/TaskDetailPage";
import { KnowledgeLibraryPage } from "./pages/KnowledgeLibraryPage";

export default function App() {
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
        </nav>
        <span className="ver">v0.5.0 · M5</span>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<TaskListPage />} />
          <Route path="/task/new" element={<TaskDetailPage />} />
          <Route path="/task/:id" element={<TaskDetailPage />} />
          <Route path="/knowledge" element={<KnowledgeLibraryPage />} />
        </Routes>
      </main>
    </>
  );
}
