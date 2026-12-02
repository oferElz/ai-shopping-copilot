"""The assignment's core flow with the real classes: user text → agent tool loop → DummyJSON
(recorded) → stored product snapshot → the same cards after a refresh and after a restart.

The model is scripted (no network, no quota). Everything else is the production code.
"""

import asyncio

import httpx
import respx

from app.config import Settings
from app.contracts.errors import LlmRateLimited
from app.contracts.schemas import LlmMessage, LlmResponse, ToolSpec
from app.testing.fakes import ScriptedLlmClient
from tests.agent.helpers import call, search, show, text, with_declaration
from tests.integration.conftest import card_ids, get_chat, new_chat, running_app, send

AIRPODS_MAX = {
    "id": 101,
    "title": "Apple AirPods Max Silver",
    "price": 549.99,
    "category": "mobile-accessories",
    "brand": "Apple",
}


# ---------- Core flow ----------
async def test_headphones_under_600_stores_the_real_card_and_survives_refresh_and_restart(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = ScriptedLlmClient(
        with_declaration(
            [
                search(keywords=["headphones"], max_price=600),
                show("Here are headphones under $600.", ("Headphones under $600", "s1")),
            ]
        )
    )
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        response = await send(client, chat_id, "headphones under $600")
        assert response.status_code == 200
        reply = response.json()["assistant_message"]

        # The real DummyJSON search ran, asking for every match with only the card fields.
        assert dummyjson["search"].called
        params = dummyjson["search"].calls.last.request.url.params
        assert params["q"] == "headphones"
        assert params["limit"] == "0"
        assert "select" in params

        # The model saw the real product, with its tags, under a search id.
        tool_turn = llm.calls[1].messages[-1]
        assert tool_turn.role == "tool"
        seen = tool_turn.tool_results[0].content
        assert seen["search_id"] == "s1"
        assert (seen["total_matches"], seen["returned"], seen["truncated"]) == (1, 1, False)
        assert seen["products"][0]["id"] == 101
        assert "over-ear headphones" in seen["products"][0]["tags"]

        # The stored reply holds the real card, built from API data, not model text.
        assert reply["status"] == "completed"
        assert reply["content"] == "Here are headphones under $600."
        assert len(reply["groups"]) == 1
        group = reply["groups"][0]
        assert group["label"] == "Headphones under $600"
        # The group carries the real arguments of its search (tests and evals read them).
        assert group["filters"] == {
            "keywords": ["headphones"],
            "category": None,
            "max_price": 600,
            "min_rating": None,
            "sort_by": "relevance",
        }
        card = group["products"][0]
        assert {k: card[k] for k in AIRPODS_MAX} == AIRPODS_MAX
        assert card["thumbnail"].startswith("https://cdn.dummyjson.com/")
        assert card["description"].startswith("The Apple AirPods Max in Silver")

        # Refresh: the browser loads the chat again.
        detail = await get_chat(client, chat_id)
        assert detail["title"] == "headphones under $600"
        assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
        assert detail["messages"][1]["groups"] == reply["groups"]

    # Restart: a new app instance on the same SQLite file shows the same cards.
    async with running_app(settings, ScriptedLlmClient([]), http) as client:
        listed = (await client.get("/api/chats")).json()
        assert [c["id"] for c in listed["chats"]] == [chat_id]
        assert listed["storage_notice"] is None
        detail = await get_chat(client, chat_id)
        assert detail["messages"][1]["groups"] == reply["groups"]


async def test_follow_up_sends_the_history_with_the_shown_products(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = ScriptedLlmClient(
        with_declaration(
            [
                search(keywords=["headphones"]),
                show("Found one.", ("Headphones", "s1")),
                text("Those are the only headphones in the catalog."),
            ]
        )
    )
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        assert (await send(client, chat_id, "headphones")).status_code == 200
        response = await send(client, chat_id, "any cheaper ones?")
        assert response.status_code == 200

        follow_up = llm.calls[2].messages
        assert [m.role for m in follow_up] == ["user", "assistant", "user"]
        assert follow_up[0].text == "headphones"
        assert "[shown: Headphones (no limits) → 101 ($549.99)]" in (follow_up[1].text or "")
        assert follow_up[2].text == "any cheaper ones?"

        detail = await get_chat(client, chat_id)
        assert len(detail["messages"]) == 4
        assert detail["title"] == "headphones"  # renamed from the first message only


# ---------- Multiple requests in one message ----------
async def test_two_requests_in_one_message_store_two_groups(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = ScriptedLlmClient(
        with_declaration(
            [
                LlmResponse(
                    tool_calls=[
                        call("search_products", keywords=["headphones"]),
                        call("search_products", category="smartphones", max_price=300),
                    ]
                ),
                show(
                    "Here are both.",
                    ("Headphones", "s1"),
                    ("Smartphones under $300", "s2", [121, 122]),
                ),
            ]
        )
    )
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        response = await send(client, chat_id, "headphones and a phone under $300")
        assert response.status_code == 200
        assert dummyjson["search"].call_count == 1
        assert dummyjson["category"].call_count == 1

        detail = await get_chat(client, chat_id)
        reply = detail["messages"][1]
        assert [g["label"] for g in reply["groups"]] == ["Headphones", "Smartphones under $300"]
        assert card_ids(reply) == [[101], [121, 122]]
        phones = reply["groups"][1]["products"]
        assert all(p["category"] == "smartphones" and p["price"] <= 300 for p in phones)


async def test_ids_the_model_invents_are_never_shown(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = ScriptedLlmClient(
        with_declaration(
            [
                search(keywords=["headphones"]),
                # 999999 doesn't exist; 121 is a real product, but not from search s1.
                show("Here.", ("Headphones", "s1", [101, 999999, 121])),
            ]
        )
    )
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        reply = (await send(client, chat_id, "headphones")).json()["assistant_message"]
        assert card_ids(reply) == [[101]]


# ---------- Out of scope ----------
async def test_out_of_scope_request_makes_no_product_request(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = ScriptedLlmClient(
        with_declaration(
            [text("I can't book flights. This store sells things like laptops and groceries.")]
        )
    )
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        response = await send(client, chat_id, "a flight to Tokyo")
        assert response.status_code == 200
        reply = response.json()["assistant_message"]
        assert reply["status"] == "completed"
        assert reply["groups"] == []
        assert "flights" in reply["content"]

    # Only the category list was read (it goes into the prompt); no product endpoint was hit.
    assert dummyjson["categories"].called
    for route in ("search", "category", "all"):
        assert not dummyjson[route].called, route
    # The prompt held the real category list, so the model can tell in-catalog from not.
    assert "smartphones" in llm.calls[0].system


# ---------- Rate limit + retry ----------
class RateLimitedOnce:
    """Raises `LlmRateLimited` on the first call, then replays the script."""

    def __init__(self, then: ScriptedLlmClient) -> None:
        self._then = then
        self.calls = 0

    async def generate(
        self, *, system: str, messages: list[LlmMessage], tools: list[ToolSpec]
    ) -> LlmResponse:
        self.calls += 1
        if self.calls == 1:
            raise LlmRateLimited()
        return await self._then.generate(system=system, messages=messages, tools=tools)


async def test_rate_limit_marks_the_reply_failed_and_a_retry_succeeds(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = RateLimitedOnce(
        ScriptedLlmClient(
            with_declaration(
                [search(keywords=["headphones"]), show("Found it.", ("Headphones", "s1"))]
            )
        )
    )
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        response = await send(client, chat_id, "headphones")
        assert response.status_code == 429
        assert response.json() == {
            "code": "rate_limited",
            "message": "The assistant is busy right now. Please try again in a minute.",
        }

        detail = await get_chat(client, chat_id)
        user, failed = detail["messages"]
        assert failed["status"] == "failed"
        assert failed["error_code"] == "rate_limited"

        retry = await send(client, chat_id, "headphones", retry_of_message_id=user["id"])
        assert retry.status_code == 200
        body = retry.json()
        assert body["user_message"]["id"] == user["id"]
        assert body["assistant_message"]["id"] == failed["id"]
        assert body["assistant_message"]["status"] == "completed"
        assert body["assistant_message"]["error_code"] is None

        detail = await get_chat(client, chat_id)
        assert len(detail["messages"]) == 2  # reused, not duplicated
        assert card_ids(detail["messages"][1]) == [[101]]


# ---------- Restart with a reply in flight ----------
class HangingLlm:
    """Never answers: lets a test stop the server while a reply is pending."""

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def generate(
        self, *, system: str, messages: list[LlmMessage], tools: list[ToolSpec]
    ) -> LlmResponse:
        self.started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_restart_marks_a_pending_reply_interrupted(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = HangingLlm()
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        sending = asyncio.create_task(send(client, chat_id, "headphones"))
        await asyncio.wait_for(llm.started.wait(), timeout=5)

        detail = await get_chat(client, chat_id)
        assert detail["messages"][1]["status"] == "pending"

        sending.cancel()  # the process dies mid-reply
        await asyncio.gather(sending, return_exceptions=True)

    async with running_app(settings, ScriptedLlmClient([]), http) as client:
        detail = await get_chat(client, chat_id)
        user, reply = detail["messages"]
        assert reply["status"] == "failed"
        assert reply["error_code"] == "interrupted"
        assert user["status"] == "completed"


# ---------- Declared requests ----------
async def test_declared_limits_related_groups_and_no_matches_survive_a_refresh_and_reach_history(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    """Recorded DummyJSON has no laptop under $1,000. The model declares max $1,000, searches
    the category (nothing) and, as related, the laptops above it. The stored reply keeps an
    empty match group and a related group with the request's limits; the next turn sees both
    in its history, with the declared limit."""
    llm = ScriptedLlmClient(
        [
            LlmResponse(
                tool_calls=[
                    call(
                        "declare_requests",
                        requests=[{"id": "r1", "label": "Laptops", "max_price": 1000}],
                    ),
                    call("search_products", request_id="r1", category="laptops"),
                    call(
                        "search_products",
                        request_id="r1",
                        category="laptops",
                        related=True,
                        sort_by="price_asc",
                    ),
                ]
            ),
            show("No laptop is under $1,000.", ("Laptops above $1,000", "s2", [81, 82])),
            text("ok"),
        ]
    )
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        response = await send(client, chat_id, "a laptop, max 1000 dollars")
        assert response.status_code == 200
        groups = response.json()["assistant_message"]["groups"]

        no_match = {"max_price": 1000.0, "min_rating": None}
        assert [(g["label"], g["kind"]) for g in groups] == [
            ("Laptops", "match"),
            ("Laptops above $1,000", "related"),
        ]
        assert card_ids(response.json()["assistant_message"]) == [[], [81, 82]]
        assert [g["request_limits"] for g in groups] == [no_match, no_match]
        assert groups[1]["filters"]["max_price"] is None  # the related search had no limit

        detail = await get_chat(client, chat_id)  # a refresh
        assert detail["messages"][1]["groups"] == groups

        assert (await send(client, chat_id, "ok, show more")).status_code == 200
        history_text = llm.calls[2].messages[1].text or ""
        assert "[shown: Laptops (max $1,000) → no matches]" in history_text
        assert (
            "[related: Laptops above $1,000 (max $1,000) → 81 ($1,099.99), 82 ($1,499.99)]"
            in history_text
        )
