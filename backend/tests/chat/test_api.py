"""The 4 endpoints through `create_app(container)` + `httpx.AsyncClient`."""

import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager

from app.config import Settings
from app.contracts.errors import (
    AppError,
    CatalogUnavailable,
    LlmRateLimited,
    LlmUnavailable,
    StorageFull,
    StorageUnavailable,
)
from app.contracts.protocols import ChatRepository, ShoppingAgent
from app.contracts.schemas import AgentReply, ChatSummary, ErrorResponse, MessageOut, StorageNotice
from app.main import create_app
from app.persistence.storage import StorageInitResult
from app.testing.fakes import (
    FailingShoppingAgent,
    FakeCatalog,
    FakeShoppingAgent,
    InMemoryChatRepository,
)
from app.wiring import Container, build_fake_container
from tests.chat.helpers import GatedAgent, within

UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


async def _client(container: Container) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(container)
    async with (
        LifespanManager(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c,
    ):
        yield c


def _container(
    settings: Settings,
    *,
    repository: ChatRepository | None = None,
    agent: ShoppingAgent | None = None,
    notice: StorageNotice | None = None,
) -> Container:
    catalog = FakeCatalog()
    return Container(
        settings=settings,
        repository=repository or InMemoryChatRepository(),
        catalog=catalog,
        agent=agent or FakeShoppingAgent(catalog),
        storage_notice=notice,
    )


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async for c in _client(build_fake_container(settings)):
        yield c


def _assert_error(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    ErrorResponse.model_validate(body)
    assert set(body) == {"code", "message"}
    assert body["code"] == code
    assert body["message"]
    return body


async def _new_chat(client: httpx.AsyncClient) -> str:
    response = await client.post("/api/chats")
    assert response.status_code == 201
    chat_id: str = response.json()["id"]
    return chat_id


# ---------- happy paths ----------
async def test_create_chat(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/chats")
    assert response.status_code == 201
    chat = ChatSummary.model_validate(response.json())
    assert chat.title == "New chat"


async def test_list_chats_newest_first_without_notice(client: httpx.AsyncClient) -> None:
    first = await _new_chat(client)
    second = await _new_chat(client)
    response = await client.get("/api/chats")
    assert response.status_code == 200
    body = response.json()
    assert [c["id"] for c in body["chats"]] == [second, first]
    assert body["storage_notice"] is None

    await client.post(f"/api/chats/{first}/messages", json={"content": "headphones"})
    body = (await client.get("/api/chats")).json()
    assert [c["id"] for c in body["chats"]] == [first, second]
    assert body["chats"][0]["title"] == "headphones"


async def test_list_chats_includes_the_storage_notice(settings: Settings) -> None:
    notice = StorageNotice(
        kind="recovered_from_corruption",
        message="Your saved chats could not be read.",
        backup_file="chat.db.corrupt-20261130T120000",
        occurred_at=datetime(2026, 11, 30, 12, tzinfo=UTC),
    )
    async for c in _client(_container(settings, notice=notice)):
        body = (await c.get("/api/chats")).json()
        assert StorageNotice.model_validate(body["storage_notice"]) == notice


async def test_get_chat(client: httpx.AsyncClient) -> None:
    chat_id = await _new_chat(client)
    response = await client.get(f"/api/chats/{chat_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == chat_id
    assert body["messages"] == []


async def test_send_message_returns_both_messages_with_cards(client: httpx.AsyncClient) -> None:
    chat_id = await _new_chat(client)
    response = await client.post(
        f"/api/chats/{chat_id}/messages", json={"content": "  headphones  "}
    )
    assert response.status_code == 200
    body = response.json()
    user, assistant = body["user_message"], body["assistant_message"]
    assert user["content"] == "headphones"  # stripped
    assert (user["role"], user["status"]) == ("user", "completed")
    assert (assistant["role"], assistant["status"]) == ("assistant", "completed")
    assert assistant["error_code"] is None
    card = assistant["groups"][0]["products"][0]
    assert {"id", "title", "description", "price", "thumbnail", "category"} <= set(card)


async def test_out_of_catalog_request_returns_text_only(client: httpx.AsyncClient) -> None:
    chat_id = await _new_chat(client)
    body = (
        await client.post(f"/api/chats/{chat_id}/messages", json={"content": "a flight to Tokyo"})
    ).json()
    assert body["assistant_message"]["status"] == "completed"
    assert body["assistant_message"]["groups"] == []


async def test_refresh_shows_the_same_messages_and_cards(client: httpx.AsyncClient) -> None:
    chat_id = await _new_chat(client)
    sent = (
        await client.post(f"/api/chats/{chat_id}/messages", json={"content": "headphones"})
    ).json()
    # "Refresh": the browser loads the chat again from its URL.
    loaded = (await client.get(f"/api/chats/{chat_id}")).json()
    assert loaded["messages"] == [sent["user_message"], sent["assistant_message"]]
    assert loaded["messages"][1]["groups"][0]["products"]
    assert loaded["title"] == "headphones"


async def test_refresh_with_sqlite_and_a_server_restart(
    settings: Settings, storage: StorageInitResult
) -> None:
    """Same flow on the real repository; a new app instance stands in for a restart."""
    container = _container(settings, repository=storage.repository)
    sent: dict[str, Any] = {}
    async for c in _client(container):
        chat_id = await _new_chat(c)
        sent = (await c.post(f"/api/chats/{chat_id}/messages", json={"content": "laptops"})).json()
    async for c in _client(_container(settings, repository=storage.repository)):
        loaded = (await c.get(f"/api/chats/{chat_id}")).json()
        assert loaded["messages"] == [sent["user_message"], sent["assistant_message"]]
        assert loaded["messages"][1]["groups"][0]["products"]
        assert [x["id"] for x in (await c.get("/api/chats")).json()["chats"]] == [chat_id]


# ---------- errors ----------
async def test_unknown_chat_is_404(client: httpx.AsyncClient) -> None:
    _assert_error(await client.get(f"/api/chats/{UNKNOWN_ID}"), 404, "chat_not_found")
    _assert_error(
        await client.post(f"/api/chats/{UNKNOWN_ID}/messages", json={"content": "hi"}),
        404,
        "chat_not_found",
    )


@pytest.mark.parametrize(
    "body",
    [{"content": "   "}, {"content": ""}, {"content": "x" * 2001}, {}, {"content": 5}],
    ids=["whitespace", "empty", "too-long", "missing", "wrong-type"],
)
async def test_invalid_body_is_422(client: httpx.AsyncClient, body: dict[str, Any]) -> None:
    chat_id = await _new_chat(client)
    _assert_error(
        await client.post(f"/api/chats/{chat_id}/messages", json=body), 422, "validation_error"
    )
    assert (await client.get(f"/api/chats/{chat_id}")).json()["messages"] == []


async def test_invalid_retry_is_422(client: httpx.AsyncClient) -> None:
    chat_id = await _new_chat(client)
    response = await client.post(
        f"/api/chats/{chat_id}/messages", json={"content": "hi", "retry_of_message_id": "nope"}
    )
    _assert_error(response, 422, "validation_error")


@pytest.mark.parametrize(
    ("error", "status"),
    [(LlmRateLimited(), 429), (LlmUnavailable(), 503), (CatalogUnavailable(), 503)],
    ids=["rate_limited", "llm_unavailable", "catalog_unavailable"],
)
async def test_agent_errors_map_to_status_and_leave_a_retryable_reply(
    settings: Settings, error: AppError, status: int
) -> None:
    async for c in _client(_container(settings, agent=FailingShoppingAgent(error))):
        chat_id = await _new_chat(c)
        body = _assert_error(
            await c.post(f"/api/chats/{chat_id}/messages", json={"content": "headphones"}),
            status,
            error.code,
        )
        assert body["message"] == error.message
        # After a refresh the failed reply is there, so the UI can offer a retry.
        messages = (await c.get(f"/api/chats/{chat_id}")).json()["messages"]
        assert [(m["role"], m["status"]) for m in messages] == [
            ("user", "completed"),
            ("assistant", "failed"),
        ]
        assert messages[1]["error_code"] == error.code


async def test_retry_after_rate_limit_succeeds(settings: Settings) -> None:
    repo = InMemoryChatRepository()
    async for c in _client(
        _container(settings, repository=repo, agent=FailingShoppingAgent(LlmRateLimited()))
    ):
        chat_id = await _new_chat(c)
        await c.post(f"/api/chats/{chat_id}/messages", json={"content": "headphones"})
        user_id = (await c.get(f"/api/chats/{chat_id}")).json()["messages"][0]["id"]
    async for c in _client(_container(settings, repository=repo)):
        response = await c.post(
            f"/api/chats/{chat_id}/messages",
            json={"content": "headphones", "retry_of_message_id": user_id},
        )
        assert response.status_code == 200, response.text
        assert response.json()["user_message"]["id"] == user_id
        assert response.json()["assistant_message"]["status"] == "completed"
        assert len((await c.get(f"/api/chats/{chat_id}")).json()["messages"]) == 2


class BrokenRepository(InMemoryChatRepository):
    """Every write raises `write_error`; reads raise `read_error` when given."""

    def __init__(self, write_error: AppError, read_error: AppError | None = None) -> None:
        super().__init__()
        self._write_error = write_error
        self._read_error = read_error
        self.writes_enabled = True

    async def create_chat(self, title: str) -> ChatSummary:
        if not self.writes_enabled:
            raise self._write_error
        return await super().create_chat(title)

    async def add_exchange(self, chat_id: str, user_content: str) -> Any:
        raise self._write_error

    async def list_chats(self) -> list[ChatSummary]:
        if self._read_error is not None:
            raise self._read_error
        return await super().list_chats()

    async def get_chat(self, chat_id: str) -> Any:
        if self._read_error is not None:
            raise self._read_error
        return await super().get_chat(chat_id)


async def test_storage_full_is_507(settings: Settings) -> None:
    repo = BrokenRepository(StorageFull())
    async for c in _client(_container(settings, repository=repo)):
        chat_id = await _new_chat(c)
        _assert_error(
            await c.post(f"/api/chats/{chat_id}/messages", json={"content": "hi"}),
            507,
            "storage_full",
        )
        repo.writes_enabled = False
        _assert_error(await c.post("/api/chats"), 507, "storage_full")


async def test_storage_unavailable_is_503(settings: Settings) -> None:
    repo = BrokenRepository(StorageUnavailable(), read_error=StorageUnavailable())
    repo.writes_enabled = False
    async for c in _client(_container(settings, repository=repo)):
        _assert_error(await c.post("/api/chats"), 503, "storage_unavailable")
        _assert_error(await c.get("/api/chats"), 503, "storage_unavailable")
        _assert_error(await c.get(f"/api/chats/{UNKNOWN_ID}"), 503, "storage_unavailable")
        _assert_error(
            await c.post(f"/api/chats/{UNKNOWN_ID}/messages", json={"content": "hi"}),
            503,
            "storage_unavailable",
        )


# ---------- storage fills up while the reply is being made ----------
class FullOnSaveRepository(InMemoryChatRepository):
    """While `full`, saving the reply raises `StorageFull`: the `completed` save always, and
    the `failed` save too when `failed_save_fails`."""

    def __init__(self, *, failed_save_fails: bool) -> None:
        super().__init__()
        self.full = True
        self._failing = {"completed", "failed"} if failed_save_fails else {"completed"}

    async def update_message(self, message_id: str, **kwargs: Any) -> Any:
        if self.full and kwargs.get("status") in self._failing:
            raise StorageFull()
        return await super().update_message(message_id, **kwargs)


@pytest.mark.parametrize(
    ("failed_save_fails", "expected_code"),
    [(False, "storage_full"), (True, "interrupted")],
    ids=["failed-saved", "failed-not-saved"],
)
async def test_storage_full_while_saving_the_reply_then_refresh_then_retry(
    settings: Settings, failed_save_fails: bool, expected_code: str
) -> None:
    """The client gets 507; a refresh shows the reply failed (never stuck pending), so it
    can be retried; once storage works again the retry succeeds."""
    repo = FullOnSaveRepository(failed_save_fails=failed_save_fails)
    async for c in _client(_container(settings, repository=repo)):
        chat_id = await _new_chat(c)
        _assert_error(
            await c.post(f"/api/chats/{chat_id}/messages", json={"content": "headphones"}),
            507,
            "storage_full",
        )

        messages = (await c.get(f"/api/chats/{chat_id}")).json()["messages"]
        assert [(m["role"], m["status"], m["error_code"]) for m in messages] == [
            ("user", "completed", None),
            ("assistant", "failed", expected_code),
        ]

        repo.full = False
        response = await c.post(
            f"/api/chats/{chat_id}/messages",
            json={"content": "headphones", "retry_of_message_id": messages[0]["id"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["assistant_message"]["id"] == messages[1]["id"]
        assert response.json()["assistant_message"]["status"] == "completed"
        loaded = (await c.get(f"/api/chats/{chat_id}")).json()["messages"]
        assert [(m["status"], m["error_code"]) for m in loaded] == [
            ("completed", None),
            ("completed", None),
        ]


async def test_stuck_pending_reply_reads_as_interrupted_and_retries_on_sqlite(
    settings: Settings, storage: StorageInitResult
) -> None:
    """A pending reply that no request is working on (e.g. its final save failed)."""
    repo = storage.repository
    chat = await repo.create_chat("headphones")
    user, _ = await repo.add_exchange(chat.id, "headphones")
    async for c in _client(_container(settings, repository=repo)):
        messages = (await c.get(f"/api/chats/{chat.id}")).json()["messages"]
        assert (messages[1]["status"], messages[1]["error_code"]) == ("failed", "interrupted")
        stored = (await repo.get_chat(chat.id)).messages[1]
        assert (stored.status, stored.error_code) == ("failed", "interrupted")

        response = await c.post(
            f"/api/chats/{chat.id}/messages",
            json={"content": "headphones", "retry_of_message_id": user.id},
        )
        assert response.status_code == 200, response.text
        assert response.json()["assistant_message"]["status"] == "completed"


# ---------- one reply in progress per chat, across requests ----------
async def _post(client: httpx.AsyncClient, chat_id: str, content: str) -> httpx.Response:
    return await client.post(f"/api/chats/{chat_id}/messages", json={"content": content})


async def test_two_requests_to_one_chat_run_one_after_the_other(
    settings: Settings, storage: StorageInitResult
) -> None:
    """Every request gets the app's one `ChatService`, so the second send waits for the
    first, and its history includes the first reply."""
    agent = GatedAgent()
    async for c in _client(_container(settings, repository=storage.repository, agent=agent)):
        chat_id = await _new_chat(c)
        first = asyncio.create_task(_post(c, chat_id, "first"))
        await agent.wait_started("first")
        second = asyncio.create_task(_post(c, chat_id, "second"))
        await asyncio.sleep(0.3)  # ample time for an unblocked send to reach the agent
        assert not agent.started("second")

        # While the first reply is being made, a refresh shows it pending, and nothing else.
        loaded = (await c.get(f"/api/chats/{chat_id}")).json()["messages"]
        assert [(m["content"], m["status"]) for m in loaded] == [
            ("first", "completed"),
            ("", "pending"),
        ]

        agent.release("first")
        assert (await within(first)).status_code == 200
        await agent.wait_started("second")
        assert [m.content for m in agent.calls[1][0]] == ["first", "answer to first"]
        agent.release("second")
        assert (await within(second)).status_code == 200

        loaded = (await c.get(f"/api/chats/{chat_id}")).json()["messages"]
        assert [(m["role"], m["content"], m["status"]) for m in loaded] == [
            ("user", "first", "completed"),
            ("assistant", "answer to first", "completed"),
            ("user", "second", "completed"),
            ("assistant", "answer to second", "completed"),
        ]


async def test_requests_to_different_chats_do_not_wait_for_each_other(
    settings: Settings, storage: StorageInitResult
) -> None:
    agent = GatedAgent()
    async for c in _client(_container(settings, repository=storage.repository, agent=agent)):
        busy, other = await _new_chat(c), await _new_chat(c)
        blocked = asyncio.create_task(_post(c, busy, "slow"))
        await agent.wait_started("slow")
        agent.release("fast")
        response = await within(_post(c, other, "fast"))
        assert response.status_code == 200
        assert not blocked.done()
        agent.release("slow")
        assert (await within(blocked)).status_code == 200


# ---------- an agent bug ----------
class BuggyAgent:
    async def respond(self, *, history: list[MessageOut], user_text: str) -> AgentReply:
        raise RuntimeError("bug in the agent")


async def test_agent_bug_is_500_logged_once_and_leaves_a_retryable_reply(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    async for c in _client(_container(settings, agent=BuggyAgent())):
        chat_id = await _new_chat(c)
        with caplog.at_level(logging.DEBUG):
            _assert_error(await _post(c, chat_id, "hi"), 500, "internal_error")

        traced = [r for r in caplog.records if r.exc_info is not None]
        assert len(traced) == 1
        assert "bug in the agent" in str(traced[0].exc_info[1])  # type: ignore[index]
        messages = (await c.get(f"/api/chats/{chat_id}")).json()["messages"]
        assert (messages[1]["status"], messages[1]["error_code"]) == ("failed", "internal_error")


# ---------- routes ----------
async def test_unknown_routes_are_not_found_and_unknown_chats_stay_chat_not_found(
    client: httpx.AsyncClient,
) -> None:
    _assert_error(await client.get("/api/nothing-here"), 404, "not_found")
    chat_id = await _new_chat(client)
    wrong_method = await client.get(f"/api/chats/{chat_id}/messages")
    _assert_error(wrong_method, 405, "not_found")
    assert "POST" in wrong_method.headers["allow"]
    _assert_error(await client.delete(f"/api/chats/{chat_id}"), 405, "not_found")
    _assert_error(await client.get(f"/api/chats/{UNKNOWN_ID}"), 404, "chat_not_found")
