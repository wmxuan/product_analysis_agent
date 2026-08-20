"""设置 API 测试（M6 新增：模式切换 + Key 持久化 + 热更新 + verify）。

覆盖：
- GET /settings 默认（demo 模式、无 Key）
- POST 空体 → 400；agent 无 Key → 400
- POST 保存 Key + 切 agent → 200，llm_configured=true
- POST 切回 demo → mode=demo
- GET 不返回 Key（仅布尔）
- /verify 无 Key → 400；demo+Key（mock LLM）→ valid=true
- db.get_setting/upsert_setting 持久化
- patch_settings 热更新单例
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio


# ===== GET /settings =====
async def test_get_settings_default(client):
    """mock 模式默认：mode=demo，无 Key。"""
    r = await client.get("/api/v1/settings")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "demo"
    assert body["llm_configured"] is False
    assert body["embedding_configured"] is False
    # 不含 Key 字段
    assert "deepseek_api_key" not in body
    assert "DEEPSEEK_API_KEY" not in body


# ===== POST /settings =====
async def test_post_empty_body_400(client):
    """请求体全空 → 400。"""
    r = await client.post("/api/v1/settings", json={})
    assert r.status_code == 400


async def test_post_agent_without_key_400(client):
    """切 agent 但无 Key → 400。"""
    r = await client.post("/api/v1/settings", json={"mode": "agent"})
    assert r.status_code == 400
    assert "Key" in r.json()["detail"]


async def test_post_invalid_mode_400(client):
    """非法 mode → 400。"""
    r = await client.post("/api/v1/settings", json={"mode": "super"})
    assert r.status_code == 400


async def test_post_save_key_and_agent(client):
    """保存 Key + 切 agent → 200，llm_configured=true，mode=agent。"""
    r = await client.post(
        "/api/v1/settings",
        json={"mode": "agent", "deepseek_key": "sk-test-123"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "agent"
    assert body["llm_configured"] is True

    # GET 确认（不返回 Key 本身）
    g = await client.get("/api/v1/settings")
    assert g.json()["mode"] == "agent"
    assert g.json()["llm_configured"] is True
    assert "sk-test" not in g.text  # Key 不出现在响应


async def test_post_switch_to_demo(client):
    """切回 demo → mode=demo。"""
    await client.post(
        "/api/v1/settings", json={"mode": "agent", "deepseek_key": "sk-x"}
    )
    r = await client.post("/api/v1/settings", json={"mode": "demo"})
    assert r.status_code == 200
    assert r.json()["mode"] == "demo"


# ===== POST /settings/verify =====
async def test_verify_no_key_400(client):
    """无 Key → 400。"""
    r = await client.post("/api/v1/settings/verify")
    assert r.status_code == 400


async def test_verify_mock_llm_valid(client):
    """demo 模式 + Key（mock LLM 连通）→ valid=true。"""
    await client.post(
        "/api/v1/settings", json={"mode": "demo", "deepseek_key": "sk-test"}
    )
    r = await client.post("/api/v1/settings/verify")
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True


# ===== 持久化层 =====
async def test_db_settings_crud(db):
    """db.get_setting/upsert_setting 基本 CRUD + 幂等。"""
    assert await db.get_setting("mode") is None
    await db.upsert_setting("mode", "agent")
    assert await db.get_setting("mode") == "agent"
    # 幂等更新
    await db.upsert_setting("mode", "demo")
    assert await db.get_setting("mode") == "demo"
    all_s = await db.get_all_settings()
    assert all_s["mode"] == "demo"


async def test_patch_settings_hot_reload(mock_settings):
    """patch_settings 直接改内存单例 + reset_dependencies 后新配置生效。"""
    from app.agent.tools import reset_dependencies
    from app.infra.config import get_settings, patch_settings

    s = get_settings()
    assert s.is_mock() is True  # mock_settings 默认 demo
    s2 = patch_settings(mode="agent", deepseek_key="sk-hot")
    assert s2.DEEPSEEK_API_KEY == "sk-hot"
    assert s2.is_mock() is False
    reset_dependencies()
    # 新任务取配置时走新值
    assert get_settings().DEEPSEEK_API_KEY == "sk-hot"
