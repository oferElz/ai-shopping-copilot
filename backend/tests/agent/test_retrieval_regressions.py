"""Retrieval regressions (recall, no hidden cap, keywords that only rank) on recorded real
DummyJSON data.

The real `DummyJsonCatalog` runs against responses recorded from the live API (respx, no
network); the model is a `ScriptedLlmClient`. So these tests show what the code guarantees on
real data, whatever a real model chooses. Whether the real model makes these choices is
measured by the evals (`tests/evals`).
"""

from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
import respx

from app.agent.shopping_agent import ToolLoopShoppingAgent
from app.catalog import DummyJsonCatalog
from app.config import Settings
from app.contracts.schemas import (
    AgentReply,
    LlmResponse,
    ProductGroup,
    RequestLimits,
    SearchFilters,
)
from app.testing.fakes import ScriptedLlmClient
from tests.agent.helpers import call, search, show, with_declaration
from tests.catalog.recorded import SSL_CONTEXT, make_settings, recorded_dummyjson

AUDIO_TITLES = ["Apple Airpods", "Apple AirPods Max Silver", "Beats Flex Wireless Earphones"]
AUDIO_IDS = [100, 101, 107]  # catalog order
SHOE_SYNONYMS = ["sneakers", "shoes", "trainers"]


@pytest.fixture
def dummyjson() -> Iterator[respx.MockRouter]:
    with recorded_dummyjson() as router:
        yield router


@pytest.fixture
async def recorded_catalog(dummyjson: respx.MockRouter) -> AsyncIterator[DummyJsonCatalog]:
    async with httpx.AsyncClient(verify=SSL_CONTEXT) as http:
        yield DummyJsonCatalog(http, make_settings())


async def run_turn(
    catalog: DummyJsonCatalog, responses: list[LlmResponse], user_text: str = "x"
) -> tuple[AgentReply, ScriptedLlmClient]:
    llm = ScriptedLlmClient(with_declaration(responses))
    settings: Settings = make_settings(agent_max_steps=5, agent_max_searches=6)
    reply = await ToolLoopShoppingAgent(llm, catalog, settings).respond(
        history=[], user_text=user_text
    )
    return reply, llm


def seen(llm: ScriptedLlmClient, call_index: int) -> list[dict[str, Any]]:
    """The tool results the model saw at call `call_index` (0-based), without the
    `declare_requests` result."""
    return [
        r.model_dump()
        for r in llm.calls[call_index].messages[-1].tool_results
        if r.name != "declare_requests"
    ]


def titles(group: ProductGroup) -> list[str]:
    return [p.title for p in group.products]


# ---------- Recall ----------
async def test_category_search_with_model_selection_returns_every_audio_product(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """ "headphones under $600": the model browses the category and picks the audio items."""
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(category="mobile-accessories", max_price=600),
            show("Headphones and earphones.", ("Headphones under $600", "s1", [107, 101, 100])),
        ],
        "headphones under $600",
    )

    [result] = seen(llm, 1)
    content = result["content"]
    assert content["truncated"] is False  # the whole category reached the model
    audio = {
        p["id"]
        for p in content["products"]
        if any("phones" in tag for tag in p["tags"])  # earphones / headphones
    }
    assert audio == set(AUDIO_IDS)  # the tags let the model tell them apart
    [group] = reply.groups
    assert titles(group) == AUDIO_TITLES
    assert all(p.price <= 600 for p in group.products)


async def test_category_with_synonyms_keeps_every_audio_product_as_a_candidate(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """ "headphones under $600": the 3 audio products come first, flagged, and the other 11
    products of the category stay, so nothing the model might want is lost."""
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(
                category="mobile-accessories",
                keywords=["headphones", "earphones", "earbuds"],
                max_price=600,
            ),
            show("Audio.", ("Headphones under $600", "s1", AUDIO_IDS)),
        ],
    )

    products = seen(llm, 1)[0]["content"]["products"]
    assert len(products) == 14
    assert [(p["id"], p["keyword_match"]) for p in products[:4]] == [
        (100, True),
        (101, True),
        (107, True),
        (99, False),  # Amazon Echo Plus: the first of the rest, in catalog order
    ]
    assert not any(p["keyword_match"] for p in products[3:])
    assert titles(reply.groups[0]) == AUDIO_TITLES


