"""ReAct 主循环（executor）测试。"""

from __future__ import annotations

import contextlib
import io

import pytest
from app.agent import executor, rag
from app.agent.executor import LogEventSink, PrintEventSink, _FeedbackPlan, apply_feedback, run_task
from app.agent.intent import Intent, IntentError
from app.agent.planner import Plan
from app.agent.task import TaskManager
from app.infra.llm import LLMError
from app.models import Report, now_iso

pytestmark = pytest.mark.asyncio


class _CapturingSink:
    """收集事件用于断言。"""

    def __init__(self) -> None:
        self.events: list[dict] = []

    async def emit(self, task_id: str, event: dict) -> None:
        self.events.append(event)


async def _make_task(tm: TaskManager, topic="帮我研究 Coze") -> str:
    s_budget, s_steps = 8, 10
    t = await tm.create(topic, None, None, "standard", budget=s_budget, max_steps=s_steps)
    return t.id


# ===== happy path（MockLLM 反射，全链跑通）=====
async def test_run_task_reaches_review_with_report(mock_settings, db, mock_emb, mock_search):
    tm = TaskManager(db)
    tid = await _make_task(tm)
    sink = _CapturingSink()
    await run_task(tid, sink, db=db, embedding=mock_emb, search=mock_search)

    final = await tm.get(tid)
    assert final.status == "REVIEW"

    report = await db.get_report(tid)
    assert report is not None
    assert len(report.sections) == 6

    states = [e["state"] for e in sink.events if e.get("type") == "status"]
    assert "INTENT" in states and "KNOWLEDGE" in states and "WRITING" in states
    assert any(e["type"] == "search_round" for e in sink.events)
    assert any(e["type"] == "judge" for e in sink.events)
    assert any(e["type"] == "report_ready" for e in sink.events)


async def test_react_loop_iterates_then_writes(mock_settings, db, mock_emb, mock_search):
    """mock 下至少一轮 SEARCHING→JUDGING，且 budget 内收敛（非满 budget）。

    SEARCH_MAX_FETCH=5 后首轮可能直接 sufficient（v1 正常行为），
    故断言 ≥1 轮而非 ≥2（收敛即可）。
    """
    tm = TaskManager(db)
    tid = await _make_task(tm)
    sink = _CapturingSink()
    await run_task(tid, sink, db=db, embedding=mock_emb, search=mock_search)
    judge_events = [e for e in sink.events if e.get("type") == "judge"]
    assert len(judge_events) >= 1  # 至少一轮
    assert judge_events[-1]["sufficient"] is True  # 末轮达标收敛


# ===== need_input 分支 =====
async def test_run_task_need_input_awaits(mock_settings, db, mock_emb, mock_search, fake_llm):
    tm = TaskManager(db)
    tid = await _make_task(tm, topic="随便说说")
    fake_llm.enqueue(Intent, Intent(entity="", category="", depth="standard"))
    sink = _CapturingSink()
    await run_task(tid, sink, db=db, llm=fake_llm, embedding=mock_emb, search=mock_search)

    final = await tm.get(tid)
    assert final.status == "AWAITING_INPUT"
    assert any(e["type"] == "need_input" for e in sink.events)


