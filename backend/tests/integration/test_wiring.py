"""`build_container` and the real lifespan (`create_app()` without a container)."""

from pathlib import Path

import httpx
import pytest
from asgi_lifespan import LifespanManager
from pydantic import SecretStr

import app.main as main_module
from app.agent import GeminiLlmClient, ToolLoopShoppingAgent
from app.catalog import DummyJsonCatalog
from app.persistence import SqliteChatRepository
from app.testing.fakes import FakeCatalog
from app.wiring import ConfigurationError, build_container
from tests.integration.conftest import make_settings


async def test_fake_providers_build_real_storage_and_agent(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, catalog_provider="fake")
    async with httpx.AsyncClient() as http:
        container, cleanup = await build_container(settings, http)
        try:
            assert isinstance(container.repository, SqliteChatRepository)
            assert isinstance(container.catalog, FakeCatalog)
            assert isinstance(container.agent, ToolLoopShoppingAgent)
            assert container.storage_notice is None
            assert settings.database_path.exists()
        finally:
            await cleanup()


async def test_real_providers_are_chosen_by_settings(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path, llm_provider="gemini", gemini_api_key=SecretStr("test-key-not-real")
    )
    async with httpx.AsyncClient() as http:
        container, cleanup = await build_container(settings, http)
        try:
            assert isinstance(container.catalog, DummyJsonCatalog)
            agent = container.agent
            assert isinstance(agent, ToolLoopShoppingAgent)
            assert any(isinstance(v, GeminiLlmClient) for v in vars(agent).values())
        finally:
            await cleanup()


@pytest.mark.parametrize("key", [None, "", "   "])
async def test_gemini_without_a_key_fails_fast_before_touching_storage(
    tmp_path: Path, key: str | None
) -> None:
    settings = make_settings(
        tmp_path,
        llm_provider="gemini",
        gemini_api_key=SecretStr(key) if key is not None else None,
    )
    async with httpx.AsyncClient() as http:
        with pytest.raises(ConfigurationError, match="GEMINI_API_KEY"):
            await build_container(settings, http)
    assert not settings.database_path.exists()


async def test_corrupt_database_gives_a_notice_through_the_real_lifespan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(tmp_path, catalog_provider="fake")
    settings.database_path.parent.mkdir(parents=True)
    settings.database_path.write_bytes(b"this is not a database")
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)

    app = main_module.create_app()
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c,
    ):
        listed = (await c.get("/api/chats")).json()
        assert listed["chats"] == []
        notice = listed["storage_notice"]
        assert notice["kind"] == "recovered_from_corruption"
        assert (settings.database_path.parent / notice["backup_file"]).read_bytes() == (
            b"this is not a database"
        )


async def test_real_lifespan_with_fake_providers_serves_the_whole_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the Playwright run starts: LLM_PROVIDER=fake, CATALOG_PROVIDER=fake."""
    settings = make_settings(tmp_path, catalog_provider="fake")
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)

    app = main_module.create_app()
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c,
    ):
        chat_id = (await c.post("/api/chats")).json()["id"]
        laptop = await c.post(f"/api/chats/{chat_id}/messages", json={"content": "laptop"})
        assert laptop.status_code == 200
        groups = laptop.json()["assistant_message"]["groups"]
        assert groups and all(p["category"] == "laptops" for p in groups[0]["products"])

        flight = await c.post(
            f"/api/chats/{chat_id}/messages", json={"content": "a flight to Tokyo"}
        )
        assert flight.status_code == 200
        assert flight.json()["assistant_message"]["groups"] == []
