"""The app factory and its error mapping."""

import logging
from collections.abc import AsyncIterator

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI

from app.config import Settings
from app.contracts.errors import (
    AppError,
    CatalogUnavailable,
    ChatNotFound,
    InvalidRequest,
    LlmRateLimited,
    LlmUnavailable,
    NotFound,
    StorageFull,
    StorageUnavailable,
)
from app.main import create_app
from app.wiring import Container, build_fake_container


@pytest.fixture
def container() -> Container:
    return build_fake_container(Settings(_env_file=None))


@pytest.fixture
def app(container: Container) -> FastAPI:
    app = create_app(container)

    async def raise_app_error(kind: str) -> None:
        errors: dict[str, AppError] = {
            "invalid": InvalidRequest(),
            "chat": ChatNotFound(),
            "route": NotFound(),
            "rate": LlmRateLimited(),
            "llm": LlmUnavailable(),
            "catalog": CatalogUnavailable(),
            "storage": StorageUnavailable(),
            "full": StorageFull(),
            "custom": LlmUnavailable("Custom message"),
        }
        raise errors[kind]

    async def raise_unexpected() -> None:
        raise RuntimeError("secret internal detail")

    app.add_api_route("/test/app-error/{kind}", raise_app_error)
    app.add_api_route("/test/unexpected", raise_unexpected)
    return app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


@pytest.mark.parametrize(
    ("kind", "status", "code"),
    [
        ("invalid", 422, "validation_error"),
        ("chat", 404, "chat_not_found"),
        ("route", 404, "not_found"),
        ("rate", 429, "rate_limited"),
        ("llm", 503, "llm_unavailable"),
        ("catalog", 503, "catalog_unavailable"),
        ("storage", 503, "storage_unavailable"),
        ("full", 507, "storage_full"),
    ],
)
async def test_app_errors_become_error_response(
    client: httpx.AsyncClient, kind: str, status: int, code: str
) -> None:
    response = await client.get(f"/test/app-error/{kind}")
    assert response.status_code == status
    body = response.json()
    assert body["code"] == code
    assert isinstance(body["message"], str) and body["message"]
    assert set(body) == {"code", "message"}


async def test_rate_limited_message(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/app-error/rate")
    assert response.json()["message"] == (
        "The assistant is busy right now. Please try again in a minute."
    )


async def test_custom_message_is_kept(client: httpx.AsyncClient) -> None:
    response = await client.get("/test/app-error/custom")
    assert response.json() == {"code": "llm_unavailable", "message": "Custom message"}


async def test_unexpected_error_becomes_500_without_details(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    response = await client.get("/test/unexpected")
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "internal_error"
    assert "secret" not in body["message"]
    assert any(record.exc_info for record in caplog.records), "logged with a stack trace"


@pytest.mark.parametrize(
    "payload",
    [{"content": ""}, {"content": "   \n\t "}, {"content": "x" * 2001}, {}, {"content": 5}],
)
async def test_invalid_message_body_is_422_validation_error(
    client: httpx.AsyncClient, payload: dict[str, object]
) -> None:
    response = await client.post("/api/chats/some-id/messages", json=payload)
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert set(body) == {"code", "message"}


async def test_unexpected_error_is_logged_once_and_not_re_raised(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    """Starlette re-raises what reaches an `Exception` handler, so the server could log
    it a second time. A transport that raises app exceptions proves nothing reaches it."""
    caplog.set_level(logging.DEBUG)
    async with LifespanManager(app) as manager:
        transport = httpx.ASGITransport(app=manager.app, raise_app_exceptions=True)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/test/unexpected")
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    traced = [record for record in caplog.records if record.exc_info]
    assert len(traced) == 1
    assert "GET /test/unexpected" in traced[0].getMessage()


async def test_unknown_route_is_not_found(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json() == {"code": "not_found", "message": NotFound.default_message}


async def test_wrong_method_is_not_found_and_keeps_allow_header(
    client: httpx.AsyncClient,
) -> None:
    response = await client.delete("/api/chats")
    assert response.status_code == 405
    assert response.json() == {"code": "not_found", "message": NotFound.default_message}
    assert response.headers["allow"]  # Starlette lists the first matching route's methods


async def test_unknown_chat_stays_chat_not_found(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/chats/00000000-0000-4000-8000-000000000000")
    assert response.status_code == 404
    assert response.json()["code"] == "chat_not_found"


async def test_container_is_on_app_state(app: FastAPI, container: Container) -> None:
    assert app.state.container is container
