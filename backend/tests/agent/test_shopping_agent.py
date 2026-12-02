"""The tool loop, end to end with ScriptedLlmClient + FakeCatalog (no network)."""

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest

from app.agent.shopping_agent import ToolLoopShoppingAgent
from app.agent.tools import CAP_NOT_FINISHED, NO_MATCH_HINT
from app.config import Settings
from app.contracts.errors import CatalogUnavailable, LlmRateLimited, LlmUnavailable
from app.contracts.schemas import (
    LlmMessage,
    LlmResponse,
    MessageOut,
    ProductCard,
    ProductGroup,
    RequestLimits,
    SearchFilters,
    SearchQuery,
    SearchResult,
    ToolSpec,
)
from app.testing.fakes import FakeCatalog, ScriptedLlmClient
from tests.agent.helpers import call, search, show, show_call, text, with_declaration

LAPTOP_IDS = [78, 80, 81]  # fixture (catalog) order
PHONE_IDS = [123, 128, 132]


def make_agent(
    responses: list[LlmResponse], catalog: FakeCatalog, settings: Settings
) -> tuple[ToolLoopShoppingAgent, ScriptedLlmClient]:
    llm = ScriptedLlmClient(with_declaration(responses))
    return ToolLoopShoppingAgent(llm, catalog, settings), llm


def make_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def tool_results(llm: ScriptedLlmClient, call_index: int) -> list[dict[str, Any]]:
    """The tool results the model saw at call `call_index` (0-based), as plain dicts. The
    `declare_requests` result is left out (tests/agent/test_declared_requests.py covers it)."""
    last = llm.calls[call_index].messages[-1]
    assert last.role == "tool"
    return [r.model_dump() for r in last.tool_results if r.name != "declare_requests"]


def ids(products: list[ProductCard]) -> list[int]:
    return [p.id for p in products]


# ---------- Happy path ----------
async def test_one_search_then_show_the_whole_search_returns_full_cards(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [search(category="laptops"), show("Here are some laptops.", ("Laptops", "s1"))],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="show me laptops")

    assert reply.content == "Here are some laptops."
    [group] = reply.groups
    assert group.label == "Laptops"
    expected = await catalog.search(SearchQuery(category="laptops"))
    assert group.products == expected.products  # full cards from the catalog, search order
    assert ids(group.products) == LAPTOP_IDS
    # The declaration goes last in its response (helpers.with_declaration); it runs first.
    assert [c.name for c in reply.tool_calls] == [
        "search_products",
        "declare_requests",
        "show_results",
    ]
    assert reply.tool_calls[0].arguments == {"request_id": "r1", "category": "laptops"}
    assert len(llm.calls) == 2


