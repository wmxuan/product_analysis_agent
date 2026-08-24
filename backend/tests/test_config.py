"""配置管理测试：默认值、.env/环境变量覆盖、is_mock 判定。"""

from __future__ import annotations

from app.infra.config import Settings, get_settings, reset_settings_cache


def test_defaults_no_env():
    """不读 .env、无环境变量时使用默认值。"""
    s = Settings(_env_file=None)
    assert s.DEEPSEEK_API_KEY == ""
    assert s.LLM_BASE_URL == "https://api.deepseek.com/v1"
    assert s.MODEL_FLASH == "deepseek-v4-flash"
    assert s.MODEL_PRO == "deepseek-v4-pro"
    assert s.EMBEDDING_MODEL == "BAAI/bge-m3"
    assert s.EMBEDDING_DIM == 1024
    assert s.SEARCH_PROVIDER == "duckduckgo"
    assert s.MAX_SEARCH_BUDGET == 12
    assert s.MAX_STEPS == 20
    assert s.MAX_CONCURRENCY == 3
    assert s.MAX_LLM_RETRIES == 3
    assert s.PRICE_INPUT_PER_M == 1.5
    assert s.PRICE_OUTPUT_PER_M == 4.5
    assert s.MOCK_MODE is False
    assert s.SSE_HEARTBEAT == 15


def test_env_override(monkeypatch):
    """环境变量优先于默认值，且覆盖 .env。"""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-abc")
    monkeypatch.setenv("MODEL_FLASH", "my-flash")
    monkeypatch.setenv("EMBEDDING_DIM", "768")
    monkeypatch.setenv("MAX_SEARCH_BUDGET", "20")
    monkeypatch.setenv("MOCK_MODE", "true")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    reset_settings_cache()
    s = get_settings()
    assert s.DEEPSEEK_API_KEY == "sk-abc"
    assert s.MODEL_FLASH == "my-flash"
    assert s.EMBEDDING_DIM == 768
    assert s.MAX_SEARCH_BUDGET == 20
    assert s.MOCK_MODE is True
    assert s.LOG_LEVEL == "DEBUG"


def test_is_mock_when_key_empty(monkeypatch):
    """无 LLM Key → is_mock() 为 True（mock 全链）。"""
    monkeypatch.setenv("MOCK_MODE", "false")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    reset_settings_cache()
    assert get_settings().is_mock() is True
    assert get_settings().is_llm_mock() is True


def test_is_mock_when_explicit(monkeypatch):
    """MOCK_MODE=true（即使有 Key）→ is_mock() 为 True。"""
    monkeypatch.setenv("MOCK_MODE", "true")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-x")
    reset_settings_cache()
    assert get_settings().is_mock() is True


def test_is_mock_false_when_key_set(monkeypatch):
    """有 Key 且 MOCK_MODE=false → is_mock() 为 False。"""
    monkeypatch.setenv("MOCK_MODE", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-x")
    reset_settings_cache()
    s = get_settings()
    assert s.is_mock() is False
    assert s.is_llm_mock() is False


def test_is_embedding_mock(monkeypatch):
    """Embedding mock 判定独立于 LLM：无 Embedding Key 即 mock。"""
    monkeypatch.setenv("MOCK_MODE", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-x")  # LLM 有 Key
    monkeypatch.delenv("EMBEDDING_API_KEY", raising=False)  # Embedding 无 Key
    reset_settings_cache()
    s = get_settings()
    assert s.is_mock() is False  # LLM 有 Key，全局非 mock
    assert s.is_embedding_mock() is True  # 但 Embedding 仍 mock


def test_missing_env_file_no_error():
    """.env 不存在不报错（用默认值）。"""
    # _env_file 指向不存在的文件，应静默回退默认
    s = Settings(_env_file="/nonexistent/path/.env")
    assert s.DEEPSEEK_API_KEY == ""
    assert s.MOCK_MODE is False


def test_get_settings_singleton(monkeypatch):
    """get_settings() 单例：同进程返回同一实例。"""
    monkeypatch.setenv("MOCK_MODE", "true")
    reset_settings_cache()
    assert get_settings() is get_settings()
    reset_settings_cache()
    # reset 后是新实例
    assert get_settings() is get_settings()