# ---------- Sneakers: keywords rank inside a category, they never filter ----------
async def test_sneakers_under_100_both_shoes_are_candidates_and_shown(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """Nike Baseball Cleats' text ("footwear, sports cleats") has none of the words. It must
    still be a candidate (keyword_match false), so the model can show it."""
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(category="mens-shoes", keywords=SHOE_SYNONYMS, max_price=100),
            show("Shoes.", ("Sneakers under $100", "s1", [89, 90])),
        ],
        "sneakers under $100",
    )

    products = seen(llm, 1)[0]["content"]["products"]
    assert [(p["title"], p["keyword_match"]) for p in products] == [
        ("Puma Future Rider Trainers", True),
        ("Nike Baseball Cleats", False),
    ]
    [group] = reply.groups
    assert titles(group) == ["Puma Future Rider Trainers", "Nike Baseball Cleats"]
    assert group.filters == SearchFilters(
        category="mens-shoes", keywords=SHOE_SYNONYMS, max_price=100
    )


async def test_a_plural_keyword_flags_a_product_whose_text_is_singular(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """The Air Jordan (88) says only "basketball sneaker"; "sneakers" still flags it."""
    _, llm = await run_turn(
        recorded_catalog,
        [
            search(category="mens-shoes", keywords=["sneakers"]),
            show("Sneakers.", ("Sneakers", "s1", [88, 91, 92])),
        ],
    )

    flags = {p["id"]: p["keyword_match"] for p in seen(llm, 1)[0]["content"]["products"]}
    assert flags == {88: True, 91: True, 92: True, 89: False, 90: False}


async def test_a_brand_keyword_ranks_the_brand_first_and_the_model_chooses_it(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """ "Samsung phones under $600": every phone under $600 reaches the model, the Samsung
    ones first; the group shows only what the model chose."""
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(category="smartphones", keywords=["samsung"], max_price=600),
            show("Samsung.", ("Samsung phones under $600", "s1", [132, 131])),
        ],
    )

    products = seen(llm, 1)[0]["content"]["products"]
    assert [p["id"] for p in products[:2]] == [131, 132]
    assert [p["keyword_match"] for p in products] == [True, True] + [False] * 11
    assert titles(reply.groups[0]) == ["Samsung Galaxy S7", "Samsung Galaxy S8"]


async def test_a_category_search_with_keywords_must_choose(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """Showing the whole ranked category by mistake is refused once, so the shoe group
    can never silently fill with the rest of a category."""
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(category="mens-shoes", keywords=SHOE_SYNONYMS, max_price=100),
            show("Shoes.", ("Sneakers under $100", "s1")),
            show("Shoes.", ("Sneakers under $100", "s1", [90, 89])),
        ],
    )

    assert seen(llm, 2)[0]["is_error"] is True
    assert [p.id for p in reply.groups[0].products] == [90, 89]


async def test_keywords_alone_miss_an_audio_product_on_real_data(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """Why the prompt says to also search the category: DummyJSON's keyword search misses
    "Apple Airpods" for every synonym. The model sees each result's category to go there."""
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(keywords=["headphones", "earphones", "earbuds"]),
            show("Audio.", ("Headphones", "s1")),
        ],
    )

    assert [p["category"] for p in seen(llm, 1)[0]["content"]["products"]] == [
        "mobile-accessories"
    ] * 2
    assert [p.id for p in reply.groups[0].products] == [101, 107]


async def test_headphones_under_100_finds_the_earphones(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """A search for "headphones" alone finds nothing under $100; the synonyms find the
    earphones."""
    reply, _ = await run_turn(
        recorded_catalog,
        [
            search(keywords=["headphones", "earphones", "earbuds"], max_price=100),
            show("Earphones.", ("Headphones under $100", "s1")),
        ],
    )

    assert titles(reply.groups[0]) == ["Beats Flex Wireless Earphones"]


# ---------- No hidden cap ----------
async def test_nine_matches_show_nine_cards_in_one_group(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(category="smartphones", max_price=300),
            show("Phones under $300.", ("Smartphones under $300", "s1")),
        ],
    )

    content = seen(llm, 1)[0]["content"]
    assert (content["total_matches"], content["returned"], content["truncated"]) == (9, 9, False)
    [group] = reply.groups
    assert len(group.products) == 9
    assert "Vivo V9" in titles(group)  # the 9th match: a cap of 8 would hide it
    assert all(p.price <= 300 for p in group.products)


# ---------- Keyword OR-merge ----------
async def test_keywords_are_or_merged_and_deduped(
    recorded_catalog: DummyJsonCatalog, dummyjson: respx.MockRouter
) -> None:
    # "earphones" and "earbuds" both find the Beats Flex (107); "headphones" finds 101.
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(keywords=["earphones", "earbuds", "headphones"]),
            show("Audio.", ("Audio", "s1")),
        ],
    )

    searched = sorted(c.request.url.params["q"] for c in dummyjson.routes["search"].calls)
    assert searched == ["earbuds", "earphones", "headphones"]
    content = seen(llm, 1)[0]["content"]
    assert [p["id"] for p in content["products"]] == [107, 101]
    assert all(p["keyword_match"] for p in content["products"])  # every hit is a match
    assert content["total_matches"] == 2
    # Unchanged for keyword-only searches: leaving product_ids out shows the whole search.
    assert [p.id for p in reply.groups[0].products] == [107, 101]


