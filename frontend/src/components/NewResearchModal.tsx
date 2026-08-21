// 新建研究弹窗：Modal 外壳 + ResearchForm 表单。
// 复用方：TaskListSidebar「+ 新建」。
// 提交成功 → navigate 到新任务详情页 /taskList/:id 并关闭弹窗。

import { useNavigate } from "react-router-dom";
import { Modal } from "./ui";
import { ResearchForm } from "./ResearchForm";

export function NewResearchModal({
  open,
  onClose,
  title = "新建研究",
  submitLabel,
}: {
  open: boolean;
  onClose: () => void;
  /** 弹窗标题（默认"新建研究"） */
  title?: string;
  /** 提交按钮文案，不传则沿用 ResearchForm 默认"开始研究 →" */
  submitLabel?: string;
}) {
  const navigate = useNavigate();

  return (
    <Modal open={open} title={title} onClose={onClose}>
      <ResearchForm
        onCreated={(taskId) => {
          onClose();
          navigate(`/taskList/${taskId}`);
        }}
        submitLabel={submitLabel}
      />
    </Modal>
  );
}
