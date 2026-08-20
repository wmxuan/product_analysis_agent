"""Mock 实现集合（无 Key 开发/体验/单测）。

- MockSearchAdapter：固定 5 条结果。
- mock_fetch：固定正文文本。
- MockEmbeddingClient：由文本哈希派生的确定性向量（维度取自配置）。
- MockLLMClient：按 schema 字段反射构造合法实例；usage 累加可测。

设计原则：mock 输出确定性、可复现、与真实接口同签名，便于上层无缝切换。
"""

from __future__ import annotations

import hashlib
import random
import re
import typing

from pydantic import BaseModel

from app.models import SearchResult

# ===== 搜索 =====
MOCK_SEARCH_RESULTS: list[SearchResult] = [
    SearchResult(
        title="Coze - 新一代 AI 应用开发平台",
        url="https://www.coze.cn",
        snippet="Coze 是新一代 AI 应用开发平台，支持可视化搭建智能体。",
    ),
    SearchResult(
        title="Coze 定价说明",
        url="https://www.coze.cn/pricing",
        snippet="Coze 提供免费额度与按量付费模式，详见定价页。",
    ),
    SearchResult(
        title="Coze 深度评测 - 某科技媒体",
        url="https://example.com/review/coze",
        snippet="本文从模型能力、工具调用、生态三方面评测 Coze。",
    ),
    SearchResult(
        title="Coze 社区讨论 - 开发者论坛",
        url="https://example.com/forum/coze",
        snippet="开发者分享 Coze 智能体的搭建经验与踩坑记录。",
    ),
    SearchResult(
        title="Coze 商业化分析 - 行业报告",
        url="https://example.com/report/coze",
        snippet="报告分析 Coze 的商业模式、市场地位与竞争格局。",
    ),
]


class MockSearchAdapter:
    """固定 5 条结果（去广告/去重后）。"""

    async def search(self, query: str, max_results: int = 10) -> list[SearchResult]:
        return list(MOCK_SEARCH_RESULTS[:max_results])


# ===== 抓取 =====
MOCK_FETCH_TEXT = (
    "Coze 是新一代 AI 应用开发平台，由字节跳动推出。"
    "核心功能：可视化智能体搭建、插件市场、知识库、工作流编排。"
    "目标用户：无代码开发者与有定制需求的工程师。"
    "定价：免费额度 + 按量付费，专业版按 token 与任务数计费。"
    "技术：支持多模型接入、Function Calling、RAG 与 MCP。"
    "市场：国内版本为扣子，海外版本为 Coze。"
)


async def mock_fetch(url: str, timeout: float = 10.0) -> str:
    """固定正文（演示抓取→入库链路，不触网）。"""
    return MOCK_FETCH_TEXT


# ===== Embedding =====
class MockEmbeddingClient:
    """确定性 mock 向量（由文本哈希派生），维度 = settings.EMBEDDING_DIM。"""

    def __init__(self, settings) -> None:
        self.dim = settings.EMBEDDING_DIM

    def _vec(self, text: str) -> list[float]:
        seed = hashlib.md5(text.encode("utf-8")).hexdigest()
        rng = random.Random(seed)
        return [rng.uniform(-1.0, 1.0) for _ in range(self.dim)]

    async def embed(self, texts: list[str], batch_size: int = 50) -> list[list[float]]:
        if not texts:
            return []
        return [self._vec(t[:8000]) for t in texts]

    async def embed_one(self, text: str) -> list[float]:
        return self._vec(text[:8000])


# ===== LLM =====
def _mock_value_for(ann: object) -> object:
    """按类型注解生成可用的占位值。"""
    if ann is str:
        return "mock"
    if ann is int:
        return 0
    if ann is float:
        return 0.0
    if ann is bool:
        return False
    origin = typing.get_origin(ann)
    if origin in (list, set, tuple):
        return []
    if origin is dict:
        return {}
    return None


def _mock_instance(schema: type[BaseModel]) -> BaseModel:
    """反射 schema 字段构造合法实例：优先用默认值，否则用类型占位值。"""
    data: dict[str, object] = {}
    for name, f in schema.model_fields.items():
        if f.is_required():
            data[name] = _mock_value_for(f.annotation)
        else:
            data[name] = f.get_default(call_default_factory=True)
    try:
        return schema.model_validate(data)
    except Exception:
        return schema.model_construct(**data)


def _extract_field(prompt: str, key: str) -> str | None:
    """从 prompt 抽取「key：value」首处 value。"""
    m = re.search(rf"{key}[：:]\s*(.+)", prompt)
    return m.group(1).strip() if m else None


def _extract_urls(text: str) -> list[str]:
    """从文本抽取所有 http(s) URL（去尾标点/括号）。"""
    return [u.rstrip("]。，；、）)\"'》") for u in re.findall(r"https?://\S+", text)]


def _mock_writing_instance(schema: type[BaseModel], prompt: str) -> BaseModel:
    """写作类 schema（含 content + citations）返回更像样的模板文本。

    从 prompt 抽研究对象/节标题/素材 URL，构造带引用的演示段落，
    使 mock 演示报告不再只是字面量 "mock"。不重复节标题（渲染层已打印）。
    """
    entity = _extract_field(prompt, "研究对象")
    if not entity or entity == "mock":
        entity = "该产品"
    title = _extract_field(prompt, "本节标题")
    urls = _extract_urls(prompt)
    body = (
        f"{entity}在{title or '本节'}方面的演示性结论（mock 模式：实际由 LLM 基于检索素材生成）。"
    )
    base = _mock_instance(schema)
    try:
        return base.model_copy(update={"content": body, "citations": urls[:1]})
    except Exception:  # noqa: BLE001 - schema 无 content/citations 字段时退回
        return base


class MockLLMClient:
    """Mock LLM：返回按 schema 构造的合法模型；usage 累加。

    写作类 schema（含 content+citations）返回带引用的模板文本，演示更直观。
    """

    def __init__(self, settings=None) -> None:
        self._settings = settings
        self._usage = {
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "input_cost": 0.0,
            "output_cost": 0.0,
            "cost": 0.0,
        }

    async def complete_json(
        self,
        prompt: str,
        schema: type[BaseModel],
        system: str = "",
        model: str | None = None,
        temperature: float = 0.3,
    ) -> BaseModel:
        self._account(input_tokens=200, output_tokens=100)
        fields = schema.model_fields
        if "content" in fields and "citations" in fields:
            return _mock_writing_instance(schema, prompt)
        return _mock_instance(schema)

    async def complete_text(self, prompt: str, system: str = "", model: str | None = None) -> str:
        self._account(input_tokens=300, output_tokens=200)
        return f"[mock 生成] {prompt[:200]}"

    def _account(self, input_tokens: int, output_tokens: int) -> None:
        s = self._settings
        price_in = s.PRICE_INPUT_PER_M if s else 1.5
        price_out = s.PRICE_OUTPUT_PER_M if s else 4.5
        self._usage["calls"] += 1
        self._usage["input_tokens"] += input_tokens
        self._usage["output_tokens"] += output_tokens
        ic = input_tokens / 1_000_000 * price_in
        oc = output_tokens / 1_000_000 * price_out
        self._usage["input_cost"] += ic
        self._usage["output_cost"] += oc
        self._usage["cost"] += ic + oc

    def get_usage_summary(self) -> dict:
        return dict(self._usage)
