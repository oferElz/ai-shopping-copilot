"""The reply lifecycle through the whole app: HTTP, `ChatService`, real SQLite,
the real tool loop and recorded DummyJSON data. Only the model is scripted.

- The disk fills up while a reply is being made. The reply must end up `failed` and
  retryable, never stuck on "Searching…".
- Two sends to one chat at the same time. The second waits, and its history holds the
  first reply.
"""

import asyncio
from collections.abc import Callable

import httpx
import respx

from app.config import Settings
from app.contracts.schemas import LlmMessage, LlmResponse, ToolSpec
from app.testing.fakes import ScriptedLlmClient
from tests.agent.helpers import search, show, text, with_declaration
from tests.integration.conftest import (
    SimulatedFullDisk,
    get_chat,
    new_chat,
    running_app,
    send,
    titles,
)

NINE_PHONES_SCRIPT = [
    search(category="smartphones", max_price=300),
    show("Here are the smartphones under $300.", ("Smartphones under $300", "s1")),
]


class BeforeCall:
    """Runs `action` just before the model call number `n` (1-based), then plays the script."""

    def __init__(self, script: ScriptedLlmClient, n: int, action: Callable[[], None]) -> None:
        self.script = script
        self._n = n
        self._action = action
        self._count = 0

    async def generate(
        self, *, system: str, messages: list[LlmMessage], tools: list[ToolSpec]
    ) -> LlmResponse:
        self._count += 1
        if self._count == self._n:
            self._action()
        return await self.script.generate(system=system, messages=messages, tools=tools)


# ---------- the disk fills up while the reply is being made ----------
async def test_disk_full_while_replying_gives_507_a_failed_reply_and_a_working_retry(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    disk = SimulatedFullDisk()

    def fill_disk() -> None:
        disk.full = True

    # The disk fills up while the model works, just before its final `show_results` call.
    llm = BeforeCall(
        ScriptedLlmClient(with_declaration(NINE_PHONES_SCRIPT * 2)), n=2, action=fill_disk
    )
    async with running_app(settings, llm, http, disk=disk) as client:
        chat_id = await new_chat(client)

        response = await send(client, chat_id, "smartphones under $300")

        # Saving nine cards needs new pages, so SQLite itself refuses the write.
        assert response.status_code == 507
        assert response.json()["code"] == "storage_full"

        # A refresh while the disk is still full: the reply is failed with the real reason,
        # not pending. (The small "failed" write fits in the existing pages.)
        user, reply = (await get_chat(client, chat_id))["messages"]
        assert (user["status"], user["content"]) == ("completed", "smartphones under $300")
        assert (reply["status"], reply["error_code"]) == ("failed", "storage_full")
        assert (reply["content"], reply["groups"]) == ("", [])

        # Space is back: the Retry button sends the same text with the user message's id.
        disk.full = False
        retry = await send(
            client, chat_id, "smartphones under $300", retry_of_message_id=user["id"]
        )
        assert retry.status_code == 200, retry.text
        body = retry.json()
        assert body["user_message"]["id"] == user["id"]
        assert body["assistant_message"]["id"] == reply["id"]
        assert body["assistant_message"]["status"] == "completed"
        assert body["assistant_message"]["error_code"] is None

        messages = (await get_chat(client, chat_id))["messages"]
        assert len(messages) == 2  # the same two messages, reused
        assert len(titles(messages[1]["groups"][0])) == 9


# ---------- two sends to one chat at the same time ----------
class HeldLlm:
    """A scripted model per user message. The first call for `hold` waits until `release`."""

    def __init__(self, scripts: dict[str, list[LlmResponse]], hold: str) -> None:
        self.scripts = {
            message: ScriptedLlmClient(with_declaration(s)) for message, s in scripts.items()
        }
        self.hold = hold
        self.held = asyncio.Event()
        self.release = asyncio.Event()

    async def generate(
        self, *, system: str, messages: list[LlmMessage], tools: list[ToolSpec]
    ) -> LlmResponse:
        user_text = next(m.text for m in reversed(messages) if m.role == "user")
        assert user_text is not None
        if user_text == self.hold and not self.held.is_set():
            self.held.set()
            await self.release.wait()
        return await self.scripts[user_text].generate(system=system, messages=messages, tools=tools)


async def _wait_a_little() -> None:
    """Gives a request that should be blocked time to (wrongly) run: SQLite work happens on
    worker threads, so yielding to the event loop alone is not enough."""
    await asyncio.sleep(0.3)


async def test_a_second_send_to_the_same_chat_waits_and_sees_the_first_reply(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = HeldLlm(
        {
            "headphones": [
                search(keywords=["headphones"]),
                show("Found one.", ("Headphones", "s1")),
            ],
            "any cheaper ones?": [text("Those are the only headphones in the catalog.")],
        },
        hold="headphones",
    )
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        first = asyncio.create_task(send(client, chat_id, "headphones"))
        await asyncio.wait_for(llm.held.wait(), timeout=5)

        second = asyncio.create_task(send(client, chat_id, "any cheaper ones?"))
        await _wait_a_little()

        # The second send is waiting for the chat: it saved nothing and called no model.
        assert not second.done()
        assert llm.scripts["any cheaper ones?"].calls == []
        user, reply = (await get_chat(client, chat_id))["messages"]
        assert user["content"] == "headphones"
        assert reply["status"] == "pending"  # in progress, so a read leaves it alone

        llm.release.set()
        first_response, second_response = await asyncio.wait_for(
            asyncio.gather(first, second), timeout=10
        )
        assert first_response.status_code == 200
        assert second_response.status_code == 200

        # The second reply's history holds the first reply, with the card it showed.
        [follow_up] = llm.scripts["any cheaper ones?"].calls
        roles = [m.role for m in follow_up.messages]
        assert roles == ["user", "assistant", "user"]
        assert "[shown: Headphones (no limits) → 101 ($549.99)]" in (
            follow_up.messages[1].text or ""
        )

        messages = (await get_chat(client, chat_id))["messages"]
        assert [(m["role"], m["content"], m["status"]) for m in messages] == [
            ("user", "headphones", "completed"),
            ("assistant", "Found one.", "completed"),
            ("user", "any cheaper ones?", "completed"),
            ("assistant", "Those are the only headphones in the catalog.", "completed"),
        ]


async def test_a_send_to_another_chat_does_not_wait(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = HeldLlm(
        {
            "headphones": [text("Held reply.")],
            "a flight to Tokyo": [text("I can't book flights.")],
        },
        hold="headphones",
    )
    async with running_app(settings, llm, http) as client:
        held_chat = await new_chat(client)
        other_chat = await new_chat(client)
        held = asyncio.create_task(send(client, held_chat, "headphones"))
        await asyncio.wait_for(llm.held.wait(), timeout=5)

        other = await asyncio.wait_for(send(client, other_chat, "a flight to Tokyo"), timeout=5)
        assert other.status_code == 200
        assert not held.done()

        llm.release.set()
        assert (await asyncio.wait_for(held, timeout=5)).status_code == 200
