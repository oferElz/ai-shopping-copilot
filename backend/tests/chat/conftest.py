"""Shared fixtures for the chat backend tests: a fresh SQLite file per test."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.config import Settings
from app.persistence.storage import StorageInitResult, init_storage


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    return Settings(
        _env_file=None,
        database_path=tmp_path / "data" / "chat.db",
        llm_provider="fake",
        catalog_provider="fake",
        **overrides,  # type: ignore[arg-type]
    )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
async def storage(settings: Settings) -> AsyncIterator[StorageInitResult]:
    result = await init_storage(settings)
    try:
        yield result
    finally:
        await result.engine.dispose()
