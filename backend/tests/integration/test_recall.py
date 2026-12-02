"""Recall regressions (every match reaches the screen, no hidden cap) through the whole app.

Real `DummyJsonCatalog` on responses recorded from the live API, the real tool loop, real SQLite
and HTTP; only the model is scripted. These tests prove what the code guarantees once the
model makes a reasonable choice: every matching product reaches the screen, no hidden cap
cuts a group, and the stored snapshot shows the same cards after a refresh. Whether the real
model makes these choices is measured by the evals.
"""

from typing import Any

import httpx
import respx

from app.config import Settings
from app.contracts.schemas import LlmResponse
from app.testing.fakes import ScriptedLlmClient
from tests.agent.helpers import call, search, show, with_declaration
from tests.integration.conftest import get_chat, new_chat, running_app, send, titles

# All 9 smartphones at or under $300 in DummyJSON, in catalog order. A cap of 8
# cards per group would hide the 9th (Vivo V9).
NINE_PHONES = [
    "iPhone 5s",
    "iPhone 6",
    "Oppo A57",
    "Oppo K1",
    "Realme C35",
    "Realme X",
    "Samsung Galaxy S7",
    "Vivo S1",
    "Vivo V9",
]
# The 3 audio products in DummyJSON (all under $600), in catalog order. A one-word
# search for "headphones" finds only the AirPods Max.
AUDIO = ["Apple Airpods", "Apple AirPods Max Silver", "Beats Flex Wireless Earphones"]


def _tool_result(llm: ScriptedLlmClient, call_index: int, n: int = 0) -> dict[str, Any]:
    content: dict[str, Any] = llm.calls[call_index].messages[-1].tool_results[n].content
    return content


async def _ask(
    settings: Settings, http: httpx.AsyncClient, llm: ScriptedLlmClient, text: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Sends `text` in a new chat. Returns (reply from the POST, reply after a refresh)."""
    async with running_app(settings, llm, http) as client:
        chat_id = await new_chat(client)
        response = await send(client, chat_id, text)
        assert response.status_code == 200, response.text
        reply: dict[str, Any] = response.json()["assistant_message"]
        refreshed: dict[str, Any] = (await get_chat(client, chat_id))["messages"][1]
    return reply, refreshed


async def test_nine_phones_under_300_all_reach_the_screen(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = ScriptedLlmClient(
        with_declaration(
            [
                search(category="smartphones", max_price=300),
                show("Here are the smartphones under $300.", ("Smartphones under $300", "s1")),
            ]
        )
    )
    reply, refreshed = await _ask(settings, http, llm, "smartphones under $300")

    seen = _tool_result(llm, 1)
    assert (seen["total_matches"], seen["returned"], seen["truncated"]) == (9, 9, False)

    [group] = reply["groups"]
    assert titles(group) == NINE_PHONES
    assert all(p["price"] <= 300 and p["category"] == "smartphones" for p in group["products"])
    assert group["filters"]["category"] == "smartphones"
    assert group["filters"]["max_price"] == 300
    # The user never sees counts: the stored group is label, cards, filters, kind and the
    # request's declared limits only.
    assert set(group) == {"label", "products", "filters", "kind", "request_limits"}
    assert group["kind"] == "match"
    assert refreshed["groups"] == reply["groups"]


async def test_all_audio_products_with_synonyms_inside_the_category(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    llm = ScriptedLlmClient(
        with_declaration(
            [
                search(
                    category="mobile-accessories",
                    keywords=["headphones", "earphones", "earbuds"],
                    max_price=600,
                ),
                show(
                    "Headphones and earphones under $600.",
                    ("Headphones under $600", "s1", [100, 101, 107]),
                ),
            ]
        )
    )
    reply, refreshed = await _ask(settings, http, llm, "headphones under $600")

    seen = _tool_result(llm, 1)
    matched = [p["title"] for p in seen["products"] if p["keyword_match"]]
    assert matched == AUDIO  # flagged first; the other 11 products stay as candidates
    assert len(seen["products"]) == 14
    [group] = reply["groups"]
    assert titles(group) == AUDIO
    assert group["filters"]["keywords"] == ["headphones", "earphones", "earbuds"]
    assert refreshed["groups"] == reply["groups"]


async def test_all_audio_products_when_the_model_picks_from_the_category(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    """The model browses the whole category (14 products) and picks the audio items by their
    tags. The cards come from the search, in its order, whatever order the model lists."""
    llm = ScriptedLlmClient(
        with_declaration(
            [
                search(category="mobile-accessories", max_price=600),
                show("Audio under $600.", ("Headphones under $600", "s1", [107, 101, 100])),
            ]
        )
    )
    reply, refreshed = await _ask(settings, http, llm, "headphones under $600")

    seen = _tool_result(llm, 1)
    assert seen["truncated"] is False
    audio_by_tags = [p["title"] for p in seen["products"] if any("phones" in t for t in p["tags"])]
    assert audio_by_tags == AUDIO  # what the model needs to choose well

    [group] = reply["groups"]
    assert titles(group) == AUDIO
    assert refreshed["groups"] == reply["groups"]


async def test_two_requests_keep_every_phone_and_show_an_empty_group_for_no_match(
    settings: Settings, dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    """ "a smartphone under $300 and sneakers under $100": DummyJSON's only "sneakers" cost
    more than $100, so that request found nothing. It still gets its group, empty, which the
    UI shows as "No matches found"."""
    llm = ScriptedLlmClient(
        with_declaration(
            [
                LlmResponse(
                    tool_calls=[
                        call("search_products", category="smartphones", max_price=300),
                        call("search_products", keywords=["sneakers"], max_price=100),
                    ]
                ),
                show(
                    "Nine phones; no sneakers under $100.",
                    ("Smartphones under $300", "s1"),
                    ("Sneakers under $100", "s2"),
                ),
            ]
        )
    )
    reply, refreshed = await _ask(
        settings, http, llm, "a smartphone under $300 and sneakers under $100"
    )

    sneakers = _tool_result(llm, 1, 1)
    assert sneakers["total_matches"] == 0
    assert "hint" in sneakers

    phones, shoes = reply["groups"]
    assert titles(phones) == NINE_PHONES
    assert shoes["label"] == "Sneakers under $100"
    assert shoes["products"] == []
    assert shoes["filters"]["keywords"] == ["sneakers"]
    assert shoes["filters"]["max_price"] == 100
    assert refreshed["groups"] == reply["groups"]
