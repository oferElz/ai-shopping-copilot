"""Tests for the fakes that the other test suites and the e2e run depend on."""

import threading

import pytest

from app.contracts.errors import LlmRateLimited
from app.contracts.schemas import (
    LlmMessage,
    LlmResponse,
    ProductCard,
    ProductGroup,
    SearchFilters,
    SearchQuery,
    SearchResult,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from app.testing import fakes
from app.testing.fakes import (
    FailingShoppingAgent,
    FakeCatalog,
    FakeShoppingAgent,
    RuleBasedFakeLlm,
    ScriptedLlmClient,
    load_fixture_products,
)

SEARCH_TOOL = ToolSpec(
    name="search_products",
    description="Search the catalog",
    parameters={"type": "object", "properties": {"keywords": {"type": "array"}}},
)


def _ids(result: SearchResult) -> list[int]:
    return [p.id for p in result.products]


# ---------- fixture ----------
def test_fixture_meets_contract() -> None:
    products = load_fixture_products()
    assert 15 <= len(products) <= 20
    assert len({p.id for p in products}) == len(products)

    by_title = {p.title: p for p in products}
    airpods = by_title["Apple AirPods Max Silver"]
    assert airpods.category == "mobile-accessories"
    assert airpods.price == 549.99
    assert "over-ear headphones" in airpods.tags

    def in_category(slug: str) -> list[float]:
        return [p.price for p in products if p.category == slug]

    assert len(in_category("laptops")) >= 2
    assert len(in_category("smartphones")) >= 2
    assert len(in_category("mens-shoes")) == 2
    assert len([price for price in in_category("groceries") if price < 5]) >= 3
    assert len([p for p in products if p.rating is None]) == 1
    assert all(p.thumbnail.startswith("https://") for p in products)
    assert all(p.tags for p in products), "every fixture product keeps its real DummyJSON tags"


# ---------- FakeCatalog ----------
async def test_fake_catalog_keyword_matches_title_description_category_brand_or_tags() -> None:
    catalog = FakeCatalog()
    assert 101 in _ids(await catalog.search(SearchQuery(keywords=["AirPods"])))  # title
    assert 101 in _ids(await catalog.search(SearchQuery(keywords=["noise"])))  # description
    laptops = await catalog.search(SearchQuery(keywords=["LAPTOPS"]))  # category
    assert {p.category for p in laptops.products} >= {"laptops"}
    assert 107 in _ids(await catalog.search(SearchQuery(keywords=["beats"])))  # brand
    assert 100 in _ids(await catalog.search(SearchQuery(keywords=["earphones"])))  # tags only


async def test_fake_catalog_any_word_of_three_letters_matches() -> None:
    catalog = FakeCatalog()
    hits = await catalog.search(SearchQuery(keywords=["zzzz shoes"]))
    assert hits.products
    assert all(
        "shoe" in " ".join([p.title, p.description, p.category, *p.tags]).lower()
        for p in hits.products
    )
    assert await catalog.search(SearchQuery(keywords=["a an to"])) == SearchResult(
        products=[], total_matches=0
    )
    assert await catalog.search(SearchQuery(keywords=["qwertyuiop"])) == SearchResult(
        products=[], total_matches=0
    )


async def test_fake_catalog_keywords_are_or_merged_first_seen_and_deduped() -> None:
    catalog = FakeCatalog()
    result = await catalog.search(SearchQuery(keywords=["earphones", "headphones", "airpods"]))
    # earphones -> 100, 107; headphones -> 101; airpods -> 101, 100 (both seen already)
    assert _ids(result) == [100, 107, 101]
    assert result.total_matches == 3


async def test_fake_catalog_category_keyword_ignores_the_category_name() -> None:
    catalog = FakeCatalog()
    # Inside a category a keyword is looked for in title, description, brand or tags only.
    in_category = await catalog.search(SearchQuery(category="groceries", keywords=["groceries"]))
    assert _ids(in_category) == [16, 21, 30, 42, 17]  # nothing removed, fixture order
    assert in_category.keyword_matches == []
    # Without a category the slug counts, standing in for DummyJSON's search.
    anywhere = await catalog.search(SearchQuery(keywords=["groceries"]))
    assert {p.category for p in anywhere.products} == {"groceries"}


async def test_fake_catalog_category_keywords_rank_matches_first() -> None:
    result = await FakeCatalog().search(
        SearchQuery(category="mobile-accessories", keywords=["apple"])
    )
    assert _ids(result) == [101, 100, 104, 107, 111]  # matches, then the rest; fixture order
    assert result.keyword_matches == [101, 100, 104]


async def test_fake_catalog_category_keywords_ignore_singular_and_plural() -> None:
    result = await FakeCatalog().search(SearchQuery(category="mens-shoes", keywords=["shoe"]))
    assert result.keyword_matches == [88, 90]  # tags "athletic shoes", "casual shoes"
    plural = await FakeCatalog().search(
        SearchQuery(category="mobile-accessories", keywords=["earphone", "chargers"])
    )
    assert plural.keyword_matches == [100, 107, 104]


async def test_fake_catalog_keyword_only_hits_are_all_keyword_matches() -> None:
    result = await FakeCatalog().search(SearchQuery(keywords=["earphones"]))
    assert result.keyword_matches == _ids(result) == [100, 107]


async def test_fake_catalog_combines_keywords_and_filters() -> None:
    hits = await FakeCatalog().search(
        SearchQuery(keywords=["headphones", "earphones"], max_price=600, sort_by="price_desc")
    )
    assert _ids(hits) == [101, 100, 107]
    assert all(p.price <= 600 for p in hits.products)


async def test_fake_catalog_groceries_under_five() -> None:
    hits = await FakeCatalog().search(SearchQuery(category="groceries", max_price=5))
    assert len(hits.products) >= 3
    assert all(p.price <= 5 for p in hits.products)


async def test_fake_catalog_total_matches_counts_before_the_limit() -> None:
    result = await FakeCatalog().search(SearchQuery(category="groceries", limit=2))
    assert len(result.products) == 2
    assert result.total_matches == 5


async def test_fake_catalog_records_searches_and_returns_copies() -> None:
    catalog = FakeCatalog()
    first = await catalog.search(SearchQuery(category="laptops"))
    first.products[0].title = "changed"
    again = await catalog.search(SearchQuery(category="laptops"))
    assert again.products[0].title != "changed"
    assert [q.category for q in catalog.search_calls] == ["laptops", "laptops"]


async def test_fake_catalog_reads_the_fixture_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    threads: list[threading.Thread] = []

    def tracking_loader() -> list[ProductCard]:
        threads.append(threading.current_thread())
        return load_fixture_products()

    monkeypatch.setattr(fakes, "load_fixture_products", tracking_loader)
    catalog = FakeCatalog()
    assert threads == [], "the constructor must not read the file"
    await catalog.list_categories()
    await catalog.search(SearchQuery(category="laptops"))
    assert len(threads) == 1, "read once"
    assert threads[0] is not threading.current_thread()


async def test_fake_catalog_with_given_products_never_reads_the_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_loader() -> list[ProductCard]:
        raise AssertionError("fixture read")

    monkeypatch.setattr(fakes, "load_fixture_products", failing_loader)
    product = ProductCard(
        id=1, title="Thing", description="A thing.", price=1, thumbnail="https://x", category="c"
    )
    catalog = FakeCatalog([product])
    assert await catalog.list_categories() == ["c"]


async def test_fake_catalog_rating_desc_puts_unrated_last() -> None:
    hits = await FakeCatalog().search(
        SearchQuery(category="mobile-accessories", sort_by="rating_desc")
    )
    assert hits.products[-1].rating is None
    assert all(p.rating is not None for p in hits.products[:-1])


# ---------- agents ----------
async def test_fake_agent_flight_is_text_only() -> None:
    catalog = FakeCatalog()
    reply = await FakeShoppingAgent(catalog).respond(history=[], user_text="A flight to Tokyo")
    assert reply.content
    assert reply.groups == []
    assert catalog.search_calls == []


async def test_fake_agent_searches_and_returns_one_group_with_its_filters() -> None:
    catalog = FakeCatalog()
    reply = await FakeShoppingAgent(catalog).respond(history=[], user_text="headphones")
    [group] = reply.groups
    assert group.label == "headphones"
    assert 101 in {p.id for p in group.products}
    assert group.filters == SearchFilters(keywords=["headphones"])
    assert catalog.search_calls[0].keywords == ["headphones"]
    assert reply.tool_calls[0].name == "search_products"
    assert reply.tool_calls[0].arguments == {"keywords": ["headphones"]}


async def test_fake_agent_no_match_returns_an_empty_group() -> None:
    reply = await FakeShoppingAgent(FakeCatalog()).respond(history=[], user_text="qwertyuiop")
    assert reply.content
    assert reply.groups == [
        ProductGroup(
            label="qwertyuiop", products=[], filters=SearchFilters(keywords=["qwertyuiop"])
        )
    ]


async def test_fake_agent_cuts_long_text_to_one_keyword() -> None:
    catalog = FakeCatalog()
    text = "please find me some really nice wireless headphones today"
    reply = await FakeShoppingAgent(catalog).respond(history=[], user_text=text)
    [keyword] = catalog.search_calls[0].keywords
    assert len(keyword) <= 40
    assert text.startswith(keyword)
    assert reply.groups[0].label == text


async def test_failing_agent_raises_given_error() -> None:
    error = LlmRateLimited()
    with pytest.raises(LlmRateLimited) as caught:
        await FailingShoppingAgent(error).respond(history=[], user_text="hi")
    assert caught.value is error


# ---------- ScriptedLlmClient ----------
async def test_scripted_client_returns_in_order_and_records_calls() -> None:
    first = LlmResponse(
        tool_calls=[ToolCall(id="c1", name="search_products", arguments={"keywords": ["x"]})]
    )
    second = LlmResponse(text="done")
    client = ScriptedLlmClient([first, second])
    messages = [LlmMessage(role="user", text="hello")]

    assert await client.generate(system="sys", messages=messages, tools=[SEARCH_TOOL]) == first
    messages.append(LlmMessage(role="assistant", text="later mutation"))
    assert await client.generate(system="sys2", messages=messages, tools=[]) == second

    assert len(client.calls) == 2
    assert client.calls[0].system == "sys"
    assert [m.text for m in client.calls[0].messages] == ["hello"]
    assert client.calls[0].tools == [SEARCH_TOOL]
    assert client.calls[1].system == "sys2"
    assert len(client.calls[1].messages) == 2
    assert client.calls[1].tools == []


async def test_scripted_client_raises_when_out_of_responses() -> None:
    client = ScriptedLlmClient([LlmResponse(text="only one")])
    await client.generate(system="s", messages=[], tools=[])
    with pytest.raises(AssertionError):
        await client.generate(system="s", messages=[], tools=[])
    assert len(client.calls) == 2


# ---------- RuleBasedFakeLlm ----------
def _search_call(call_id: str) -> LlmMessage:
    return LlmMessage(
        role="assistant",
        tool_calls=[ToolCall(id=call_id, name="search_products", arguments={"keywords": ["x"]})],
    )


def _search_result(call_id: str, search_id: str, ids: list[int]) -> LlmMessage:
    """A `search_products` result as the agent sends it (with a `search_id`)."""
    return LlmMessage(
        role="tool",
        tool_results=[
            ToolResult(
                call_id=call_id,
                name="search_products",
                content={
                    "search_id": search_id,
                    "total_matches": len(ids),
                    "returned": len(ids),
                    "truncated": False,
                    "products": [{"id": i} for i in ids],
                },
            )
        ],
    )


async def test_rule_based_llm_flight_is_text_only() -> None:
    llm = RuleBasedFakeLlm()
    response = await llm.generate(
        system="s", messages=[LlmMessage(role="user", text="Book a FLIGHT")], tools=[SEARCH_TOOL]
    )
    assert response.text
    assert response.tool_calls == []


async def test_rule_based_llm_declares_and_searches_first_with_keywords() -> None:
    llm = RuleBasedFakeLlm()
    response = await llm.generate(
        system="s", messages=[LlmMessage(role="user", text="headphones")], tools=[SEARCH_TOOL]
    )
    assert response.text is None
    [declare, call] = response.tool_calls
    assert declare.name == "declare_requests"
    assert declare.arguments == {"requests": [{"id": "r1", "label": "headphones"}]}
    assert call.name == "search_products"
    assert call.arguments == {"request_id": "r1", "keywords": ["headphones"]}
    assert call.id and declare.id and call.id != declare.id


async def test_rule_based_llm_adds_a_related_search_for_alternatives() -> None:
    llm = RuleBasedFakeLlm()
    response = await llm.generate(
        system="s",
        messages=[LlmMessage(role="user", text="laptop alternatives")],
        tools=[SEARCH_TOOL],
    )
    names = [c.name for c in response.tool_calls]
    assert names == ["declare_requests", "search_products", "search_products"]
    related = response.tool_calls[2].arguments
    assert related == {"request_id": "r1", "keywords": ["laptop alternatives"], "related": True}


async def test_rule_based_llm_labels_a_related_search_group() -> None:
    llm = RuleBasedFakeLlm()
    messages = [
        LlmMessage(role="user", text="laptop alternatives"),
        _search_call("c1"),
        _search_result("c1", "s1", [78]),
        LlmMessage(
            role="tool",
            tool_results=[
                ToolResult(
                    call_id="c2",
                    name="search_products",
                    content={"search_id": "s2", "related": True, "products": [{"id": 80}]},
                )
            ],
        ),
    ]
    response = await llm.generate(system="s", messages=messages, tools=[SEARCH_TOOL])
    [show] = response.tool_calls
    assert show.arguments["groups"] == [
        {"label": "laptop alternatives", "search_id": "s1"},
        {"label": "Similar to laptop alternatives", "search_id": "s2"},
    ]


async def test_rule_based_llm_shows_one_group_per_search_of_this_turn() -> None:
    llm = RuleBasedFakeLlm()
    messages = [
        # An earlier turn: its search must not be reused.
        LlmMessage(role="user", text="laptops"),
        _search_call("old"),
        _search_result("old", "s1", [78]),
        LlmMessage(role="assistant", text="Here are laptops."),
        # This turn: s3 comes back twice (a repeated search returns the same id).
        LlmMessage(role="user", text="headphones"),
        _search_call("c1"),
        _search_result("c1", "s2", [101, 100]),
        _search_result("c2", "s3", [107]),
        _search_result("c3", "s3", [107]),
    ]
    response = await llm.generate(system="s", messages=messages, tools=[SEARCH_TOOL])
    [call] = response.tool_calls
    assert call.name == "show_results"
    assert call.arguments["groups"] == [
        {"label": "headphones", "search_id": "s2"},
        {"label": "headphones", "search_id": "s3"},
    ]
    assert isinstance(call.arguments["message"], str) and call.arguments["message"]


async def test_rule_based_llm_still_shows_a_search_with_no_results() -> None:
    llm = RuleBasedFakeLlm()
    messages = [
        LlmMessage(role="user", text="qwertyuiop"),
        _search_call("c1"),
        _search_result("c1", "s1", []),
    ]
    response = await llm.generate(system="s", messages=messages, tools=[SEARCH_TOOL])
    [call] = response.tool_calls
    assert call.name == "show_results"
    assert call.arguments["groups"] == [{"label": "qwertyuiop", "search_id": "s1"}]
    assert "no products" in call.arguments["message"]


async def test_rule_based_llm_failed_search_ends_with_text() -> None:
    llm = RuleBasedFakeLlm()
    messages = [
        LlmMessage(role="user", text="headphones"),
        _search_call("c1"),
        LlmMessage(
            role="tool",
            tool_results=[
                ToolResult(
                    call_id="c1", name="search_products", content={"error": "bad"}, is_error=True
                )
            ],
        ),
    ]
    response = await llm.generate(system="s", messages=messages, tools=[SEARCH_TOOL])
    assert response.text
    assert response.tool_calls == []


async def test_rule_based_llm_rejected_show_results_ends_with_text() -> None:
    llm = RuleBasedFakeLlm()
    messages = [
        LlmMessage(role="user", text="headphones"),
        _search_call("c1"),
        _search_result("c1", "s1", [101]),
        LlmMessage(
            role="tool",
            tool_results=[
                ToolResult(
                    call_id="c2", name="show_results", content={"error": "bad"}, is_error=True
                )
            ],
        ),
    ]
    response = await llm.generate(system="s", messages=messages, tools=[SEARCH_TOOL])
    assert response.text
    assert response.tool_calls == []


async def test_rule_based_llm_is_deterministic() -> None:
    messages = [LlmMessage(role="user", text="headphones")]
    a = await RuleBasedFakeLlm().generate(system="s", messages=messages, tools=[])
    b = await RuleBasedFakeLlm().generate(system="s", messages=messages, tools=[])
    assert a == b
