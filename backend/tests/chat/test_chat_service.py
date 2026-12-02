"""`ChatService` with `InMemoryChatRepository` and the fake agents."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.config import Settings
from app.contracts.errors import (
    AppError,
    CatalogUnavailable,
    ChatNotFound,
    InvalidRequest,
    LlmRateLimited,
    LlmUnavailable,
    StorageFull,
    StorageUnavailable,
)
from app.contracts.schemas import AgentReply, MessageOut, SendMessageRequest
from app.services.chat_service import ChatService, make_title
from app.testing.fakes import (
    FailingShoppingAgent,
    FakeCatalog,
    FakeShoppingAgent,
    InMemoryChatRepository,
)
from tests.chat.conftest import make_settings
from tests.chat.helpers import (
    GatedAgent,
    GatedExchangeRepository,
    GatedReadRepository,
    within,
)
from tests.chat.helpers import spin as _spin


class RecordingAgent:
    """Records what it was given; answers with a fixed text."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[MessageOut], str]] = []

    async def respond(self, *, history: list[MessageOut], user_text: str) -> AgentReply:
        self.calls.append(([m.model_copy(deep=True) for m in history], user_text))
        return AgentReply(content=f"answer to {user_text}")


class FlakyAgent:
    """Raises the given error on the first call, then delegates to another agent."""

    def __init__(self, error: Exception, then: FakeShoppingAgent | RecordingAgent) -> None:
        self._error: Exception | None = error
        self._then = then

    async def respond(self, *, history: list[MessageOut], user_text: str) -> AgentReply:
        if self._error is not None:
            error, self._error = self._error, None
            raise error
        return await self._then.respond(history=history, user_text=user_text)


@pytest.fixture
def repo() -> InMemoryChatRepository:
    return InMemoryChatRepository()


def _service(repo: InMemoryChatRepository, agent: object, settings: Settings) -> ChatService:
    return ChatService(repo, agent, settings)  # type: ignore[arg-type]


def _send(content: str, retry_of: str | None = None) -> SendMessageRequest:
    return SendMessageRequest(content=content, retry_of_message_id=retry_of)


# ---------- basics ----------
async def test_create_and_list(repo: InMemoryChatRepository, settings: Settings) -> None:
    service = _service(repo, RecordingAgent(), settings)
    chat = await service.create_chat()
    assert chat.title == "New chat"
    listed = await service.list_chats(None)
    assert [c.id for c in listed.chats] == [chat.id]
    assert listed.storage_notice is None


async def test_send_to_unknown_chat_raises_and_saves_nothing(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, RecordingAgent(), settings)
    with pytest.raises(ChatNotFound):
        await service.send_message("00000000-0000-4000-8000-000000000000", _send("hi"))
    assert await repo.list_chats() == []


async def test_success_saves_both_messages_with_groups(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, FakeShoppingAgent(FakeCatalog()), settings)
    chat = await service.create_chat()
    response = await service.send_message(chat.id, _send("headphones"))

    user, assistant = response.user_message, response.assistant_message
    assert (user.role, user.content, user.status) == ("user", "headphones", "completed")
    assert assistant.role == "assistant"
    assert assistant.status == "completed"
    assert assistant.error_code is None
    assert assistant.groups and assistant.groups[0].label == "headphones"
    assert any(p.title == "Apple AirPods Max Silver" for p in assistant.groups[0].products)

    stored = (await repo.get_chat(chat.id)).messages
    assert [m.model_dump() for m in stored] == [user.model_dump(), assistant.model_dump()]


async def test_text_only_reply_has_no_groups(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, FakeShoppingAgent(FakeCatalog()), settings)
    chat = await service.create_chat()
    response = await service.send_message(chat.id, _send("a flight to Tokyo"))
    assert response.assistant_message.status == "completed"
    assert response.assistant_message.groups == []
    assert "flight" in response.assistant_message.content


