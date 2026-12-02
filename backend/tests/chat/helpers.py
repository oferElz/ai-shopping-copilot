"""Test doubles that pause at a chosen point, so tests can line up concurrent requests."""

import asyncio
from collections import defaultdict
from collections.abc import Awaitable

from app.contracts.schemas import AgentReply, ChatDetail, MessageOut
from app.testing.fakes import InMemoryChatRepository

TIMEOUT_SECONDS = 5.0


async def within[T](awaitable: Awaitable[T]) -> T:
    """Await with a timeout, so a broken lock fails the test instead of hanging it."""
    return await asyncio.wait_for(awaitable, TIMEOUT_SECONDS)


async def spin(times: int = 20) -> None:
    """Let every other ready task run a few steps (enough for in-memory work)."""
    for _ in range(times):
        await asyncio.sleep(0)


class GatedAgent:
    """Each call records its input, then waits until `release(user_text)` and answers
    "answer to <user_text>". Releasing before the call makes it answer at once."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[MessageOut], str]] = []
        self._started: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)
        self._gates: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)

    async def respond(self, *, history: list[MessageOut], user_text: str) -> AgentReply:
        self.calls.append(([m.model_copy(deep=True) for m in history], user_text))
        self._started[user_text].set()
        await self._gates[user_text].wait()
        return AgentReply(content=f"answer to {user_text}")

    async def wait_started(self, user_text: str) -> None:
        await asyncio.wait_for(self._started[user_text].wait(), TIMEOUT_SECONDS)

    def started(self, user_text: str) -> bool:
        return self._started[user_text].is_set()

    def release(self, user_text: str) -> None:
        self._gates[user_text].set()


class GatedExchangeRepository(InMemoryChatRepository):
    """`add_exchange` saves both messages, then waits for `release_exchange` before it
    returns: the moment a reply is saved but not yet known to the service."""

    def __init__(self) -> None:
        super().__init__()
        self.exchange_saved = asyncio.Event()
        self.release_exchange = asyncio.Event()

    async def add_exchange(self, chat_id: str, user_content: str) -> tuple[MessageOut, MessageOut]:
        saved = await super().add_exchange(chat_id, user_content)
        self.exchange_saved.set()
        await self.release_exchange.wait()
        return saved


class GatedReadRepository(InMemoryChatRepository):
    """After `hold_next_read()`, the next `get_chat` reads, then waits for `release_read`
    before it returns: a slow read whose data goes stale meanwhile."""

    def __init__(self) -> None:
        super().__init__()
        self.read_done = asyncio.Event()
        self.release_read = asyncio.Event()
        self._hold = False

    def hold_next_read(self) -> None:
        self._hold = True

    async def get_chat(self, chat_id: str) -> ChatDetail:
        detail = await super().get_chat(chat_id)
        if self._hold:
            self._hold = False
            self.read_done.set()
            await self.release_read.wait()
        return detail
