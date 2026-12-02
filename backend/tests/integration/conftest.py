"""Integration fixtures: the real classes wired together, no network, no real model.

- `SqliteChatRepository` on a fresh temp file (via `init_storage`);
- `DummyJsonCatalog` over real DummyJSON responses recorded on 2026-11-30 (respx,
  `tests/catalog/recorded.py`);
- `ToolLoopShoppingAgent` driven by a scripted or hand-written `LlmClient`.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from asgi_lifespan import LifespanManager
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent import ToolLoopShoppingAgent
from app.catalog import DummyJsonCatalog
from app.config import Settings
from app.contracts.protocols import LlmClient
from app.main import create_app
from app.persistence import init_storage
from app.wiring import Container
from tests.catalog.recorded import BASE_URL, SSL_CONTEXT, recorded_dummyjson


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_path": tmp_path / "data" / "chat.db",
        "dummyjson_base_url": BASE_URL,
        "llm_provider": "fake",
        "catalog_provider": "dummyjson",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def dummyjson() -> Iterator[respx.MockRouter]:
    with recorded_dummyjson() as router:
        yield router


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(verify=SSL_CONTEXT) as client:
        yield client


class SimulatedFullDisk:
    """Makes the real SQLite file behave like a full disk, inside SQLite itself.

    While `full` is set, every connection the app checks out gets `PRAGMA max_page_count`
    at its current size (SQLite never lowers it below that). A write that fits in the
    existing pages still works; a write that needs a new page fails in SQLite with
    "database or disk is full", the same error a real full disk gives. Nothing in the app
    is patched: the repository's own error translation turns it into `StorageFull`.
    """

    _NO_LIMIT = 1_073_741_823  # SQLite's classic default maximum

    def __init__(self) -> None:
        self.full = False

    def attach(self, engine: AsyncEngine) -> None:
        event.listen(engine.sync_engine, "checkout", self._on_checkout)

    def _on_checkout(self, dbapi_connection: Any, record: Any, proxy: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute(f"PRAGMA max_page_count = {1 if self.full else self._NO_LIMIT}")
        cursor.close()


@asynccontextmanager
async def running_app(
    settings: Settings,
    llm: LlmClient,
    http: httpx.AsyncClient,
    *,
    disk: SimulatedFullDisk | None = None,
) -> AsyncIterator[httpx.AsyncClient]:
    """One app instance on the real SQLite file. Leaving the block is a server shutdown."""
    storage = await init_storage(settings)
    if disk is not None:
        disk.attach(storage.engine)
    catalog = DummyJsonCatalog(http, settings)
    container = Container(
        settings=settings,
        repository=storage.repository,
        catalog=catalog,
        agent=ToolLoopShoppingAgent(llm, catalog, settings),
        storage_notice=storage.notice,
    )
    app = create_app(container)
    try:
        async with (
            LifespanManager(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            yield client
    finally:
        await storage.engine.dispose()


async def new_chat(client: httpx.AsyncClient) -> str:
    response = await client.post("/api/chats")
    assert response.status_code == 201
    chat_id: str = response.json()["id"]
    return chat_id


async def send(client: httpx.AsyncClient, chat_id: str, content: str, **extra: Any) -> Any:
    return await client.post(f"/api/chats/{chat_id}/messages", json={"content": content, **extra})


async def get_chat(client: httpx.AsyncClient, chat_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/chats/{chat_id}")
    assert response.status_code == 200
    detail: dict[str, Any] = response.json()
    return detail


def card_ids(message: dict[str, Any]) -> list[list[int]]:
    return [[p["id"] for p in g["products"]] for g in message["groups"]]


def titles(group: dict[str, Any]) -> list[str]:
    return [p["title"] for p in group["products"]]