async def test_product_ids_choose_a_subset_kept_in_search_order(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = make_agent(
        [search(category="laptops"), show("Two laptops.", ("Laptops", "s1", [81, 78]))],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    assert ids(reply.groups[0].products) == [78, 81]


async def test_first_call_gets_prompt_with_categories_tools_and_user_text(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent([text("Hi! What are you looking for?")], catalog, settings)

    await agent.respond(history=[], user_text="hello")

    first = llm.calls[0]
    for slug in await catalog.list_categories():
        assert slug in first.system
    assert {t.name for t in first.tools} == {
        "declare_requests",
        "search_products",
        "show_results",
    }
    search_spec = next(t for t in first.tools if t.name == "search_products")
    assert search_spec.parameters["properties"]["category"]["enum"] == (
        await catalog.list_categories()
    )
    assert search_spec.parameters["properties"]["keywords"]["type"] == "array"
    assert search_spec.parameters["required"] == ["request_id"]
    assert search_spec.parameters["properties"]["related"]["type"] == "boolean"
    assert first.messages[-1].role == "user"
    assert first.messages[-1].text == "hello"


async def test_search_result_sent_to_model_has_contract_shape(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [search(category="laptops"), show("Done.", ("Laptops", "s1"))], catalog, settings
    )

    await agent.respond(history=[], user_text="laptops")

    [result] = tool_results(llm, 1)
    content = result["content"]
    assert set(content) == {
        "request_id",
        "related",
        "limits_applied",
        "search_id",
        "total_matches",
        "returned",
        "truncated",
        "products",
    }
    assert content["request_id"] == "r1"
    assert content["related"] is False
    assert content["limits_applied"] == {"max_price": None, "min_rating": None}
    assert content["search_id"] == "s1"
    assert (content["total_matches"], content["returned"], content["truncated"]) == (3, 3, False)
    product = content["products"][0]
    assert set(product) == {
        "id",
        "title",
        "price",
        "rating",
        "category",
        "brand",
        "tags",
        "description",
    }
    assert product["tags"] == ["laptops", "apple"]
    assert all(len(p["description"]) <= 120 for p in content["products"])


async def test_search_runs_with_the_configured_result_limit(catalog: FakeCatalog) -> None:
    agent, _ = make_agent(
        [search(keywords=["apple"]), show("Done.", ("Apple", "s1"))],
        catalog,
        make_settings(search_result_limit=30),
    )

    await agent.respond(history=[], user_text="apple")

    assert [q.limit for q in catalog.search_calls] == [30]


async def test_truncated_search_tells_the_model_and_shows_only_what_was_returned(
    catalog: FakeCatalog,
) -> None:
    agent, llm = make_agent(
        [search(category="laptops"), show("Some laptops; there are more.", ("Laptops", "s1"))],
        catalog,
        make_settings(search_result_limit=2),
    )

    reply = await agent.respond(history=[], user_text="laptops")

    [result] = tool_results(llm, 1)
    content = result["content"]
    assert (content["total_matches"], content["returned"], content["truncated"]) == (3, 2, True)
    assert ids(reply.groups[0].products) == [78, 80]


async def test_group_filters_equal_the_search_arguments(
    catalog: FakeCatalog, settings: Settings
) -> None:
    arguments: dict[str, Any] = {
        "keywords": ["Wireless", "earphones"],
        "category": "mobile-accessories",
        "max_price": 150,
        "min_rating": 4,
        "sort_by": "price_asc",
    }
    agent, _ = make_agent(
        [search(**arguments), show("Earphones.", ("Earphones under $150", "s1", [100, 107]))],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="earphones under $150")

    [group] = reply.groups
    assert group.filters == SearchFilters(**arguments)
    assert ids(group.products) == [107, 100]  # price_asc


# ---------- Multiple requests ----------
class BarrierCatalog(FakeCatalog):
    """Each search waits until two searches have started: only concurrent calls finish."""

    def __init__(self) -> None:
        super().__init__()
        self.started = 0
        self.both_started = asyncio.Event()

    async def search(self, query: SearchQuery) -> SearchResult:
        self.started += 1
        if self.started >= 2:
            self.both_started.set()
        await asyncio.wait_for(self.both_started.wait(), timeout=2)
        return await super().search(query)


async def test_two_searches_in_one_response_run_concurrently_and_give_two_groups(
    settings: Settings,
) -> None:
    catalog = BarrierCatalog()
    agent, llm = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="smartphones", max_price=300),
                    call("search_products", category="mens-shoes", max_price=100),
                ]
            ),
            show("Here you go.", ("Phones under $300", "s1"), ("Shoes under $100", "s2")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a phone under $300 and shoes under $100")

    assert catalog.started == 2
    assert [g.label for g in reply.groups] == ["Phones under $300", "Shoes under $100"]
    assert ids(reply.groups[0].products) == [128]
    assert ids(reply.groups[1].products) == [90]
    results = tool_results(llm, 1)
    assert [r["content"]["search_id"] for r in results] == ["s1", "s2"]  # call order
    searches = [c for c in llm.calls[1].messages[-2].tool_calls if c.name == "search_products"]
    assert [r["call_id"] for r in results] == [c.id for c in searches]


async def test_search_ids_count_up_across_steps(catalog: FakeCatalog, settings: Settings) -> None:
    agent, llm = make_agent(
        [
            search(category="laptops"),
            search(category="smartphones"),
            show("Both.", ("Laptops", "s1"), ("Phones", "s2")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops and phones")

    assert tool_results(llm, 2)[0]["content"]["search_id"] == "s2"
    assert [ids(g.products) for g in reply.groups] == [LAPTOP_IDS, PHONE_IDS]


async def test_show_results_in_same_response_sees_that_responses_searches(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    show_call("Here.", ("L", "s1", [78])),
                    call("search_products", category="laptops"),
                ]
            )
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    assert ids(reply.groups[0].products) == [78]


async def test_one_failed_search_lets_the_other_finish_before_the_error(
    settings: Settings,
) -> None:
    class HalfDownCatalog(FakeCatalog):
        def __init__(self) -> None:
            super().__init__()
            self.finished: list[str | None] = []

        async def search(self, query: SearchQuery) -> SearchResult:
            if query.category == "laptops":
                raise CatalogUnavailable()
            await asyncio.sleep(0.01)
            result = await super().search(query)
            self.finished.append(query.category)
            return result

    catalog = HalfDownCatalog()
    agent, _ = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="laptops"),
                    call("search_products", category="smartphones"),
                ]
            )
        ],
        catalog,
        settings,
    )

    with pytest.raises(CatalogUnavailable):
        await agent.respond(history=[], user_text="laptops and phones")
    assert catalog.finished == ["smartphones"]


