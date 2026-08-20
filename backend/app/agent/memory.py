"""工作记忆：研究过程中的笔记与去重（防重复搜索/抓取）。

笔记存 db.notes 表；已抓 URL 查 db.sources；已搜关键词以固定前缀记入 notes。
"""

from __future__ import annotations

from app.infra.db import Database

_NOTE_MAX = 500  # note 文本截断
_SUMMARY_LIMIT = 20  # get_summary 取最近 N 条
_SEARCHED_PREFIX = "已查关键词: "


class Memory:
    """单任务工作记忆。"""

    def __init__(self, task_id: str, db: Database) -> None:
        self.task_id = task_id
        self.db = db

    async def add_note(self, content: str) -> None:
        """记录中间结论/已查记录/已抓 URL（截断 500 字）。"""
        await self.db.insert_note(self.task_id, content[:_NOTE_MAX])

    async def already_fetched(self, url: str) -> bool:
        """该任务是否已抓取此 URL（查 db.sources，防重复抓）。"""
        return await self.db.has_url(self.task_id, url)

    async def already_searched(self, keyword: str) -> bool:
        """该任务是否已搜索此关键词（查 notes 中的「已查关键词」记录）。"""
        target = f"{_SEARCHED_PREFIX}{keyword}"
        notes = await self.db.get_notes(self.task_id)
        return any(n.content == target for n in notes)

    async def mark_searched(self, keyword: str) -> None:
        """标记关键词已搜索（防重复搜）。"""
        await self.add_note(f"{_SEARCHED_PREFIX}{keyword}")

    async def get_summary(self) -> str:
        """汇总最近 20 条工作记忆为文本（供 JUDGING 参考「已查过什么」）。"""
        notes = await self.db.get_notes(self.task_id)
        recent = notes[-_SUMMARY_LIMIT:]
        return "\n".join(n.content for n in recent)
