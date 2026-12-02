"""Shared fixtures for the agent tests: fake settings and the fixture catalog."""

import pytest

from app.config import Settings
from app.testing.fakes import FakeCatalog


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, llm_provider="fake", catalog_provider="fake")  # type: ignore[call-arg]


@pytest.fixture
def catalog() -> FakeCatalog:
    return FakeCatalog()