# ---------- Out of scope ----------
async def test_text_only_response_makes_no_catalog_call_and_no_groups(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [text("I can't book flights. I can help with laptops, smartphones and more.")],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a flight to Tokyo")

    assert catalog.search_calls == []
    assert reply.groups == []
    assert reply.tool_calls == []
    assert "flights" in reply.content
    assert len(llm.calls) == 1


async def test_empty_model_response_is_llm_unavailable(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = make_agent([LlmResponse(text="  ")], catalog, settings)

    with pytest.raises(LlmUnavailable):
        await agent.respond(history=[], user_text="hi")


# ---------- Zero results ----------
async def test_zero_results_get_a_hint_then_retry_with_category(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(keywords=["ultrabook", "zenbook"]),
            search(category="laptops", sort_by="price_asc"),
            show("Cheapest laptops.", ("Laptops", "s2", [81, 80])),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="an ultrabook")

    [first] = tool_results(llm, 1)
    assert first["content"] == {
        "request_id": "r1",
        "related": False,
        "limits_applied": {"max_price": None, "min_rating": None},
        "search_id": "s1",
        "total_matches": 0,
        "returned": 0,
        "truncated": False,
        "products": [],
        "hint": NO_MATCH_HINT,
    }
    assert ids(reply.groups[0].products) == [81, 80]  # price_asc order
    assert len(catalog.search_calls) == 2


async def test_a_search_with_no_results_gives_an_empty_group_with_its_filters(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = make_agent(
        [
            search(category="laptops", max_price=1000),
            show("No laptops under $1,000.", ("Laptops under $1,000", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="a laptop under $1000")

    assert reply.groups == [
        ProductGroup(
            label="Laptops under $1,000",
            products=[],
            filters=SearchFilters(category="laptops", max_price=1000),
            request_limits=RequestLimits(),  # the request "r1" was declared without limits
        )
    ]


async def test_empty_and_full_groups_in_one_reply(catalog: FakeCatalog, settings: Settings) -> None:
    agent, _ = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="smartphones", max_price=300),
                    call("search_products", category="laptops", max_price=1000),
                ]
            ),
            show("Phones yes, laptops no.", ("Phones", "s1"), ("Laptops", "s2")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phone under 300, laptop under 1000")

    assert [(g.label, ids(g.products)) for g in reply.groups] == [
        ("Phones", [128]),
        ("Laptops", []),
    ]


# ---------- search_products guardrails ----------
async def test_unknown_category_is_an_error_result_and_not_searched(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [search(category="flights"), text("The catalog has no flights.")], catalog, settings
    )

    reply = await agent.respond(history=[], user_text="flights")

    [result] = tool_results(llm, 1)
    assert result["is_error"] is True
    assert "Unknown category" in result["content"]["error"]
    assert catalog.search_calls == []
    assert reply.groups == []


@pytest.mark.parametrize(
    "arguments",
    [
        {},  # no criteria
        {"max_price": 100},  # a filter only, no keywords/category/sort
        {"keywords": []},
        {"keywords": ["  ", ""]},  # nothing left after cleaning
        {"keywords": "phone"},  # not a list
        {"keywords": ["x" * 41]},
        {"keywords": ["a", "b", "c", "d", "e", "f"]},  # more than 5
        {"keywords": ["phone"], "max_price": -1},
        {"keywords": ["phone"], "min_rating": 6},
        {"keywords": ["phone"], "sort_by": "cheapest"},
        {"keywords": ["phone"], "limit": 3},  # the model never sets the limit
        {"query": "phone"},  # an unknown argument
    ],
)
async def test_invalid_search_arguments_are_error_results(
    arguments: dict[str, Any], catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent([search(**arguments), text("Sorry.")], catalog, settings)

    await agent.respond(history=[], user_text="x")

    [result] = tool_results(llm, 1)
    assert result["is_error"] is True
    assert "error" in result["content"]
    assert catalog.search_calls == []


async def test_keywords_are_cleaned_before_the_search(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = make_agent(
        [
            search(keywords=[" Earphones ", "earphones", "", "chargers"]),
            show("Here.", ("Audio", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="earphones")

    assert catalog.search_calls[0].keywords == ["Earphones", "chargers"]
    assert reply.groups[0].filters.keywords == ["Earphones", "chargers"]


async def test_null_keywords_mean_no_keywords(catalog: FakeCatalog, settings: Settings) -> None:
    agent, llm = make_agent(
        [search(keywords=None, category="laptops"), show("Laptops.", ("Laptops", "s1"))],
        catalog,
        settings,
    )

    await agent.respond(history=[], user_text="laptops")

    assert tool_results(llm, 1)[0]["is_error"] is False
    assert catalog.search_calls[0].keywords == []


async def test_sort_only_search_is_allowed(catalog: FakeCatalog, settings: Settings) -> None:
    agent, llm = make_agent(
        [search(sort_by="price_asc", max_price=1), show("Cheap.", ("Cheap", "s1"))],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="something cheap")

    [result] = tool_results(llm, 1)
    assert result["is_error"] is False
    assert catalog.search_calls[0].sort_by == "price_asc"
    assert catalog.search_calls[0].max_price == 1
    assert ids(reply.groups[0].products) == [42]


# ---------- Repeated searches ----------
async def test_a_repeated_search_returns_the_earlier_result_with_a_note(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(keywords=["apple", "earphones"], max_price=200),
            search(keywords=["EARPHONES", " apple"], max_price=200.0),  # same, other order/case
            show("Apple and earphones.", ("Audio", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="apple earphones")

    first = tool_results(llm, 1)[0]["content"]
    repeat = tool_results(llm, 2)[0]["content"]
    assert len(catalog.search_calls) == 1  # not run again
    assert repeat["search_id"] == "s1"
    assert repeat["note"] == (
        "Same search as s1. Try different keywords or a category, or call show_results."
    )
    assert {k: v for k, v in repeat.items() if k != "note"} == first
    assert "note" not in first
    assert reply.groups[0].products  # the group still comes from s1


async def test_a_repeated_search_counts_against_the_search_cap(catalog: FakeCatalog) -> None:
    agent, llm = make_agent(
        [search(category="laptops"), search(category="laptops"), search(category="smartphones")],
        catalog,
        make_settings(agent_max_steps=10, agent_max_searches=2),
    )

    reply = await agent.respond(history=[], user_text="laptops")

    assert len(catalog.search_calls) == 1
    assert len(llm.calls) == 3
    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []


async def test_identical_searches_in_one_response_share_one_catalog_call(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="laptops"),
                    call("search_products", category="laptops"),
                ]
            ),
            show("Laptops.", ("Laptops", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    first, second = (r["content"] for r in tool_results(llm, 1))
    assert len(catalog.search_calls) == 1
    assert first["search_id"] == second["search_id"] == "s1"
    assert "note" not in first and "note" in second
    assert ids(reply.groups[0].products) == LAPTOP_IDS


async def test_a_search_that_differs_in_any_argument_is_a_new_search(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(category="laptops"),
            search(category="laptops", max_price=1500),
            search(category="laptops", max_price=1500, sort_by="price_asc"),
            show("Laptops.", ("Laptops", "s3")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    assert [tool_results(llm, i)[0]["content"]["search_id"] for i in (1, 2, 3)] == [
        "s1",
        "s2",
        "s3",
    ]
    assert len(catalog.search_calls) == 3
    assert ids(reply.groups[0].products) == [81, 80]


# ---------- show_results guardrails ----------
async def test_unknown_search_id_gets_one_error_result_then_correction_works(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(category="laptops"),
            show("Here.", ("Laptops", "s9")),
            show("Here.", ("Laptops", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    [rejected] = tool_results(llm, 2)
    assert rejected["is_error"] is True
    assert "s9" in rejected["content"]["error"]
    assert "s1 (3 products)" in rejected["content"]["error"]
    assert ids(reply.groups[0].products) == LAPTOP_IDS


async def test_unknown_search_id_twice_replies_without_products(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(category="laptops"),
            show("Here.", ("Laptops", "s1"), ("Ghosts", "s7")),
            show("Here again.", ("Laptops", "s1"), ("Ghosts", "s7")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    assert tool_results(llm, 2)[0]["is_error"] is True
    assert reply.content == "Here again."
    assert reply.groups == []
    assert len(llm.calls) == 3


async def test_product_ids_not_in_that_search_are_dropped(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = make_agent(
        [
            search(category="laptops"),
            show("Here.", ("Laptops", "s1", [999, 80, 123, 80])),  # invented, other category
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    assert [(g.label, ids(g.products)) for g in reply.groups] == [("Laptops", [80])]


async def test_all_ids_unknown_gets_one_error_then_correction_works(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(category="laptops"),
            show("Here.", ("Laptops", "s1", [999])),
            show("Here.", ("Laptops", "s1", [80])),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    [rejected] = tool_results(llm, 2)
    assert rejected["is_error"] is True
    assert "999" in rejected["content"]["error"]
    assert ids(reply.groups[0].products) == [80]


async def test_all_ids_unknown_twice_replies_without_products(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(category="laptops"),
            show("Here.", ("Laptops", "s1", [999])),
            show("Here again.", ("Laptops", "s1", [998])),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    assert tool_results(llm, 2)[0]["is_error"] is True
    assert reply.content == "Here again."
    assert reply.groups == []


async def test_ids_from_another_search_of_this_turn_are_rejected(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="laptops"),
                    call("search_products", category="smartphones"),
                ]
            ),
            show("Here.", ("Laptops", "s1", [128])),  # 128 is a phone, from s2
            show("Here.", ("Phones", "s2", [128])),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops and phones")

    assert tool_results(llm, 2)[0]["is_error"] is True
    assert [(g.label, ids(g.products)) for g in reply.groups] == [("Phones", [128])]


async def test_product_ids_for_a_search_with_no_results_are_rejected(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(category="laptops", max_price=10),
            show("Here.", ("Laptops", "s1", [81])),
            show("None.", ("Laptops", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="cheap laptops")

    assert tool_results(llm, 2)[0]["is_error"] is True
    assert reply.groups[0].products == []


# ---------- product_ids rules for category + keywords ----------
async def test_keyword_match_is_sent_only_for_searches_with_keywords(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="mobile-accessories", keywords=["chargers"]),
                    call("search_products", category="laptops"),
                    call("search_products", keywords=["earphones"]),
                ]
            ),
            show("Done.", ("Chargers", "s1", [104]), ("Laptops", "s2"), ("Audio", "s3")),
        ],
        catalog,
        settings,
    )

    await agent.respond(history=[], user_text="x")

    in_category, no_keywords, keyword_only = (
        r["content"]["products"] for r in tool_results(llm, 1)
    )
    # "chargers" also finds the singular "Charger"; the match comes first, nothing is removed.
    assert [(p["id"], p["keyword_match"]) for p in in_category] == [
        (104, True),
        (101, False),
        (100, False),
        (107, False),
        (111, False),
    ]
    assert all("keyword_match" not in p for p in no_keywords)
    assert [(p["id"], p["keyword_match"]) for p in keyword_only] == [(100, True), (107, True)]


async def test_category_search_with_keywords_needs_product_ids(
    catalog: FakeCatalog, settings: Settings
) -> None:
    """Keywords only rank inside a category, so the model must choose explicitly. Leaving
    product_ids out gets one error result; the corrected call works."""
    agent, llm = make_agent(
        [
            search(category="mobile-accessories", keywords=["earphones"]),
            show("Audio.", ("Earphones", "s1")),
            show("Audio.", ("Earphones", "s1", [107, 100])),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="earphones")

    [rejected] = tool_results(llm, 2)
    assert rejected["is_error"] is True
    error = rejected["content"]["error"]
    assert "search s1 has a category and keywords, so give product_ids" in error
    assert ids(reply.groups[0].products) == [100, 107]


async def test_category_search_with_keywords_without_product_ids_twice_shows_nothing(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(category="mobile-accessories", keywords=["earphones"]),
            show("Audio.", ("Earphones", "s1")),
            show("Audio again.", ("Earphones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="earphones")

    assert tool_results(llm, 2)[0]["is_error"] is True
    assert reply.content == "Audio again."
    assert reply.groups == []


async def test_other_searches_still_show_everything_without_product_ids(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="laptops"),
                    call("search_products", keywords=["earphones"]),
                ]
            ),
            show("Here.", ("Laptops", "s1"), ("Earphones", "s2")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops and earphones")

    assert [ids(g.products) for g in reply.groups] == [LAPTOP_IDS, [100, 107]]
    assert len(llm.calls) == 2  # no error result


@pytest.mark.parametrize(
    "arguments",
    [
        {"category": "smartphones", "keywords": ["samsung"], "max_price": 200},
        {"category": "laptops"},
        {"keywords": ["laptops"]},
    ],
    ids=["category-and-keywords", "category-only", "keywords-only"],
)
async def test_empty_product_ids_mean_nothing_fits(
    arguments: dict[str, Any], catalog: FakeCatalog, settings: Settings
) -> None:
    """ "Samsung phones under $200": the search returns a Realme phone, but none fits. An
    empty list gives the "No matches" group, with that search's filters."""
    agent, llm = make_agent(
        [search(**arguments), show("Nothing fits.", ("Wanted", "s1", []))],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="x")

    assert tool_results(llm, 1)[0]["content"]["products"]  # the search did find products
    assert reply.groups == [
        ProductGroup(
            label="Wanted",
            products=[],
            filters=SearchFilters(**arguments),
            request_limits=RequestLimits(),
        )
    ]
    assert len(llm.calls) == 2  # accepted at once


async def test_search_ids_from_earlier_turns_are_not_accepted(
    catalog: FakeCatalog, settings: Settings
) -> None:
    """History shows products, but this turn searched nothing: "s1" is unknown."""
    history = await _phones_history(catalog)
    searches_before = len(catalog.search_calls)
    agent, _ = make_agent(
        [show("Again.", ("Phones", "s1", [128])), show("Again.", ("Phones", "s1"))],
        catalog,
        settings,
    )

    reply = await agent.respond(history=history, user_text="show that again")

    assert reply.groups == []
    assert len(catalog.search_calls) == searches_before  # this turn searched nothing


async def test_the_same_search_may_back_two_groups(
    catalog: FakeCatalog, settings: Settings
) -> None:
    agent, _ = make_agent(
        [
            search(category="smartphones"),
            show("Two picks.", ("Apple", "s1", [123]), ("Others", "s1", [128, 132])),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="phones")

    assert [ids(g.products) for g in reply.groups] == [[123], [128, 132]]


@pytest.mark.parametrize(
    "arguments",
    [
        {"message": "x", "groups": [{"label": "L", "search_id": "s1", "product_ids": [1] * 31}]},
        {"message": "x", "groups": [{"label": "L", "product_ids": [78]}]},  # no search_id
        {"message": "x", "groups": [{"label": " ", "search_id": "s1"}]},
        {"message": "x", "groups": [{"label": "L", "search_id": "s1"}] * 5},  # more than 4
        {"message": "x", "groups": [{"label": "L", "search_id": "s1", "extra": 1}]},
        {"message": "  ", "groups": []},
        {"groups": []},
    ],
)
async def test_invalid_show_results_arguments_are_error_results(
    arguments: dict[str, Any], catalog: FakeCatalog, settings: Settings
) -> None:
    agent, llm = make_agent(
        [
            search(category="laptops"),
            LlmResponse(tool_calls=[call("show_results", **arguments)]),
            show("Fixed.", ("Laptops", "s1", [78])),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="laptops")

    [result] = tool_results(llm, 2)
    assert result["is_error"] is True
    assert ids(reply.groups[0].products) == [78]


async def test_show_results_with_no_groups_ends_the_turn(
    catalog: FakeCatalog, settings: Settings
) -> None:
    # Nothing declared (no search), so no "No matches" group is added either.
    agent, _ = make_agent([show("What is your budget?")], catalog, settings)

    reply = await agent.respond(history=[], user_text="a laptop")

    assert reply.groups == []
    assert reply.content == "What is your budget?"


async def test_unknown_tool_is_an_error_result(catalog: FakeCatalog, settings: Settings) -> None:
    agent, llm = make_agent(
        [LlmResponse(tool_calls=[call("buy_now", product_id=1)]), text("I can't buy things.")],
        catalog,
        settings,
    )

    reply = await agent.respond(history=[], user_text="buy it")

    [result] = tool_results(llm, 1)
    assert result["is_error"] is True
    assert reply.content == "I can't buy things."


# ---------- Caps ----------
async def test_step_cap_ends_turn_unfinished_without_groups(catalog: FakeCatalog) -> None:
    agent, llm = make_agent(
        [search(keywords=["laptop"]), search(keywords=["phone"]), search(keywords=["shoes"])],
        catalog,
        make_settings(agent_max_steps=3, agent_max_searches=10),
    )

    reply = await agent.respond(history=[], user_text="anything")

    assert len(llm.calls) == 3
    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []
    assert [c.name for c in reply.tool_calls].count("search_products") == 3


async def test_search_cap_ends_turn_unfinished_without_groups(catalog: FakeCatalog) -> None:
    agent, llm = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", keywords=["laptop"]),
                    call("search_products", keywords=["phone"]),
                    call("search_products", keywords=["shoes"]),
                ]
            )
        ],
        catalog,
        make_settings(agent_max_steps=10, agent_max_searches=2),
    )

    reply = await agent.respond(history=[], user_text="laptop, phone and shoes")

    assert len(catalog.search_calls) == 2
    assert len(llm.calls) == 1
    assert reply.content == CAP_NOT_FINISHED
    assert reply.groups == []


async def test_search_cap_counts_across_steps(catalog: FakeCatalog) -> None:
    agent, llm = make_agent(
        [search(keywords=["laptop"]), search(keywords=["phone"]), search(keywords=["shoes"])],
        catalog,
        make_settings(agent_max_steps=10, agent_max_searches=2),
    )

    reply = await agent.respond(history=[], user_text="anything")

    assert len(catalog.search_calls) == 2
    assert len(llm.calls) == 3
    assert reply.content == CAP_NOT_FINISHED


async def test_exactly_max_searches_is_allowed(catalog: FakeCatalog) -> None:
    agent, _ = make_agent(
        [
            search(keywords=["laptop"]),
            search(keywords=["realme"]),
            show("Here.", ("Phones", "s2")),
        ],
        catalog,
        make_settings(agent_max_steps=10, agent_max_searches=2),
    )

    reply = await agent.respond(history=[], user_text="anything")

    assert ids(reply.groups[0].products) == [128]


# ---------- History ----------
async def _phones_history(catalog: FakeCatalog) -> list[MessageOut]:
    phones = (await catalog.search(SearchQuery(category="smartphones"))).products
    by_id = {p.id: p for p in phones}
    now = datetime.now(UTC)
    return [
        MessageOut(
            id="u1",
            chat_id="c1",
            role="user",
            content="show me phones",
            status="completed",
            created_at=now,
        ),
        MessageOut(
            id="a1",
            chat_id="c1",
            role="assistant",
            content="Here are some phones.",
            status="completed",
            groups=[ProductGroup(label="Smartphones", products=[by_id[123], by_id[132]])],
            created_at=now,
        ),
    ]


async def test_history_is_sent_with_shown_lines(catalog: FakeCatalog, settings: Settings) -> None:
    history = await _phones_history(catalog)
    agent, llm = make_agent(
        [
            search(category="smartphones", max_price=400, sort_by="price_asc"),
            show("Cheaper ones.", ("Cheaper smartphones", "s1")),
        ],
        catalog,
        settings,
    )

    reply = await agent.respond(history=history, user_text="cheaper ones")

    sent = llm.calls[0].messages
    assert [m.role for m in sent] == ["user", "assistant", "user"]
    assert sent[0].text == "show me phones"
    assert sent[1].text == (
        "Here are some phones.\n[shown: Smartphones → 123 ($1,099.99), 132 ($499.99)]"
    )
    assert sent[2].text == "cheaper ones"
    assert ids(reply.groups[0].products) == [128]


async def test_an_unanswered_user_message_is_merged_with_the_new_one(
    catalog: FakeCatalog, settings: Settings
) -> None:
    """G1: the reply to "laptops" failed, so history ends with a user turn."""
    now = datetime.now(UTC)
    history = [
        MessageOut(
            id="a0",
            chat_id="c1",
            role="assistant",
            content="Earlier reply whose question fell out of the bounded history.",
            status="completed",
            created_at=now,
        ),
        MessageOut(
            id="u1",
            chat_id="c1",
            role="user",
            content="laptops",
            status="completed",
            created_at=now,
        ),
    ]
    agent, llm = make_agent([text("Which budget?")], catalog, settings)

    await agent.respond(history=history, user_text="laptops please")

    assert [(m.role, m.text) for m in llm.calls[0].messages] == [
        ("user", "laptops\n\nlaptops please")
    ]


# ---------- Per-turn LLM state ----------
class TurnRecordingLlm:
    """A turn-scoped client: every `start_turn` hands out a new scripted client."""

    def __init__(self, turns: list[list[LlmResponse]]) -> None:
        self._turns = list(turns)
        self.opened: list[ScriptedLlmClient] = []

    def start_turn(self) -> ScriptedLlmClient:
        client = ScriptedLlmClient(with_declaration(self._turns.pop(0)))
        self.opened.append(client)
        return client

    async def generate(
        self, *, system: str, messages: list[LlmMessage], tools: list[ToolSpec]
    ) -> LlmResponse:
        raise AssertionError("the agent must use the per-turn client")


async def test_the_agent_opens_one_llm_turn_per_message(
    catalog: FakeCatalog, settings: Settings
) -> None:
    llm = TurnRecordingLlm(
        [
            [search(category="laptops"), show("Laptops.", ("Laptops", "s1"))],
            [text("Anything else?")],
        ]
    )
    agent = ToolLoopShoppingAgent(llm, catalog, settings)

    await agent.respond(history=[], user_text="laptops")
    await agent.respond(history=[], user_text="thanks")

    assert [len(turn.calls) for turn in llm.opened] == [2, 1]


# ---------- Errors ----------
class RaisingLlm:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def generate(self, **_: object) -> LlmResponse:
        raise self.error


class DownCatalog(FakeCatalog):
    async def search(self, query: SearchQuery) -> SearchResult:
        raise CatalogUnavailable()


class NoCategoriesCatalog(FakeCatalog):
    async def list_categories(self) -> list[str]:
        raise CatalogUnavailable()


async def test_rate_limit_propagates(catalog: FakeCatalog, settings: Settings) -> None:
    agent = ToolLoopShoppingAgent(RaisingLlm(LlmRateLimited()), catalog, settings)  # type: ignore[arg-type]

    with pytest.raises(LlmRateLimited):
        await agent.respond(history=[], user_text="laptops")


async def test_llm_unavailable_propagates(catalog: FakeCatalog, settings: Settings) -> None:
    agent = ToolLoopShoppingAgent(RaisingLlm(LlmUnavailable()), catalog, settings)  # type: ignore[arg-type]

    with pytest.raises(LlmUnavailable):
        await agent.respond(history=[], user_text="laptops")


async def test_rate_limit_after_a_search_propagates(
    catalog: FakeCatalog, settings: Settings
) -> None:
    class SearchThenRateLimit:
        calls = 0

        async def generate(self, **_: object) -> LlmResponse:
            self.calls += 1
            if self.calls == 1:
                return search(category="laptops")
            raise LlmRateLimited()

    agent = ToolLoopShoppingAgent(SearchThenRateLimit(), catalog, settings)  # type: ignore[arg-type]

    with pytest.raises(LlmRateLimited):
        await agent.respond(history=[], user_text="laptops")


async def test_catalog_unavailable_during_search_propagates(settings: Settings) -> None:
    agent, _ = make_agent([search(category="laptops")], DownCatalog(), settings)

    with pytest.raises(CatalogUnavailable):
        await agent.respond(history=[], user_text="laptops")


async def test_catalog_unavailable_in_a_shared_repeated_search_propagates(
    settings: Settings,
) -> None:
    agent, _ = make_agent(
        [
            LlmResponse(
                tool_calls=[
                    call("search_products", category="laptops"),
                    call("search_products", category="laptops"),
                ]
            )
        ],
        DownCatalog(),
        settings,
    )

    with pytest.raises(CatalogUnavailable):
        await agent.respond(history=[], user_text="laptops")


async def test_catalog_unavailable_for_categories_propagates(settings: Settings) -> None:
    agent, llm = make_agent([], NoCategoriesCatalog(), settings)

    with pytest.raises(CatalogUnavailable):
        await agent.respond(history=[], user_text="laptops")
    assert llm.calls == []


async def test_ids_used_in_these_tests_exist_in_fixture(catalog: FakeCatalog) -> None:
    result = await catalog.search(SearchQuery(sort_by="price_asc"))
    assert set(LAPTOP_IDS + PHONE_IDS + [42, 88, 90, 100, 107]) <= set(ids(result.products))
