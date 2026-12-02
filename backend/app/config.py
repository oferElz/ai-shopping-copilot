"""Application settings, read from environment variables and the repo-root `.env` file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = REPO_ROOT / ".env"
DEFAULT_DATABASE_PATH = BACKEND_DIR / "data" / "chat.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    llm_provider: Literal["gemini", "fake"] = "gemini"
    catalog_provider: Literal["dummyjson", "fake"] = "dummyjson"
    dummyjson_base_url: str = "https://dummyjson.com"
    database_path: Path = DEFAULT_DATABASE_PATH
    http_timeout_seconds: float = 10.0
    llm_timeout_seconds: float = 30.0
    # 6: declare_requests may take a step of its own, and the worst legitimate path
    # (declare, search, retry, rejected show, show) still keeps one step of margin.
    agent_max_steps: int = 6
    agent_max_searches: int = 6
    history_max_messages: int = 12
    category_cache_ttl_seconds: int = 3600
    eval_delay_seconds: float = 20.0
    # Runs per eval case: hard checks must pass in every run, judgment checks in >= 2/3.
    eval_repeats: int = Field(default=3, ge=1)
    # Max products one search returns, and max per group. `SearchQuery.limit` allows at most 30.
    search_result_limit: int = Field(default=30, ge=1, le=30)

    @field_validator("gemini_api_key")
    @classmethod
    def _blank_key_is_missing(cls, value: SecretStr | None) -> SecretStr | None:
        # `GEMINI_API_KEY=` (as in .env.example) must behave exactly like a missing key.
        if value is not None and not value.get_secret_value().strip():
            return None
        return value

    @field_validator("dummyjson_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("database_path")
    @classmethod
    def _resolve_database_path(cls, value: Path) -> Path:
        # A relative path (as in .env.example) is relative to the repo root, not the cwd.
        return value if value.is_absolute() else (REPO_ROOT / value).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