# ---------- title ----------
async def test_title_is_set_from_first_message_only(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, RecordingAgent(), settings)
    chat = await service.create_chat()
    await service.send_message(chat.id, _send("Laptops under $1,000"))
    await service.send_message(chat.id, _send("and phones too"))
    assert (await repo.get_chat(chat.id)).title == "Laptops under $1,000"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("short", "short"),
        ("x" * 60, "x" * 60),
        ("word " * 11 + "end", "word word word word word word word word word word word end"),
        ("a" * 55 + " bbbbbbbbbb", "a" * 55 + "…"),
        ("a" * 60 + " tail", "a" * 60 + "…"),
        ("y" * 70, "y" * 60 + "…"),
        ("  multi\nline\ttext  ", "multi line text"),
    ],
    ids=["short", "exact-60", "fits", "cut-at-word", "cut-at-space", "one-long-word", "spaces"],
)
def test_make_title(text: str, expected: str) -> None:
    assert make_title(text) == expected


def test_make_title_never_exceeds_limit_plus_ellipsis() -> None:
    title = make_title("best wireless noise cancelling headphones for long flights and work")
    assert title.endswith("…")
    assert len(title) <= 61
    assert not title[:-1].endswith(" ")
    assert "best wireless noise cancelling headphones for long flights".startswith(title[:-1])