# ===== reuse 分支 =====
async def test_run_task_reuse_path(mock_settings, db, mock_emb, mock_search, fake_llm):
    """预置历史 confirmed 报告 → 新任务命中 → reuse 策略：
    - 不跳过搜索（必须经历 SEARCHING/JUDGING）
    - 策略=reuse，budget 减半
    - 最终到 REVIEW，报告由新证据写入（非直接拷贝旧 sections）
    """
    tm = TaskManager(db)
    other = await tm.create("旧 Coze", "Coze", "AI", "standard", budget=5, max_steps=5)
    rep = Report(
        task_id=other.id,
        sections=[
            {"title": "定位", "content": "Coze 是 AI 平台，旧结论", "citations": ["https://old.example"]}
        ],
        coverage={"1": 100},
        status="confirmed",
        researched_at=now_iso(),
        volatility="low",
    )
    await db.upsert_report(rep)
    await db.mark_confirmed(other.id)
    await rag.index_report(rep, mock_emb, db)

    tid = await _make_task(tm, topic="研究 Coze")
    fake_llm.enqueue(Intent, Intent(entity="Coze", category="AI 平台", depth="standard"))
    sink = _CapturingSink()
    await run_task(tid, sink, db=db, llm=fake_llm, embedding=mock_emb, search=mock_search)

    final = await tm.get(tid)
    assert final.status == "REVIEW"
    # ① freshness 决策为 reuse
    fr = [e for e in sink.events if e.get("type") == "freshness" and e.get("strategy") == "reuse"]
    assert fr, "应有 freshness reuse 事件"
    # ② 必须经历 SEARCHING（绝不跳过搜索）
    status_types = [e.get("type") for e in sink.events if e.get("type") in ("status", "judge")]
    searching_events = [e for e in sink.events if e.get("type") == "judge" or (e.get("type") == "status" and e.get("state") == "SEARCHING")]
    assert searching_events, "reuse 策略仍须走搜索，不得跳过"
    # ③ plan 事件带 strategy=reuse
    plan_ev = [e for e in sink.events if e.get("type") == "plan"]
    assert plan_ev and plan_ev[0].get("strategy") == "reuse"
    # ④ 报告非直接拷贝旧 sections（旧 sections 的 citations 是 https://old.example，新报告 writer 会生成新内容）
    report = await db.get_report(tid)
    assert report is not None
    old_cites = {"https://old.example"}
    new_cites = {
        c
        for sec in report.sections
        if isinstance(sec, dict)
        for c in (sec.get("citations") or [])
    }
    # 新报告的引用应该来自新搜索（不包含旧报告的 old.example）
    assert not (old_cites & new_cites), "reuse 产出应为新报告，不得直接拷贝旧报告 sections"
    # ⑤ 不再写 reuse_source note（旧语义已废）
    notes = await db.get_notes(tid)
    assert not any("reuse_source" in n.content for n in notes)


# ===== auto_confirm 全生命周期 =====
async def test_run_task_auto_confirm_to_done(mock_settings, db, mock_emb, mock_search):
    tm = TaskManager(db)
    tid = await _make_task(tm)
    sink = _CapturingSink()
    await run_task(tid, sink, db=db, embedding=mock_emb, search=mock_search, auto_confirm=True)
    final = await tm.get(tid)
    assert final.status == "DONE"
    report = await db.get_report(tid)
    assert report is not None
    assert report.status == "confirmed"
    # 报告切块入库 → 可被知识检索命中
    khits = await rag.search_knowledge("mock", 5, mock_emb, db, exclude_task="zzz")
    assert len(khits) > 0


# ===== 异常 → FAILED =====
async def test_run_task_failure_marks_failed(mock_settings, db, mock_emb, mock_search, fake_llm):
    tm = TaskManager(db)
    tid = await _make_task(tm, topic="研究 X")
    fake_llm.set_raise(LLMError("boom", "api"))
    sink = _CapturingSink()
    with pytest.raises(IntentError):
        await run_task(tid, sink, db=db, llm=fake_llm, embedding=mock_emb, search=mock_search)
    final = await tm.get(tid)
    assert final.status == "FAILED"
    notes = await db.get_notes(tid)
    assert any("EXECUTOR_ERROR" in n.content for n in notes)
    assert any(e["type"] == "error" for e in sink.events)


# ===== budget 护栏 =====
async def test_budget_guard_stops_loop(mock_settings, db, mock_emb, mock_search):
    """budget=1 → 至多 1 次搜索后收敛或止于 budget。"""
    tm = TaskManager(db)
    t = await tm.create("研究 Coze", None, None, "standard", budget=1, max_steps=10)
    sink = _CapturingSink()
    await run_task(t.id, sink, db=db, embedding=mock_emb, search=mock_search)
    judge_events = [e for e in sink.events if e.get("type") == "judge"]
    # budget=1：第一轮 searches_done=1 即达上限，循环终止
    assert judge_events[0]["searches"] == 1
    final = await tm.get(t.id)
    assert final.status == "REVIEW"


# ===== EventSink 实现 =====
async def test_event_sink_implementations_dont_crash():
    """LogEventSink / PrintEventSink emit 不抛错。"""
    sink = PrintEventSink()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        await sink.emit("task123", {"type": "status", "state": "INTENT"})
    assert "task123" in buf.getvalue()
    ls = LogEventSink()
    await ls.emit("task123", {"type": "status"})