# ---------- Repeated search ----------
async def test_a_repeated_search_does_not_reach_dummyjson_again(
    recorded_catalog: DummyJsonCatalog, dummyjson: respx.MockRouter
) -> None:
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(keywords=["headphones", "earphones"]),
            search(keywords=["Earphones", "headphones"]),
            show("Audio.", ("Audio", "s1")),
        ],
    )

    assert dummyjson.routes["search"].call_count == 2  # one request per keyword, once
    repeat = seen(llm, 2)[0]["content"]
    assert repeat["search_id"] == "s1"
    assert repeat["note"].startswith("Same search as s1.")
    assert [p.id for p in reply.groups[0].products] == [101, 107]


# ---------- search_id rules ----------
async def test_unknown_search_id_gets_an_error_result(recorded_catalog: DummyJsonCatalog) -> None:
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(category="smartphones", max_price=300),
            show("Phones.", ("Phones", "s2")),
            show("Phones.", ("Phones", "s1")),
        ],
    )

    [rejected] = seen(llm, 2)
    assert rejected["is_error"] is True
    assert "unknown search_id 's2'" in rejected["content"]["error"]
    assert len(reply.groups[0].products) == 9


async def test_an_id_subset_filters_the_search(recorded_catalog: DummyJsonCatalog) -> None:
    reply, _ = await run_turn(
        recorded_catalog,
        [
            search(category="mobile-accessories"),
            show("Speakers.", ("Smart speakers", "s1", [103, 99, 4242])),  # 4242 is invented
        ],
    )

    assert titles(reply.groups[0]) == ["Amazon Echo Plus", "Apple HomePod Mini Cosmic Grey"]


async def test_all_ids_invalid_gets_an_error_result(recorded_catalog: DummyJsonCatalog) -> None:
    reply, llm = await run_turn(
        recorded_catalog,
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="smartphones", max_price=300),
                    call("search_products", category="laptops"),
                ]
            ),
            show("Phones.", ("Phones", "s1", [78, 126, 4242])),  # 78: a laptop (s2); 126: $399
            show("Phones.", ("Phones", "s1", [135])),
        ],
    )

    [rejected] = seen(llm, 2)
    assert rejected["is_error"] is True
    assert [(g.label, titles(g)) for g in reply.groups] == [("Phones", ["Vivo V9"])]


# ---------- The empty-group signal ----------
async def test_a_search_with_no_match_gives_an_empty_group(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """No real laptop costs under $1,000: the UI must show "No matches"."""
    reply, llm = await run_turn(
        recorded_catalog,
        [
            search(category="laptops", max_price=1000),
            show("No laptops under $1,000.", ("Laptops under $1,000", "s1")),
        ],
    )

    assert seen(llm, 1)[0]["content"]["hint"]
    assert reply.groups == [
        ProductGroup(
            label="Laptops under $1,000",
            products=[],
            filters=SearchFilters(category="laptops", max_price=1000),
            request_limits=RequestLimits(),
        )
    ]


# ---------- filters ----------
async def test_two_requests_give_two_groups_with_their_search_filters(
    recorded_catalog: DummyJsonCatalog,
) -> None:
    """ "a smartphone under $300 and sneakers under $100" """
    phones: dict[str, Any] = {"category": "smartphones", "max_price": 300}
    shoes: dict[str, Any] = {
        "category": "mens-shoes",
        "keywords": ["sneakers", "trainers", "shoes"],
        "max_price": 100,
        "sort_by": "price_asc",
    }
    reply, llm = await run_turn(
        recorded_catalog,
        [
            LlmResponse(
                tool_calls=[call("search_products", **phones), call("search_products", **shoes)]
            ),
            show(
                "Here you go.",
                ("Smartphones under $300", "s1"),
                ("Sneakers under $100", "s2", [90, 89]),
            ),
        ],
    )

    shoe_result = seen(llm, 1)[1]["content"]
    assert [p["id"] for p in shoe_result["products"]] == [89, 90]  # both candidates, by price
    phone_group, shoe_group = reply.groups
    assert phone_group.filters == SearchFilters(**phones)
    assert shoe_group.filters == SearchFilters(**shoes)
    assert len(phone_group.products) == 9
    assert all(p.price <= 300 and p.category == "smartphones" for p in phone_group.products)
    assert titles(shoe_group) == ["Nike Baseball Cleats", "Puma Future Rider Trainers"]
    assert all(p.price <= 100 and p.category == "mens-shoes" for p in shoe_group.products)