# ---------- history ----------
async def test_history_excludes_failed_and_pending_and_the_current_message(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    chat = await repo.create_chat("x")
    await repo.add_message(chat.id, role="user", content="u1", status="completed")
    await repo.add_message(chat.id, role="assistant", content="a1", status="completed")
    await repo.add_message(chat.id, role="user", content="u2", status="completed")
    await repo.add_message(
        chat.id, role="assistant", content="", status="failed", error_code="rate_limited"
    )
    await repo.add_message(chat.id, role="assistant", content="", status="pending")

    agent = RecordingAgent()
    await _service(repo, agent, settings).send_message(chat.id, _send("u3"))
    history, user_text = agent.calls[0]
    assert user_text == "u3"
    assert [m.content for m in history] == ["u1", "a1", "u2"]
    assert all(m.status == "completed" for m in history)


async def test_history_is_bounded_to_the_latest_messages(
    repo: InMemoryChatRepository, tmp_path: Path
) -> None:
    settings = make_settings(tmp_path, history_max_messages=3)
    chat = await repo.create_chat("x")
    for i in range(6):
        await repo.add_message(
            chat.id, role="user" if i % 2 == 0 else "assistant", content=f"m{i}", status="completed"
        )
    agent = RecordingAgent()
    await _service(repo, agent, settings).send_message(chat.id, _send("next"))
    assert [m.content for m in agent.calls[0][0]] == ["m3", "m4", "m5"]


# ---------- agent errors ----------
@pytest.mark.parametrize(
    "error",
    [LlmRateLimited(), LlmUnavailable(), CatalogUnavailable()],
    ids=["rate_limited", "llm_unavailable", "catalog_unavailable"],
)
async def test_agent_error_marks_reply_failed_and_reraises(
    repo: InMemoryChatRepository, settings: Settings, error: AppError
) -> None:
    service = _service(repo, FailingShoppingAgent(error), settings)
    chat = await service.create_chat()
    with pytest.raises(type(error)):
        await service.send_message(chat.id, _send("headphones"))

    messages = (await repo.get_chat(chat.id)).messages
    assert [(m.role, m.status) for m in messages] == [
        ("user", "completed"),
        ("assistant", "failed"),
    ]
    assert messages[1].error_code == error.code
    assert messages[1].groups == []


async def test_unexpected_agent_bug_marks_reply_failed(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, FlakyAgent(RuntimeError("bug"), RecordingAgent()), settings)
    chat = await service.create_chat()
    with pytest.raises(RuntimeError):
        await service.send_message(chat.id, _send("hi"))
    reply = (await repo.get_chat(chat.id)).messages[1]
    assert (reply.status, reply.error_code) == ("failed", "internal_error")


# ---------- retry ----------
async def test_valid_retry_reuses_both_messages_and_succeeds(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    inner = RecordingAgent()
    service = _service(repo, FlakyAgent(LlmRateLimited(), inner), settings)
    chat = await service.create_chat()
    await repo.add_message(chat.id, role="user", content="earlier", status="completed")
    await repo.add_message(chat.id, role="assistant", content="earlier reply", status="completed")

    with pytest.raises(LlmRateLimited):
        await service.send_message(chat.id, _send("headphones"))
    failed = (await repo.get_chat(chat.id)).messages
    user_id, reply_id = failed[-2].id, failed[-1].id

    response = await service.send_message(chat.id, _send("headphones", retry_of=user_id))
    assert response.user_message.id == user_id
    assert response.assistant_message.id == reply_id
    assert response.assistant_message.status == "completed"
    assert response.assistant_message.error_code is None
    assert response.assistant_message.content == "answer to headphones"

    messages = (await repo.get_chat(chat.id)).messages
    assert len(messages) == 4  # nothing duplicated
    assert [m.status for m in messages] == ["completed"] * 4
    # The retry sees the same history as the first attempt: only messages before it.
    assert [m.content for m in inner.calls[0][0]] == ["earlier", "earlier reply"]


async def test_retry_that_fails_again_stays_retryable(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, FailingShoppingAgent(LlmUnavailable()), settings)
    chat = await service.create_chat()
    with pytest.raises(LlmUnavailable):
        await service.send_message(chat.id, _send("hi"))
    user_id = (await repo.get_chat(chat.id)).messages[0].id
    with pytest.raises(LlmUnavailable):
        await service.send_message(chat.id, _send("hi", retry_of=user_id))
    messages = (await repo.get_chat(chat.id)).messages
    assert len(messages) == 2
    assert (messages[1].status, messages[1].error_code) == ("failed", "llm_unavailable")


async def _chat_with_failed_reply(
    repo: InMemoryChatRepository, settings: Settings
) -> tuple[str, str]:
    service = _service(repo, FailingShoppingAgent(LlmRateLimited()), settings)
    chat = await service.create_chat()
    with pytest.raises(LlmRateLimited):
        await service.send_message(chat.id, _send("headphones"))
    return chat.id, (await repo.get_chat(chat.id)).messages[0].id


async def test_retry_with_different_text_is_invalid(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    chat_id, user_id = await _chat_with_failed_reply(repo, settings)
    service = _service(repo, RecordingAgent(), settings)
    with pytest.raises(InvalidRequest):
        await service.send_message(chat_id, _send("something else", retry_of=user_id))


async def test_retry_of_unknown_or_not_last_message_is_invalid(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    chat_id, first_user_id = await _chat_with_failed_reply(repo, settings)
    service = _service(repo, RecordingAgent(), settings)
    with pytest.raises(InvalidRequest):
        await service.send_message(chat_id, _send("headphones", retry_of="unknown-id"))
    # A newer message makes the first one "not last".
    await service.send_message(chat_id, _send("laptops"))
    with pytest.raises(InvalidRequest):
        await service.send_message(chat_id, _send("headphones", retry_of=first_user_id))


async def test_retry_when_reply_did_not_fail_is_invalid(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, RecordingAgent(), settings)
    chat = await service.create_chat()
    response = await service.send_message(chat.id, _send("hi"))
    with pytest.raises(InvalidRequest):
        await service.send_message(chat.id, _send("hi", retry_of=response.user_message.id))


async def test_retry_of_a_stuck_pending_reply_is_allowed(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    """A `pending` reply that no send is working on can never finish, so it can be retried."""
    chat = await repo.create_chat("x")
    user = await repo.add_message(chat.id, role="user", content="hi", status="completed")
    stuck = await repo.add_message(chat.id, role="assistant", content="", status="pending")
    service = _service(repo, RecordingAgent(), settings)

    response = await service.send_message(chat.id, _send("hi", retry_of=user.id))

    assert (response.user_message.id, response.assistant_message.id) == (user.id, stuck.id)
    assert response.assistant_message.status == "completed"
    messages = (await repo.get_chat(chat.id)).messages
    assert [(m.id, m.status) for m in messages] == [(user.id, "completed"), (stuck.id, "completed")]


async def test_retry_when_reply_is_in_progress_waits_then_is_invalid(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    """A retry sent while the reply is still being made waits for it; by then the reply has
    completed, so there is nothing to retry."""
    agent = GatedAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()
    first = asyncio.create_task(service.send_message(chat.id, _send("hi")))
    await agent.wait_started("hi")
    user_id = (await repo.get_chat(chat.id)).messages[0].id

    retry = asyncio.create_task(service.send_message(chat.id, _send("hi", retry_of=user_id)))
    await _spin()
    assert not retry.done()  # waits for the running send
    agent.release("hi")
    await within(first)
    with pytest.raises(InvalidRequest):
        await within(retry)
    assert len(agent.calls) == 1


async def test_retry_in_empty_chat_is_invalid(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, RecordingAgent(), settings)
    chat = await service.create_chat()
    with pytest.raises(InvalidRequest):
        await service.send_message(chat.id, _send("hi", retry_of="x"))
    assert (await repo.get_chat(chat.id)).messages == []


async def test_invalid_retry_saves_nothing(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    chat_id, user_id = await _chat_with_failed_reply(repo, settings)
    before = (await repo.get_chat(chat_id)).model_dump()
    with pytest.raises(InvalidRequest):
        await _service(repo, RecordingAgent(), settings).send_message(
            chat_id, _send("different", retry_of=user_id)
        )
    assert (await repo.get_chat(chat_id)).model_dump() == before


# ---------- storage errors ----------
class FlakyStorageRepository(InMemoryChatRepository):
    """Raises a storage error from chosen writes while `broken` is True:
    - `fail_exchange`: `add_exchange`;
    - `fail_rename`: `rename_chat`;
    - `fail_updates`: `update_message` calls whose `status` is in this set."""

    def __init__(
        self,
        error: StorageFull | StorageUnavailable | None = None,
        *,
        fail_exchange: bool = False,
        fail_rename: bool = False,
        fail_updates: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__()
        self.error = error or StorageFull()
        self.broken = True
        self._fail_exchange = fail_exchange
        self._fail_rename = fail_rename
        self._fail_updates = fail_updates

    async def add_exchange(self, chat_id: str, user_content: str) -> tuple[MessageOut, MessageOut]:
        if self.broken and self._fail_exchange:
            raise self.error
        return await super().add_exchange(chat_id, user_content)

    async def rename_chat(self, chat_id: str, title: str) -> None:
        if self.broken and self._fail_rename:
            raise self.error
        await super().rename_chat(chat_id, title)

    async def update_message(self, message_id: str, **kwargs: Any) -> MessageOut:
        if self.broken and kwargs.get("status") in self._fail_updates:
            raise self.error
        return await super().update_message(message_id, **kwargs)

    async def stored(self, chat_id: str) -> list[tuple[str, str, str | None]]:
        """(role, status, error_code) of every message as stored, without the service."""
        return [(m.role, m.status, m.error_code) for m in (await self.get_chat(chat_id)).messages]


async def test_storage_error_saving_the_exchange_saves_nothing_and_skips_the_agent(
    settings: Settings,
) -> None:
    repo = FlakyStorageRepository(fail_exchange=True)
    agent = RecordingAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()
    with pytest.raises(StorageFull):
        await service.send_message(chat.id, _send("hi"))
    assert agent.calls == []
    assert await repo.stored(chat.id) == []


@pytest.mark.parametrize(
    "error", [StorageFull(), StorageUnavailable()], ids=["storage_full", "storage_unavailable"]
)
async def test_storage_error_saving_the_completed_reply_saves_it_as_failed(
    settings: Settings, error: StorageFull | StorageUnavailable
) -> None:
    repo = FlakyStorageRepository(error, fail_updates=frozenset({"completed"}))
    service = _service(repo, RecordingAgent(), settings)
    chat = await service.create_chat()

    with pytest.raises(type(error)):
        await service.send_message(chat.id, _send("hi"))

    expected = [("user", "completed", None), ("assistant", "failed", error.code)]
    assert await repo.stored(chat.id) == expected
    reply = (await within(service.get_chat(chat.id))).messages[1]
    assert (reply.status, reply.error_code) == ("failed", error.code)


async def test_when_saving_failed_also_fails_the_reply_reads_as_interrupted(
    settings: Settings,
) -> None:
    """Both writes fail, so the reply stays `pending` in storage. It is no longer in
    progress, so reads show it as failed (even while saving that still fails), and it can be
    retried once storage works again."""
    repo = FlakyStorageRepository(fail_updates=frozenset({"completed", "failed"}))
    agent = RecordingAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()

    with pytest.raises(StorageFull):
        await service.send_message(chat.id, _send("hi"))
    assert await repo.stored(chat.id) == [
        ("user", "completed", None),
        ("assistant", "pending", None),
    ]

    # Storage still full: the read can't save the change, but still shows the reply failed.
    reply = (await within(service.get_chat(chat.id))).messages[1]
    assert (reply.status, reply.error_code) == ("failed", "interrupted")
    assert (await repo.stored(chat.id))[1] == ("assistant", "pending", None)

    # Storage works again: the next read saves it, and a retry succeeds.
    repo.broken = False
    reply = (await within(service.get_chat(chat.id))).messages[1]
    assert (reply.status, reply.error_code) == ("failed", "interrupted")
    assert (await repo.stored(chat.id))[1] == ("assistant", "failed", "interrupted")
    user_id = (await repo.get_chat(chat.id)).messages[0].id
    response = await service.send_message(chat.id, _send("hi", retry_of=user_id))
    assert response.assistant_message.status == "completed"
    assert len(agent.calls) == 2


async def test_agent_error_then_storage_error_sends_the_storage_error(settings: Settings) -> None:
    repo = FlakyStorageRepository(fail_updates=frozenset({"failed"}))
    service = _service(repo, FailingShoppingAgent(LlmRateLimited()), settings)
    chat = await service.create_chat()
    with pytest.raises(StorageFull) as raised:
        await service.send_message(chat.id, _send("hi"))
    assert isinstance(raised.value.__context__, LlmRateLimited)
    reply = (await within(service.get_chat(chat.id))).messages[1]
    assert (reply.status, reply.error_code) == ("failed", "interrupted")


async def test_storage_error_renaming_the_chat_saves_the_reply_as_failed(
    settings: Settings,
) -> None:
    repo = FlakyStorageRepository(StorageUnavailable(), fail_rename=True)
    agent = RecordingAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()
    with pytest.raises(StorageUnavailable):
        await service.send_message(chat.id, _send("hi"))
    assert agent.calls == []
    expected = [("user", "completed", None), ("assistant", "failed", "storage_unavailable")]
    assert await repo.stored(chat.id) == expected


# ---------- a pending reply that isn't running reads as interrupted ----------
async def test_pending_reply_not_in_progress_reads_as_interrupted_and_is_saved(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    chat = await repo.create_chat("x")
    user = await repo.add_message(chat.id, role="user", content="hi", status="completed")
    stuck = await repo.add_message(chat.id, role="assistant", content="", status="pending")
    service = _service(repo, RecordingAgent(), settings)

    messages = (await within(service.get_chat(chat.id))).messages

    assert [(m.id, m.status, m.error_code) for m in messages] == [
        (user.id, "completed", None),
        (stuck.id, "failed", "interrupted"),
    ]
    stored = (await repo.get_chat(chat.id)).messages[1]
    assert (stored.status, stored.error_code) == ("failed", "interrupted")


async def test_reply_in_progress_reads_as_pending(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    agent = GatedAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()
    send = asyncio.create_task(service.send_message(chat.id, _send("hi")))
    await agent.wait_started("hi")

    reply = (await within(service.get_chat(chat.id))).messages[1]
    assert (reply.status, reply.error_code) == ("pending", None)

    agent.release("hi")
    await within(send)
    reply = (await within(service.get_chat(chat.id))).messages[1]
    assert (reply.status, reply.content) == ("completed", "answer to hi")


async def test_read_while_a_send_is_starting_leaves_its_reply_alone(settings: Settings) -> None:
    """The pending reply is saved before the service marks it in progress. A read landing in
    that gap must not settle it as interrupted."""
    repo = GatedExchangeRepository()
    agent = RecordingAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()
    send = asyncio.create_task(service.send_message(chat.id, _send("hi")))
    await within(repo.exchange_saved.wait())  # saved, not yet marked in progress

    reply = (await within(service.get_chat(chat.id))).messages[1]
    assert (reply.status, reply.error_code) == ("pending", None)

    repo.release_exchange.set()
    await within(send)
    stored = (await repo.get_chat(chat.id)).messages[1]
    assert (stored.status, stored.content) == ("completed", "answer to hi")


async def test_read_that_started_before_the_reply_completed_does_not_overwrite_it(
    settings: Settings,
) -> None:
    """A read sees the reply `pending`; the send completes before the read goes on. The read
    must not then save the (finished) reply as interrupted."""
    repo = GatedReadRepository()
    agent = GatedAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()
    send = asyncio.create_task(service.send_message(chat.id, _send("hi")))
    await agent.wait_started("hi")

    repo.hold_next_read()
    read = asyncio.create_task(service.get_chat(chat.id))
    await within(repo.read_done.wait())  # the read saw `pending`, and is held
    agent.release("hi")
    await within(send)  # the reply is completed and no longer in progress
    repo.release_read.set()

    reply = (await within(read)).messages[1]
    assert reply.status == "completed"
    stored = (await repo.get_chat(chat.id)).messages[1]
    assert (stored.status, stored.content) == ("completed", "answer to hi")


async def test_cancelled_send_releases_the_chat_and_its_reply_reads_as_interrupted(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    agent = GatedAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()
    send = asyncio.create_task(service.send_message(chat.id, _send("first")))
    await agent.wait_started("first")

    send.cancel()
    with pytest.raises(asyncio.CancelledError):
        await within(send)

    reply = (await within(service.get_chat(chat.id))).messages[1]
    assert (reply.status, reply.error_code) == ("failed", "interrupted")
    # The chat's lock was released: the next send runs.
    agent.release("second")
    response = await within(service.send_message(chat.id, _send("second")))
    assert response.assistant_message.status == "completed"


# ---------- one reply in progress per chat ----------
async def test_second_send_to_the_same_chat_waits_and_sees_the_first_reply(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    agent = GatedAgent()
    service = _service(repo, agent, settings)
    chat = await service.create_chat()

    first = asyncio.create_task(service.send_message(chat.id, _send("first")))
    await agent.wait_started("first")
    second = asyncio.create_task(service.send_message(chat.id, _send("second")))
    await _spin()

    # The second send waits before saving anything.
    assert not second.done()
    assert [text for _, text in agent.calls] == ["first"]
    assert [m.content for m in (await repo.get_chat(chat.id)).messages] == ["first", ""]

    agent.release("first")
    first_response = await within(first)
    await agent.wait_started("second")
    history, _ = agent.calls[1]
    assert [(m.id, m.content) for m in history] == [
        (first_response.user_message.id, "first"),
        (first_response.assistant_message.id, "answer to first"),
    ]

    agent.release("second")
    await within(second)
    messages = (await repo.get_chat(chat.id)).messages
    assert [(m.role, m.content, m.status) for m in messages] == [
        ("user", "first", "completed"),
        ("assistant", "answer to first", "completed"),
        ("user", "second", "completed"),
        ("assistant", "answer to second", "completed"),
    ]


async def test_sends_to_different_chats_do_not_wait_for_each_other(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    agent = GatedAgent()
    service = _service(repo, agent, settings)
    busy = await service.create_chat()
    other = await service.create_chat()

    blocked = asyncio.create_task(service.send_message(busy.id, _send("slow")))
    await agent.wait_started("slow")
    agent.release("fast")
    response = await within(service.send_message(other.id, _send("fast")))

    assert response.assistant_message.content == "answer to fast"
    assert not blocked.done()
    agent.release("slow")
    await within(blocked)


async def test_a_failed_send_releases_the_chat(
    repo: InMemoryChatRepository, settings: Settings
) -> None:
    service = _service(repo, FlakyAgent(LlmUnavailable(), RecordingAgent()), settings)
    chat = await service.create_chat()
    with pytest.raises(LlmUnavailable):
        await service.send_message(chat.id, _send("first"))
    response = await within(service.send_message(chat.id, _send("second")))
    assert response.assistant_message.status == "completed"