# ===== ReAct gap→新关键词→再搜索（事件流可验证）=====
async def test_react_replan_on_insufficient(
    mock_settings, db, mock_emb, mock_search, fake_llm, monkeypatch
):
    """覆盖度未达标且关键词耗尽 → gap→新关键词→再搜索（事件流可验证）。"""
    tm = TaskManager(db)
    tid = await _make_task(tm)
    fake_llm.enqueue(Intent, Intent(entity="Coze", category="AI 平台", depth="standard"))
    initial = ["Coze 评测", "Coze 定价"]
    fake_llm.enqueue(Plan, Plan(keywords=initial))  # 初始仅 2 关键词

    # 控制 _judge：前 5 次不达标，第 6 次达标（强制耗尽队列→replan→搜新关键词）
    counter = {"n": 0}

    async def fake_judge(task_id, entity, embedding, db):
        counter["n"] += 1
        if counter["n"] < 6:
            return {"1": 0}, ["背景与问题"], False
        return {"1": 100}, [], True

    monkeypatch.setattr(executor, "_judge", fake_judge)

    sink = _CapturingSink()
    await run_task(tid, sink, db=db, llm=fake_llm, embedding=mock_emb, search=mock_search)

    replans = [e for e in sink.events if e.get("type") == "replan"]
    assert len(replans) >= 1
    assert any("背景与问题" in (e.get("gaps") or []) for e in replans)
    # replan 产出的新关键词被实际搜索（gap→新关键词→再搜索闭环）
    new_searches = [
        e
        for e in sink.events
        if e.get("type") == "search_round" and e.get("keyword") not in initial
    ]
    assert len(new_searches) >= 1
    assert len([e for e in sink.events if e.get("type") == "judge"]) >= 3


# ===== 反馈迭代 apply_feedback =====
async def _run_to_review(tm, tid, mock_emb, mock_search):
    """跑 run_task 到 REVIEW（MockLLM）。"""
    await run_task(tid, None, db=tm.db, embedding=mock_emb, search=mock_search)


async def test_apply_feedback_increments_version_and_round(
    mock_settings, db, mock_emb, mock_search, fake_llm
):
    tm = TaskManager(db)
    tid = await _make_task(tm)
    await _run_to_review(tm, tid, mock_emb, mock_search)
    v0 = (await db.get_report(tid)).version
    assert (await tm.get(tid)).current_round == 1

    fake_llm.enqueue(_FeedbackPlan, _FeedbackPlan(sections=[1], keywords=["Coze 定价"]))
    report = await apply_feedback(
        tid, "第1节背景需要更新", db=db, llm=fake_llm, embedding=mock_emb, search=mock_search
    )
    assert report.version == v0 + 1  # 增量重写 version+1
    assert (await tm.get(tid)).current_round == 2
    assert (await tm.get(tid)).status == "REVIEW"


async def test_apply_feedback_records_message(mock_settings, db, mock_emb, mock_search, fake_llm):
    tm = TaskManager(db)
    tid = await _make_task(tm)
    await _run_to_review(tm, tid, mock_emb, mock_search)
    fake_llm.enqueue(_FeedbackPlan, _FeedbackPlan(sections=[1], keywords=[]))
    await apply_feedback(tid, "定价信息过时", db=db, llm=fake_llm, embedding=mock_emb)
    fbs = await db.get_feedbacks(tid)
    assert len(fbs) == 1
    assert "定价信息过时" in fbs[0].message


async def test_apply_feedback_round_limit_blocks(
    mock_settings, db, mock_emb, mock_search, fake_llm
):
    """3 轮上限生效：第 3 次反馈被 block，不再迭代/记 feedback。"""
    tm = TaskManager(db)
    tid = await _make_task(tm)
    await _run_to_review(tm, tid, mock_emb, mock_search)  # round=1

    for msg in ("反馈1", "反馈2"):
        fake_llm.enqueue(_FeedbackPlan, _FeedbackPlan(sections=[1], keywords=[]))
        await apply_feedback(tid, msg, db=db, llm=fake_llm, embedding=mock_emb)
    assert (await tm.get(tid)).current_round == 3  # 1→2→3

    sink = _CapturingSink()
    fake_llm.enqueue(_FeedbackPlan, _FeedbackPlan(sections=[1], keywords=[]))
    blocked = await apply_feedback(tid, "反馈3", sink, db=db, llm=fake_llm, embedding=mock_emb)
    assert any(e.get("type") == "feedback_blocked" for e in sink.events)
    assert (await tm.get(tid)).current_round == 3  # 未超过上限
    # 第 3 次未记录 feedback、未再写报告
    assert len(await db.get_feedbacks(tid)) == 2
    assert blocked is not None and blocked.version == (await db.get_report(tid)).version
