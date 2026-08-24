"""统一配置管理（pydantic-settings）。

从 .env 读取；.env 不存在不报错（用默认值）；Key 为空时不抛错，
上层通过 is_mock() 判断是否走 mock 链路。
"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


# repo 根：backend/app/infra/config.py 向上 4 层
# <repo>/                   (4 parents up)
#   backend/                 (3)
#     app/                   (2)
#       infra/               (1)
#         config.py          (0)
_REPO_ROOT: Path = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """全部配置项（字段名即 .env 键名）。"""

    # ===== 模型（DeepSeek，必填，空则进入 mock 模式）=====
    DEEPSEEK_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.deepseek.com/v1"
    MODEL_FLASH: str = "deepseek-v4-flash"  # 轻量（意图/关键词规划）
    MODEL_PRO: str = "deepseek-v4-pro"  # 强（覆盖度判断/写作/复杂推理）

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
    FETCH_TIMEOUT: float = 15.0
    SEARCH_MAX_FETCH: int = 5  # 每次搜索最多抓取的新 URL 数（v1 从 3 调至 5）

    # ===== 成本记账（元/百万 token，用于估算，DeepSeek 价）=====
    PRICE_INPUT_PER_M: float = 1.5
    PRICE_OUTPUT_PER_M: float = 4.5

    # ===== 系统 =====
    # 注意：默认值走 repo 根绝对路径，避免 uvicorn cwd=backend 时把库建到 backend/data。
    # .env 仍可显式覆盖 DB_PATH/LOG_DIR（支持相对路径，按 repo 根解析）。
    DB_PATH: str = str(_REPO_ROOT / "data" / "agent.db")
    LOG_LEVEL: str = "INFO"
    LOG_DIR: str = str(_REPO_ROOT / "data" / "logs")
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


def _resolve_path(rel_or_abs: str) -> str:
    """DB_PATH / LOG_DIR 路径解析：相对路径按 repo 根拼接；绝对路径保留。

    创建父目录（best-effort），保证 logs 目录存在，避免首次启动日志初始化失败。
    """
    p = Path(rel_or_abs).expanduser()
    if not p.is_absolute():
        p = (_REPO_ROOT / p).resolve()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return str(p)


# ===== 单例（全局只初始化一次）=====
_cache: dict[str, Settings] = {}

# settings 表 → Settings 字段的映射键
_SETTING_MODE = "mode"
_SETTING_DEEPSEEK_KEY = "deepseek_api_key"
_SETTING_EMBEDDING_KEY = "embedding_api_key"


def _read_settings_overrides(db_path: str) -> dict[str, str]:
    """同步读 settings 表覆盖（best-effort，失败返回空）。

    用 stdlib sqlite3（WAL 允许并发读）。首次运行表未建 / db 不存在 → {}。
    settings 表是 Key 持久化的权威来源（data 卷，容器重建不丢）。

    注意：传入 db_path 必须已经由 _resolve_path 处理成绝对路径，且其父目录已 mkdir，
    否则 sqlite3.connect 在 cwd 变化时可能建到不同位置。
    """
    try:
        import sqlite3

        conn = sqlite3.connect(db_path)
        try:
            cur = conn.execute(
                "SELECT key, value FROM settings WHERE key IN (?,?,?)",
                (_SETTING_MODE, _SETTING_DEEPSEEK_KEY, _SETTING_EMBEDDING_KEY),
            )
            return {k: v for k, v in cur.fetchall() if v is not None}
        finally:
            conn.close()
    except Exception:
        return {}


def _apply_overrides(s: Settings, overrides: dict[str, str]) -> Settings:
    """把 settings 表覆盖应用到 Settings 实例（优先级：settings 表 > .env > 默认）。"""
    mode = overrides.get(_SETTING_MODE)
    if mode == "demo":
        s.MOCK_MODE = True
    elif mode == "agent":
        s.MOCK_MODE = False
    # Key：settings 表非空值覆盖 .env（空值不动，保留 .env/默认）
    dk = overrides.get(_SETTING_DEEPSEEK_KEY)
    if dk:
        s.DEEPSEEK_API_KEY = dk
    ek = overrides.get(_SETTING_EMBEDDING_KEY)
    if ek:
        s.EMBEDDING_API_KEY = ek
    return s


def get_settings() -> Settings:
    """返回单例 Settings（先读 .env，路径归一化，再叠加 settings 表覆盖）。

    归一化保证：
      * DB_PATH / LOG_DIR 始终按 repo 根解析 → 不会因 uvicorn 的 cwd 不同建到 backend/data 分裂库；
      * 父目录预先 mkdir，避免首次启动写库/日志失败。
    测试用 reset_settings_cache() 清缓存后再调用本函数。
    """
    if "settings" not in _cache:
        s = Settings()
        # .env 允许显式写相对路径，这里统一解析到 repo 根
        s.DB_PATH = _resolve_path(s.DB_PATH)
        s.LOG_DIR = _resolve_path(s.LOG_DIR)
        overrides = _read_settings_overrides(s.DB_PATH)
        if overrides:
            s = _apply_overrides(s, overrides)
        _cache["settings"] = s
    return _cache["settings"]


def reset_settings_cache() -> None:
    """重置单例缓存（设置变更后调用，下次 get_settings 重新读 .env + settings 表）。"""
    _cache.clear()


def reload_settings() -> Settings:
    """强制重读（设置 API 写入后调）：清缓存 + 重新读 .env + settings 表。"""
    reset_settings_cache()
    return get_settings()


def patch_settings(
    mode: str | None = None,
    deepseek_key: str | None = None,
    embedding_key: str | None = None,
) -> Settings:
    """直接打补丁内存单例（设置 API 用）。

    与 reload_settings() 的区别：reload 从 DB_PATH 重读（生产 db 路径 = app.state.db
    一致；测试注入临时 db 路径不同 → 会读错）。本函数从请求值直接改单例，跨场景一致；
    db 写入（upsert_setting）仅用于重启持久化——重启时 get_settings 读 DB_PATH
    （生产 = 持久化 db）自动应用。
    """
    s = get_settings()
    if mode == "demo":
        s.MOCK_MODE = True
    elif mode == "agent":
        s.MOCK_MODE = False
    if deepseek_key:
        s.DEEPSEEK_API_KEY = deepseek_key
    if embedding_key:
        s.EMBEDDING_API_KEY = embedding_key
    return s
