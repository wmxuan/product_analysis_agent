"""设置 API（PRD §3.2 设置 + M6 产品化）。

- GET /settings：当前模式 + Key 配置状态（绝不返回 Key 本身）
- POST /settings：模式切换 + Key 设置（写入 settings 表 + 热更新）
- POST /settings/verify：用当前 Key 调一次最小 LLM 请求验证有效性

设置持久化在 settings 表（data 卷，容器重建不丢）；优先级 settings 表 > .env > 默认。
热更新：upsert_setting → reload_settings()（重读 .env+表）→ tools.reset_dependencies()
（清惰性单例，新任务用新配置；运行中任务不受影响——已持有旧 client）。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.agent.tools import reset_dependencies
from app.infra.config import get_settings, patch_settings
from app.infra.db import Database
from app.infra.llm import LLMError, get_llm

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])

_SETTING_MODE = "mode"
_SETTING_DEEPSEEK_KEY = "deepseek_api_key"
_SETTING_EMBEDDING_KEY = "embedding_api_key"


def _get_db(request: Request) -> Database:
    return request.app.state.db


class SettingsResponse(BaseModel):
    mode: str  # demo | agent
    llm_configured: bool
    embedding_configured: bool


class SettingsUpdate(BaseModel):
    mode: str | None = None
    deepseek_key: str | None = None
    embedding_key: str | None = None


def _current_mode(s) -> str:
    return "demo" if s.is_mock() else "agent"


@router.get("", response_model=SettingsResponse)
async def get_settings_route(request: Request) -> SettingsResponse:
    s = get_settings()
    return SettingsResponse(
        mode=_current_mode(s),
        llm_configured=bool(s.DEEPSEEK_API_KEY),
        embedding_configured=bool(s.EMBEDDING_API_KEY),
    )


@router.post("", response_model=SettingsResponse)
async def update_settings(req: SettingsUpdate, request: Request) -> SettingsResponse:
    db = _get_db(request)
    s = get_settings()

    # 全空请求 → 400
    if req.mode is None and req.deepseek_key is None and req.embedding_key is None:
        raise HTTPException(status_code=400, detail="请求体为空，无可更新项")

    # mode 校验
    if req.mode is not None and req.mode not in ("demo", "agent"):
        raise HTTPException(status_code=400, detail="mode 必须为 demo 或 agent")

    # agent 模式但无 Key（本次未提供且当前也无）→ 400
    new_mode = req.mode if req.mode is not None else _current_mode(s)
    will_have_key = bool(req.deepseek_key) or bool(s.DEEPSEEK_API_KEY)
    if new_mode == "agent" and not will_have_key:
        raise HTTPException(
            status_code=400,
            detail="切换到 agent 模式需先配置 DeepSeek Key",
        )

    # 持久化：mode 总写；Key 仅在提供非空值时写（空 = 不改动）
    if req.mode is not None:
        await db.upsert_setting(_SETTING_MODE, req.mode)
    if req.deepseek_key:
        await db.upsert_setting(_SETTING_DEEPSEEK_KEY, req.deepseek_key)
    if req.embedding_key:
        await db.upsert_setting(_SETTING_EMBEDDING_KEY, req.embedding_key)

    # 热更新：直接打补丁内存单例（从请求值，跨场景一致）+ 清惰性依赖（新任务用新配置）
    s2 = patch_settings(
        mode=req.mode, deepseek_key=req.deepseek_key, embedding_key=req.embedding_key
    )
    reset_dependencies()

    return SettingsResponse(
        mode=_current_mode(s2),
        llm_configured=bool(s2.DEEPSEEK_API_KEY),
        embedding_configured=bool(s2.EMBEDDING_API_KEY),
    )


@router.post("/verify")
async def verify_key(request: Request) -> dict:
    s = get_settings()
    if not s.DEEPSEEK_API_KEY:
        raise HTTPException(status_code=400, detail="未配置 DeepSeek Key，无法验证")
    llm = get_llm(s)
    try:
        await llm.complete_text("请回复一个字：ok", system="仅做连通性验证")
        return {"valid": True, "message": "Key 有效，连通正常"}
    except LLMError as e:
        return {"valid": False, "message": f"Key 无效或网络异常：{e}"}
    except Exception as e:  # noqa: BLE001
        return {"valid": False, "message": f"验证失败：{type(e).__name__}: {e}"}
