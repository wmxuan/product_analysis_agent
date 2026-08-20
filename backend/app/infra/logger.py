"""结构化日志（loguru）。

- 控制台 + 文件双输出，均为 JSON 行（含 task_id 等上下文）。
- 文件按天滚动（00:00 切分），保留 14 天。
- bind_task() 返回绑定 task_id 的 logger；log_event() 写结构化事件日志。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from loguru import logger

_configured = False


def _json_sink(message) -> None:
    """控制台 JSON sink：从 record 提取字段输出 JSON 行到 stderr。"""
    rec = message.record
    extra = rec["extra"]
    payload = {
        "time": rec["time"].isoformat(),
        "level": rec["level"].name,
        "message": rec["message"],
        **extra,
    }
    print(json.dumps(payload, ensure_ascii=False, default=str), file=sys.stderr)


def setup_logger(level: str = "INFO", log_dir: str = "data/logs") -> None:
    """初始化日志：控制台 JSON + 文件 JSON（按天滚动）。"""
    global _configured
    logger.remove()  # 清除默认 handler
    logger.add(_json_sink, level=level, enqueue=False)

    Path(log_dir).mkdir(parents=True, exist_ok=True)
    logger.add(
        os.path.join(log_dir, "app_{time:YYYY-MM-DD}.log"),
        level=level,
        rotation="00:00",  # 按天滚动
        retention="14 days",
        encoding="utf-8",
        serialize=True,  # 文件写 JSON 行（含 extra）
    )
    _configured = True


def bind_task(task_id: str):
    """返回绑定 task_id 的 logger（按任务追踪）。"""
    return logger.bind(task_id=task_id)


def log_event(task_id: str, event: str, **fields) -> None:
    """结构化事件日志（SSE/评测/Agent 步骤均可复用）。

    会把 task_id、event 与任意键值字段一并写入 extra，供检索与回放。
    """
    extra = {"task_id": task_id, "event": event, **fields}
    logger.bind(**extra).info(event)
