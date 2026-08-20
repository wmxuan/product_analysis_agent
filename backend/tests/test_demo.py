"""CLI demo 冒烟测试。"""

from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.asyncio


async def test_demo_mock_runs(monkeypatch, tmp_path):
    """--mock 跑通完整流程，REVIEW + 6 节报告。"""
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(sys, "argv", ["demo", "--topic", "帮我研究 Coze", "--mock"])

    from app.agent.demo import main

    await main()  # 不抛错即通过


async def test_demo_auto_confirm(monkeypatch, tmp_path):
    """--auto-confirm 走完整生命周期（mock）。"""
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(sys, "argv", ["demo", "--topic", "Coze", "--mock", "--auto-confirm"])

    from app.agent.demo import main

    await main()


async def test_demo_depth_choice(monkeypatch, tmp_path):
    """--depth deep 被接受并跑通。"""
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(sys, "argv", ["demo", "--topic", "Coze", "--mock", "--depth", "deep"])

    from app.agent.demo import main

    await main()


async def test_demo_invalid_depth_rejected(monkeypatch, tmp_path):
    """非法 depth 由 argparse 拒绝（SystemExit）。"""
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(sys, "argv", ["demo", "--topic", "Coze", "--mock", "--depth", "bogus"])

    from app.agent.demo import main

    with pytest.raises(SystemExit):
        await main()


async def test_demo_budget_max_steps_params(monkeypatch, tmp_path):
    """--budget/--max-steps 可传入并生效（不抛错）。"""
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setattr(
        sys, "argv", ["demo", "--topic", "Coze", "--mock", "--budget", "1", "--max-steps", "2"]
    )

    from app.agent.demo import main

    await main()
