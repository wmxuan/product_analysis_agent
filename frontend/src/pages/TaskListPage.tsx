// 任务工作台外壳（ChatGPT 式双栏布局）。
// 路由（嵌套）：
//   /taskList         → 本外壳；index 路由自动跳到最近一个任务（无任务则空态）
//   /taskList/:id     → 本外壳 + 右栏渲染 TaskDetailPage
//
// 布局：
//   ┌──────────┬──────────────────────────┐
//   │ Sidebar  │  Outlet (TaskDetailPage) │
//   │ 任务列表  │  当前任务详情            │
//   │ + 新建    │  （进度流/报告/确认…）   │
//   └──────────┴──────────────────────────┘
// 左栏常驻、独立滚动；右栏独立滚动。切换任务只重渲染右栏，左栏不动。

import { useEffect, useRef } from "react";
import { Outlet, useNavigate } from "react-router-dom";
import { api } from "../api/restClient";
import { TaskListSidebar } from "../components/TaskListSidebar";

export function TaskListPage() {
  const navigate = useNavigate();
  const jumpedRef = useRef(false); // 防止 StrictMode 双触发重复跳转

  // 本组件作为外壳始终挂载；仅在"未选中任务"（即访问 /taskList 无 id）时触发一次自动跳转。
  // 跳转目标改为 /taskList/:id 后，本组件仍挂载（外壳不变），Outlet 切换到 TaskDetailPage。
  useEffect(() => {
    if (jumpedRef.current) return;
    jumpedRef.current = true;
    (async () => {
      try {
        const { tasks } = await api.listTasks(true);
        if (tasks.length > 0) {
          // 后端 ORDER BY created_at DESC，首条即最近
          navigate(`/taskList/${tasks[0].id}`, { replace: true });
        }
      } catch {
        // 失败静默：右栏 index 路由会显示空态/重试
      }
    })();
  }, [navigate]);

  return (
    <div className="workspace">
      <TaskListSidebar />
      <main className="workspace-main">
        <Outlet />
      </main>
    </div>
  );
}

/** index 路由占位：访问 /taskList（无 id）时右栏渲染。
 *  TaskListPage 的 useEffect 会异步跳到最近任务；跳转前显示此空态。 */
export function TaskListEmptyRoute() {
  return (
    <div className="workspace-empty">
      <div className="ico">📋</div>
      <div className="msg">
        <strong>选择一个任务查看详情</strong>
        <div className="muted">
          左栏选择已有任务，或点击「+ 新建」开始新的研究
        </div>
      </div>
    </div>
  );
}
