"""Composition root: the only module that knows concrete classes."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
from fastapi import Request

from app.agent import GeminiLlmClient, ToolLoopShoppingAgent
from app.catalog import DummyJsonCatalog
from app.config import Settings
from app.contracts.protocols import ChatRepository, LlmClient, ProductCatalog, ShoppingAgent
from app.contracts.schemas import StorageNotice
from app.persistence import init_storage
from app.testing.fakes import (
    FakeCatalog,
    FakeShoppingAgent,
    InMemoryChatRepository,
    RuleBasedFakeLlm,
)

logger = logging.getLogger(__name__)


@dataclass
class Container:
    settings: Settings
    repository: ChatRepository
    catalog: ProductCatalog
    agent: ShoppingAgent
    storage_notice: StorageNotice | None = None


def build_fake_container(settings: Settings) -> Container:
    """In-memory repository + fixture catalog + fake agent. Used by tests and the OpenAPI export."""
    catalog = FakeCatalog()
    return Container(
        settings=settings,
        repository=InMemoryChatRepository(),
        catalog=catalog,
        agent=FakeShoppingAgent(catalog),
    )


class ConfigurationError(RuntimeError):
    """The settings can't start the app (e.g. LLM_PROVIDER=gemini without a key)."""


def _build_llm(settings: Settings) -> tuple[LlmClient, Callable[[], Awaitable[None]] | None]:
    if settings.llm_provider == "fake":
        return RuleBasedFakeLlm(), None
    if settings.gemini_api_key is None:  # `Settings` already turns a blank key into None
        raise ConfigurationError(
            "LLM_PROVIDER=gemini needs GEMINI_API_KEY. Put your key in the repo-root .env "
            "(see .env.example), or set LLM_PROVIDER=fake to run without a model."
        )
    gemini = GeminiLlmClient(settings)
    return gemini, gemini.aclose


def _build_catalog(settings: Settings, http: httpx.AsyncClient) -> ProductCatalog:
    if settings.catalog_provider == "fake":
        return FakeCatalog()
    return DummyJsonCatalog(http, settings)


async def build_container(
    settings: Settings, http: httpx.AsyncClient
) -> tuple[Container, Callable[[], Awaitable[None]]]:
    """Real parts chosen by LLM_PROVIDER / CATALOG_PROVIDER; returns (container, cleanup).

    The shared `http` client belongs to the caller (the lifespan closes it). The cleanup closes
    what this function opened: the LLM client and the database engine.
    """
    # The LLM first: a missing key fails before any file is touched.
    llm, close_llm = _build_llm(settings)
    try:
        storage = await init_storage(settings)
    except BaseException:
        if close_llm is not None:
            await close_llm()
        raise

    catalog = _build_catalog(settings, http)
    container = Container(
        settings=settings,
        repository=storage.repository,
        catalog=catalog,
        agent=ToolLoopShoppingAgent(llm, catalog, settings),
        storage_notice=storage.notice,
    )
    logger.info(
        "container built: llm=%s model=%s catalog=%s db=%s",
        settings.llm_provider,
        settings.gemini_model if settings.llm_provider == "gemini" else "-",
        settings.catalog_provider,
        settings.database_path,
    )

    async def cleanup() -> None:
        try:
            if close_llm is not None:
                await close_llm()
        finally:
            await storage.engine.dispose()

    return container, cleanup


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container
