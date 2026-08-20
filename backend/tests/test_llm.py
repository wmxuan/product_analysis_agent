"""LLM 测试：mock 返回合法模型、错误分类、重试次数、降级、usage 记账。

- mock 路径用 MockLLMClient（mock_settings）。
- 真实路径用注入式 fake openai client（real_settings + no_sleep），不触真实 API。
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from app.infra.llm import LLMClient, LLMError, get_llm
from app.infra.mock import MockLLMClient
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    BadRequestError,
)
from pydantic import BaseModel

# ===== 注入式 fake openai client（离线测真实路径）=====

_REQ = httpx.Request("POST", "https://api.deepseek.com/v1/chat/completions")


def _timeout_err() -> APITimeoutError:
    return APITimeoutError(request=_REQ)


def _conn_err() -> APIConnectionError:
    return APIConnectionError(message="conn error", request=_REQ)


def _status_err(code: int) -> APIStatusError:
    resp = httpx.Response(code, request=_REQ)
    return APIStatusError(message=f"status {code}", response=resp, body=None)


def _bad_request_err() -> BadRequestError:
    resp = httpx.Response(400, request=_REQ)
    return BadRequestError(message="bad request", response=resp, body=None)


def fake_llm_resp(content: str, prompt_tokens: int = 10, completion_tokens: int = 5):
    """模拟 openai chat.completions 响应对象。"""
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )


def fake_openai_client(script: list[tuple[str, object]]):
    """按脚本返回/抛错的注入式 openai client。

    script 元素：("ok", resp) 返回 resp；("err", exc) 抛 exc。
    返回 (client, calls)，calls 记录每次 create 的 kwargs（含 model）。
    """
    calls: list[dict] = []

    async def create(**kwargs):
        calls.append(kwargs)
        kind, val = script.pop(0)
        if kind == "err":
            raise val
        return val

    completions = SimpleNamespace(create=create)
    # 结构：client.chat.completions.create
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return client, calls


# ===== 目标 schema =====


class IntentSchema(BaseModel):
    """演示 complete_json 的目标 schema（字段均带默认值，mock 可构造合法实例）。"""

    entity: str = ""
    category: str = ""
    depth: str = "standard"


class StrictSchema(BaseModel):
    """含必填字段，用于测 schema 校验重试。"""

    name: str
    count: int = 0


# ===== Mock 路径 =====


async def test_mock_complete_json_returns_valid_model(mock_settings):
    llm = get_llm(mock_settings)
    r = await llm.complete_json("研究 Coze", IntentSchema, system="意图识别")
    assert isinstance(r, IntentSchema)
    assert r.depth == "standard"


async def test_mock_complete_text(mock_settings):
    llm = get_llm(mock_settings)
    txt = await llm.complete_text("写一段引言", system="你是写手")
    assert txt.startswith("[mock 生成]")


async def test_mock_writing_returns_template_with_citation(mock_settings):
    """写作类 schema（content+citations）返回模板文本 + 抽取的素材 URL。"""
    from app.agent.writer import SectionOutput

    llm = MockLLMClient(mock_settings)
    prompt = (
        "研究对象：Coze\n本节标题：背景与问题\n"
        "检索素材：\n[https://www.coze.cn] Coze 是 AI 平台。\n请撰写「背景与问题」节。"
    )
    r = await llm.complete_json(prompt, SectionOutput)
    assert isinstance(r, SectionOutput)
    assert "背景与问题" in r.content
    assert "Coze" in r.content
    assert r.citations == ["https://www.coze.cn"]


async def test_mock_writing_no_url_empty_citations(mock_settings):
    """素材无 URL 时 citations 为空，content 仍为模板文本。"""
    from app.agent.writer import SectionOutput

    llm = MockLLMClient(mock_settings)
    r = await llm.complete_json(
        "研究对象：X\n本节标题：解决方案\n素材：无链接文本。", SectionOutput
    )
    assert r.citations == []
    assert "解决方案" in r.content


async def test_mock_usage_accumulation(mock_settings):
    llm = get_llm(mock_settings)
    await llm.complete_json("a", IntentSchema)  # input 200 / output 100
    await llm.complete_text("b")  # input 300 / output 200
    u = llm.get_usage_summary()
    assert u["calls"] == 2
    assert u["input_tokens"] == 500
    assert u["output_tokens"] == 300
    assert u["cost"] > 0


def test_get_llm_factory_returns_mock(mock_settings):
    assert isinstance(get_llm(mock_settings), MockLLMClient)


def test_get_llm_factory_returns_real(real_settings):
    assert isinstance(get_llm(real_settings), LLMClient)


# ===== 真实路径：错误分类（注入 fake client）=====


async def test_call_timeout_maps_to_llmerror(real_settings, no_sleep):
    """APITimeoutError → LLMError(timeout)，重试+降级耗尽后抛。"""
    client, calls = fake_openai_client([("err", _timeout_err())] * 10)
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    with pytest.raises(LLMError) as ei:
        await llm.complete_json("x", IntentSchema)
    assert ei.value.error_code == "timeout"
    # FLASH 失败不升 PRO（单向降级），仅重试 3 次
    assert len(calls) == 3


async def test_call_rate_limit_maps_to_llmerror(real_settings, no_sleep):
    """429 → LLMError(rate_limit)。"""
    client, calls = fake_openai_client([("err", _status_err(429))] * 10)
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    with pytest.raises(LLMError) as ei:
        await llm.complete_json("x", IntentSchema)
    assert ei.value.error_code == "rate_limit"


async def test_call_network_maps_to_llmerror(real_settings, no_sleep):
    """APIConnectionError → LLMError(network)。"""
    client, calls = fake_openai_client([("err", _conn_err())] * 10)
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    with pytest.raises(LLMError) as ei:
        await llm.complete_json("x", IntentSchema)
    assert ei.value.error_code == "network"


async def test_call_api_status_maps_to_llmerror(real_settings, no_sleep):
    """500 → LLMError(api)。"""
    client, calls = fake_openai_client([("err", _status_err(500))] * 10)
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    with pytest.raises(LLMError) as ei:
        await llm.complete_json("x", IntentSchema)
    assert ei.value.error_code == "api"
    assert len(calls) == 3  # FLASH 失败不降级


async def test_call_bad_request_maps_to_llmerror(real_settings, no_sleep):
    """BadRequestError → LLMError(api)。"""
    client, calls = fake_openai_client([("err", _bad_request_err())] * 10)
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    with pytest.raises(LLMError) as ei:
        await llm.complete_json("x", IntentSchema)
    assert ei.value.error_code == "api"


# ===== JSON 解析 / schema 校验重试 =====


async def test_json_parse_retry_then_success(real_settings, no_sleep):
    """第 1 次返回非 JSON，第 2 次返回合法 JSON → 成功。"""
    bad = fake_llm_resp("not a json")
    good = fake_llm_resp('{"entity": "Coze", "depth": "standard"}')
    client, calls = fake_openai_client([("ok", bad), ("ok", good)])
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    r = await llm.complete_json("x", IntentSchema)
    assert isinstance(r, IntentSchema)
    assert r.entity == "Coze"
    assert len(calls) == 2


async def test_json_schema_validation_retry(real_settings, no_sleep):
    """第 1 次合法 JSON 但缺必填字段，第 2 次合法 → 成功。"""
    bad = fake_llm_resp('{"count": 5}')  # 缺 name
    good = fake_llm_resp('{"name": "X", "count": 1}')
    client, calls = fake_openai_client([("ok", bad), ("ok", good)])
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    r = await llm.complete_json("x", StrictSchema)
    assert r.name == "X"
    assert r.count == 1
    assert len(calls) == 2


async def test_json_parse_exhausted_raises_parse(real_settings, no_sleep):
    """连续非 JSON → 解析重试耗尽抛 parse（不降级）。"""
    bad = fake_llm_resp("not json at all")
    client, calls = fake_openai_client([("ok", bad)] * 10)
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    with pytest.raises(LLMError) as ei:
        await llm.complete_json("x", IntentSchema)
    assert ei.value.error_code == "parse"
    # parse_count <=2 重试，第 3 次抛 → 3 次调用
    assert len(calls) == 3


# ===== 降级（主模型耗尽后切另一档）=====


async def test_json_downgrade_pro_to_flash(real_settings, no_sleep):
    """PRO 3 次失败 → 单向降级 FLASH → FLASH 第 1 次成功。"""
    err = _conn_err()
    good = fake_llm_resp('{"entity": "Coze"}')
    client, calls = fake_openai_client([("err", err), ("err", err), ("err", err), ("ok", good)])
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    r = await llm.complete_json("x", IntentSchema, model=real_settings.MODEL_PRO)
    assert r.entity == "Coze"
    assert len(calls) == 4
    assert calls[0]["model"] == real_settings.MODEL_PRO
    assert calls[3]["model"] == real_settings.MODEL_FLASH


async def test_json_flash_failure_no_upgrade(real_settings, no_sleep):
    """FLASH 失败不升级 PRO：仅重试 3 次后抛，不降级。"""
    err = _conn_err()
    client, calls = fake_openai_client([("err", err)] * 10)
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    with pytest.raises(LLMError) as ei:
        await llm.complete_json("x", IntentSchema)  # 默认 FLASH
    assert ei.value.error_code == "network"
    assert len(calls) == 3  # 无降级


async def test_text_downgrade_pro_to_flash(real_settings, no_sleep):
    """complete_text 同样单向降级：PRO 失败 → FLASH。"""
    err = _timeout_err()
    good = fake_llm_resp("hello world")
    client, calls = fake_openai_client([("err", err), ("err", err), ("err", err), ("ok", good)])
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    txt = await llm.complete_text("x", model=real_settings.MODEL_PRO)
    assert txt == "hello world"
    assert len(calls) == 4
    assert calls[3]["model"] == real_settings.MODEL_FLASH


# ===== usage 记账 =====


async def test_usage_accounting(real_settings, no_sleep):
    """成功调用的 usage 记账正确（input/output token + 成本）。"""
    good = fake_llm_resp('{"entity": "A"}', prompt_tokens=100, completion_tokens=50)
    client, _calls = fake_openai_client([("ok", good)])
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    await llm.complete_json("x", IntentSchema)
    u = llm.get_usage_summary()
    assert u["calls"] == 1
    assert u["input_tokens"] == 100
    assert u["output_tokens"] == 50
    expected_cost = 100 / 1_000_000 * 1.5 + 50 / 1_000_000 * 4.5
    assert abs(u["cost"] - expected_cost) < 1e-9


async def test_usage_accumulates_across_calls(real_settings, no_sleep):
    """多次成功调用 usage 累加。"""
    r1 = fake_llm_resp('{"entity":"A"}', prompt_tokens=100, completion_tokens=50)
    r2 = fake_llm_resp('{"entity":"B"}', prompt_tokens=200, completion_tokens=80)
    client, _calls = fake_openai_client([("ok", r1), ("ok", r2)])
    llm = LLMClient(real_settings, client=client, sleep=no_sleep)
    await llm.complete_json("x", IntentSchema)
    await llm.complete_json("y", IntentSchema)
    u = llm.get_usage_summary()
    assert u["calls"] == 2
    assert u["input_tokens"] == 300
    assert u["output_tokens"] == 130
