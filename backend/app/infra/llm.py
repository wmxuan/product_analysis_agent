"""DeepSeek 调用封装——JSON mode、Pydantic 校验、重试、降级、token 记账。

错误码分类：rate_limit|timeout|network|parse|api。
- 异常类（timeout/rate_limit/network/api）：退避重试 ≤ MAX_LLM_RETRIES（1/2/4 秒）。
- JSON 解析/校验失败：取原文拼进提示重试 ≤2 次（不退避）。
- 主模型耗尽重试后自动降级到另一档模型再试一次。
- mock 模式由 MockLLMClient 提供（见 mock.py）。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from loguru import logger
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    BadRequestError,
)
from pydantic import BaseModel, ValidationError

from .config import Settings


class LLMError(Exception):
    """带 error_code 的 LLM 异常。"""

    def __init__(self, message: str, error_code: str = "api") -> None:
        super().__init__(message)
        self.error_code = error_code  # rate_limit|timeout|network|parse|api


class LLMClient:
    def __init__(self, settings: Settings, client: Any = None, sleep=None) -> None:
        self.settings = settings
        self._client = client or AsyncOpenAI(
            api_key=settings.DEEPSEEK_API_KEY, base_url=settings.LLM_BASE_URL
        )
        self._sleep = sleep or asyncio.sleep
        self._usage: dict[str, Any] = {
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "input_cost": 0.0,
            "output_cost": 0.0,
            "cost": 0.0,
        }

    # ===== 对外 =====
    async def complete_json(
        self,
        prompt: str,
        schema: type[BaseModel],
        system: str = "",
        model: str | None = None,
        temperature: float = 0.3,
    ) -> BaseModel:
        return await self._do_json(prompt, schema, system, model, temperature, True)

    async def complete_text(self, prompt: str, system: str = "", model: str | None = None) -> str:
        return await self._do_text(prompt, system, model, True)

    def get_usage_summary(self) -> dict:
        return dict(self._usage)

    # ===== JSON 实现 =====
    async def _do_json(
        self,
        prompt: str,
        schema: type[BaseModel],
        system: str,
        model: str | None,
        temperature: float,
        allow_downgrade: bool,
    ) -> BaseModel:
        use_model = model or self.settings.MODEL_FLASH
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        max_retries = self.settings.MAX_LLM_RETRIES
        last_err: LLMError | None = None
        parse_count = 0
        for attempt in range(max_retries):
            try:
                content = await self._call(use_model, messages, temperature, json_mode=True)
            except LLMError as e:
                last_err = e
                if attempt < max_retries - 1:
                    await self._sleep(2**attempt)
                continue
            # 解析 JSON
            try:
                data = json.loads(content)
            except json.JSONDecodeError:
                parse_count += 1
                if parse_count <= 2:
                    messages.append({"role": "assistant", "content": content})
                    messages.append(
                        {
                            "role": "user",
                            "content": "上次输出不是合法 JSON，请只输出合法 JSON 对象。",
                        }
                    )
                    last_err = LLMError(f"json decode failed: {content[:120]}", "parse")
                    continue
                raise LLMError(f"json decode failed: {content[:120]}", "parse") from None
            # schema 校验
            try:
                return schema.model_validate(data)
            except ValidationError as e:
                parse_count += 1
                if parse_count <= 2:
                    messages.append({"role": "assistant", "content": content})
                    hint = (
                        f"输出不符合 schema：{e.errors()[:3]}，"
                        "请按 schema 重新输出合法 JSON。"
                    )
                    messages.append({"role": "user", "content": hint})
                    last_err = LLMError("schema validation failed", "parse")
                    continue
                raise LLMError(f"schema validation failed: {e}", "parse") from e
        # 重试耗尽：单向降级，仅 PRO→FLASH（FLASH 失败不升 PRO，避免轻量任务升级到强模型）
        if (
            allow_downgrade
            and last_err is not None
            and last_err.error_code != "parse"
            and use_model == self.settings.MODEL_PRO
        ):
            alt = self.settings.MODEL_FLASH
            logger.warning(f"LLM(json) {use_model} 失败，单向降级到 {alt}")
            return await self._do_json(prompt, schema, system, alt, temperature, False)
        raise last_err or LLMError("unknown", "api")

    # ===== 文本实现 =====
    async def _do_text(
        self, prompt: str, system: str, model: str | None, allow_downgrade: bool
    ) -> str:
        use_model = model or self.settings.MODEL_FLASH
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        max_retries = self.settings.MAX_LLM_RETRIES
        last_err: LLMError | None = None
        for attempt in range(max_retries):
            try:
                return await self._call(use_model, messages, 0.7, json_mode=False)
            except LLMError as e:
                last_err = e
                if attempt < max_retries - 1:
                    await self._sleep(2**attempt)
        # 单向降级：仅 PRO→FLASH
        if (
            allow_downgrade
            and last_err is not None
            and use_model == self.settings.MODEL_PRO
        ):
            alt = self.settings.MODEL_FLASH
            logger.warning(f"LLM(text) {use_model} 失败，单向降级到 {alt}")
            return await self._do_text(prompt, system, alt, False)
        raise last_err or LLMError("unknown", "api")

    # ===== 单次调用 + 异常映射 + 记账 =====
    async def _call(
        self, model: str, messages: list[dict], temperature: float, json_mode: bool
    ) -> str:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            resp = await self._client.chat.completions.create(**kwargs)
        except APITimeoutError as e:
            raise LLMError(str(e), "timeout") from e
        except asyncio.TimeoutError as e:
            raise LLMError(str(e), "timeout") from e
        except APIStatusError as e:
            if e.status_code == 429:
                raise LLMError(str(e), "rate_limit") from e
            raise LLMError(str(e), "api") from e
        except APIConnectionError as e:
            raise LLMError(str(e), "network") from e
        except BadRequestError as e:
            raise LLMError(str(e), "api") from e
        usage = getattr(resp, "usage", None)
        if usage is not None:
            self._account(usage)
        return resp.choices[0].message.content or ""

    def _account(self, usage: Any) -> None:
        pt = getattr(usage, "prompt_tokens", 0) or 0
        ct = getattr(usage, "completion_tokens", 0) or 0
        self._usage["calls"] += 1
        self._usage["input_tokens"] += pt
        self._usage["output_tokens"] += ct
        ic = pt / 1_000_000 * self.settings.PRICE_INPUT_PER_M
        oc = ct / 1_000_000 * self.settings.PRICE_OUTPUT_PER_M
        self._usage["input_cost"] += ic
        self._usage["output_cost"] += oc
        self._usage["cost"] += ic + oc


def get_llm(settings: Settings):
    """工厂：mock 模式返回 MockLLMClient，否则 LLMClient。"""
    if settings.is_llm_mock():
        from .mock import MockLLMClient

        return MockLLMClient(settings)
    return LLMClient(settings)
