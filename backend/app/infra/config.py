"""统一配置管理（pydantic-settings）。

从 .env 读取；.env 不存在不报错（用默认值）；Key 为空时不抛错，
上层通过 is_mock() 判断是否走 mock 链路。
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """全部配置项（字段名即 .env 键名）。"""

    # ===== 模型（DeepSeek，必填，空则进入 mock 模式）=====
    DEEPSEEK_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.deepseek.com/v1"
    MODEL_FLASH: str = "deepseek-chat"  # 轻量（意图/判断）
    MODEL_PRO: str = "deepseek-reasoner"  # 强（写作/复杂推理）

    # ===== Embedding（OpenAI 兼容接口，如硅基流动）=====
    EMBEDDING_API_KEY: str = ""
    EMBEDDING_BASE_URL: str = ""
    EMBEDDING_MODEL: str = "BAAI/bge-m3"
    EMBEDDING_DIM: int = 1024

    # ===== 搜索 =====
    SEARCH_PROVIDER: str = "duckduckgo"  # duckduckgo | serper
    SERPER_API_KEY: str = ""

    # ===== 预算与并发（护栏）=====
    MAX_SEARCH_BUDGET: int = 12  # 每任务搜索次数上限
    MAX_STEPS: int = 20  # 每任务推理步数上限
    MAX_CONCURRENCY: int = 3  # 同时运行任务数
    MAX_LLM_RETRIES: int = 3
    MAX_EMBEDDING_RETRIES: int = 3  # embedding 单列重试（与 LLM 解耦）
    MAX_FETCH_RETRIES: int = 3
    FETCH_TIMEOUT: float = 10.0

    # ===== 成本记账（元/百万 token，用于估算，DeepSeek 价）=====
    PRICE_INPUT_PER_M: float = 1.5
    PRICE_OUTPUT_PER_M: float = 4.5

    # ===== 系统 =====
    DB_PATH: str = "data/agent.db"
    LOG_LEVEL: str = "INFO"
    LOG_DIR: str = "data/logs"
    MOCK_MODE: bool = False  # true = 所有外部调用走 mock
    SSE_HEARTBEAT: int = 15  # 秒

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # .env 中存在未知键不报错
    )

    def is_mock(self) -> bool:
        """是否走 mock 全链：显式 MOCK_MODE 或 LLM Key 为空。

        - MOCK_MODE=true：强制 mock（无 Key 体验完整 UI）。
        - DEEPSEEK_API_KEY 为空：无 LLM 无法做真实研究，走 mock。
        """
        return self.MOCK_MODE or not self.DEEPSEEK_API_KEY

    def is_llm_mock(self) -> bool:
        """LLM 是否走 mock（与全局 is_mock 一致）。"""
        return self.is_mock()

    def is_embedding_mock(self) -> bool:
        """Embedding 是否走 mock：全局 mock 或无 Embedding Key。"""
        return self.MOCK_MODE or not self.EMBEDDING_API_KEY


# ===== 单例（全局只初始化一次）=====
_cache: dict[str, Settings] = {}


def get_settings() -> Settings:
    """返回单例 Settings。测试用 reset_settings_cache() 重置。"""
    if "settings" not in _cache:
        _cache["settings"] = Settings()
    return _cache["settings"]


def reset_settings_cache() -> None:
    """重置单例缓存（测试用）。"""
    _cache.clear()
