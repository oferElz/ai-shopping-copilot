"""`DummyJsonCatalog` behavior: endpoint choice, mapping, domain cases, cache and errors."""

import asyncio
import logging
from typing import Any

import httpx
import pytest
import respx

from app.catalog import DummyJsonCatalog, dummyjson_catalog
from app.contracts.errors import CatalogUnavailable
from app.contracts.schemas import SearchQuery, SearchResult
from tests.catalog.recorded import BASE_URL, load, make_settings

CARD_SELECT = "title,description,price,thumbnail,category,brand,rating,tags"
AUDIO_SYNONYMS = ["headphones", "earphones", "earbuds"]
AUDIO_IDS = [100, 101, 107]  # Apple Airpods, Apple AirPods Max Silver, Beats Flex (catalog order)
SHOE_SYNONYMS = ["sneakers", "shoes", "trainers"]


def only_call(router: respx.MockRouter) -> httpx.Request:
    assert len(router.calls) == 1, [str(c.request.url) for c in router.calls]
    return router.calls.last.request


def params(request: httpx.Request) -> dict[str, str]:
    return dict(request.url.params)


def ids(result: SearchResult) -> list[int]:
    return [p.id for p in result.products]


def titles(result: SearchResult) -> list[str]:
    return [p.title for p in result.products]


# ---------- endpoint selection ----------
async def test_category_uses_category_endpoint(
    catalog: DummyJsonCatalog, dummyjson: respx.MockRouter
) -> None:
    await catalog.search(SearchQuery(category="smartphones", keywords=["   "]))
    request = only_call(dummyjson)
    assert request.method == "GET"
    assert request.url.path == "/products/category/smartphones"
    assert params(request) == {"limit": "0", "select": CARD_SELECT}


async def test_category_and_keywords_fetch_the_category_once(
    catalog: DummyJsonCatalog, dummyjson: respx.MockRouter
) -> None:
    await catalog.search(SearchQuery(category="smartphones", keywords=["samsung", "oppo"]))
    request = only_call(dummyjson)
    assert request.url.path == "/products/category/smartphones"
    assert params(request) == {"limit": "0", "select": CARD_SELECT}


async def test_one_keyword_uses_the_search_endpoint(
    catalog: DummyJsonCatalog, dummyjson: respx.MockRouter
) -> None:
    await catalog.search(SearchQuery(keywords=["  laptop  "], max_price=2000))
    request = only_call(dummyjson)
    assert request.url.path == "/products/search"
    assert params(request) == {"q": "laptop", "limit": "0", "select": CARD_SELECT}


async def test_each_keyword_gets_its_own_search_request(
    catalog: DummyJsonCatalog, dummyjson: respx.MockRouter
) -> None:
    await catalog.search(SearchQuery(keywords=AUDIO_SYNONYMS))
    requests = [call.request for call in dummyjson.calls]
    assert [r.url.path for r in requests] == ["/products/search"] * 3
    assert sorted(params(r)["q"] for r in requests) == sorted(AUDIO_SYNONYMS)
    assert all(params(r)["select"] == CARD_SELECT for r in requests)


async def test_keyword_requests_run_concurrently(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog
) -> None:
    """Each response waits until both requests have started: a sequential loop times out."""
    started: list[str] = []
    both_started = asyncio.Event()

    async def wait_for_both(request: httpx.Request) -> httpx.Response:
        started.append(request.url.params["q"])
        if len(started) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=2)
        name = {"headphones": "search_headphones.json", "earphones": "search_earphones.json"}
        return httpx.Response(200, json=load(name[request.url.params["q"]]))

    dummyjson.routes["search"].mock(side_effect=wait_for_both)
    result = await catalog.search(SearchQuery(keywords=["headphones", "earphones"]))
    assert sorted(started) == ["earphones", "headphones"]
    assert ids(result) == [101, 107]


@pytest.mark.parametrize("keywords", [[], [""], ["  ", ""]])
async def test_no_category_and_no_keywords_lists_all_products(
    catalog: DummyJsonCatalog, dummyjson: respx.MockRouter, keywords: list[str]
) -> None:
    await catalog.search(SearchQuery(keywords=keywords, sort_by="price_asc"))
    request = only_call(dummyjson)
    assert request.url.path == "/products"
    assert params(request) == {"limit": "0", "select": CARD_SELECT}


async def test_category_slug_is_url_encoded(
    catalog: DummyJsonCatalog, dummyjson: respx.MockRouter
) -> None:
    await catalog.search(SearchQuery(category="a/b c"))
    request = only_call(dummyjson)
    assert request.url.raw_path.startswith(b"/products/category/a%2Fb%20c")


async def test_categories_endpoint(catalog: DummyJsonCatalog, dummyjson: respx.MockRouter) -> None:
    categories = await catalog.list_categories()
    request = only_call(dummyjson)
    assert request.url.path == "/products/category-list"
    assert categories == load("category_list.json")


async def test_every_request_uses_the_configured_timeout(
    dummyjson: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    catalog = DummyJsonCatalog(http, make_settings(http_timeout_seconds=1.25))
    await catalog.list_categories()
    await catalog.search(SearchQuery(category="groceries"))
    await catalog.search(SearchQuery(keywords=["laptop", "earbuds"]))
    await catalog.search(SearchQuery(sort_by="price_desc"))
    assert len(dummyjson.calls) == 5
    for call in dummyjson.calls:
        timeout = call.request.extensions["timeout"]
        assert timeout == {"connect": 1.25, "read": 1.25, "write": 1.25, "pool": 1.25}


# ---------- keyword OR-merge ----------
async def test_keywords_merge_in_first_seen_order(catalog: DummyJsonCatalog) -> None:
    assert ids(await catalog.search(SearchQuery(keywords=["headphones", "earphones"]))) == [
        101,
        107,
    ]
    assert ids(await catalog.search(SearchQuery(keywords=["earphones", "headphones"]))) == [
        107,
        101,
    ]


async def test_keywords_that_find_the_same_product_are_deduped(
    catalog: DummyJsonCatalog,
) -> None:
    # Real data: "earphones" and "earbuds" both find only the Beats Flex (107).
    result = await catalog.search(SearchQuery(keywords=["earphones", "earbuds"]))
    assert ids(result) == [107]
    assert result.total_matches == 1


async def test_keyword_only_search_is_as_narrow_as_dummyjson(catalog: DummyJsonCatalog) -> None:
    """DummyJSON's own search misses "Apple Airpods" (100) for all three synonyms. This is why
    the agent prefers to search the category and pick the items (see the next test)."""
    result = await catalog.search(SearchQuery(keywords=AUDIO_SYNONYMS))
    assert ids(result) == [101, 107]
    assert result.keyword_matches == [101, 107]  # every keyword-only hit is a keyword match


async def test_without_keywords_nothing_is_a_keyword_match(catalog: DummyJsonCatalog) -> None:
    result = await catalog.search(SearchQuery(category="mens-shoes"))
    assert ids(result) == [88, 89, 90, 91, 92]
    assert result.keyword_matches == []


async def test_category_with_synonyms_ranks_every_audio_product_first(
    catalog: DummyJsonCatalog,
) -> None:
    """ "headphones under $600": the 3 audio products come first; the other 11 stay, so the
    model can still choose a product that uses none of the words."""
    result = await catalog.search(
        SearchQuery(category="mobile-accessories", keywords=AUDIO_SYNONYMS, max_price=600)
    )
    assert ids(result)[:3] == AUDIO_IDS  # catalog order among the matches
    assert result.keyword_matches == AUDIO_IDS
    assert result.total_matches == len(result.products) == 14  # nothing removed


async def test_keyword_filters_and_sort_apply_after_the_merge(catalog: DummyJsonCatalog) -> None:
    result = await catalog.search(
        SearchQuery(keywords=["headphones", "earphones"], max_price=100, sort_by="price_desc")
    )
    assert ids(result) == [107]
    assert result.total_matches == 1


# ---------- mapping ----------
async def test_maps_json_to_product_cards_with_tags(catalog: DummyJsonCatalog) -> None:
    [airpods] = (await catalog.search(SearchQuery(keywords=["headphones"]))).products
    assert airpods.model_dump() == {
        "id": 101,
        "title": "Apple AirPods Max Silver",
        "description": load("search_headphones.json")["products"][0]["description"],
        "price": 549.99,
        "thumbnail": "https://cdn.dummyjson.com/product-images/mobile-accessories/apple-airpods-max-silver/thumbnail.webp",
        "category": "mobile-accessories",
        "brand": "Apple",
        "rating": 3.47,
        "tags": ["electronics", "over-ear headphones"],
    }


async def test_products_without_brand_map_to_none(catalog: DummyJsonCatalog) -> None:
    result = await catalog.search(SearchQuery(category="groceries"))
    assert result.products
    assert all(p.brand is None for p in result.products)


@pytest.mark.parametrize(
    ("raw_tags", "expected"),
    [
        (None, []),
        ("not-a-list", []),
        (["ok", 7, None, "fine"], ["ok", "fine"]),
        ("absent", []),
    ],
)
async def test_odd_tags_are_cleaned_and_the_product_kept(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog, raw_tags: Any, expected: list[str]
) -> None:
    item = dict(load("search_laptop.json")["products"][0])
    if raw_tags == "absent":
        item.pop("tags")
    else:
        item["tags"] = raw_tags
    dummyjson.routes["search"].mock(return_value=httpx.Response(200, json={"products": [item]}))
    [card] = (await catalog.search(SearchQuery(keywords=["laptop"]))).products
    assert card.id == item["id"]
    assert card.tags == expected


async def test_invalid_items_are_skipped_and_logged(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog, caplog: pytest.LogCaptureFixture
) -> None:
    good = load("search_laptop.json")["products"][0]
    bad_price = {**good, "id": 9001, "price": -5}
    no_title = {k: v for k, v in good.items() if k != "title"} | {"id": 9002}
    payload = {"products": [bad_price, good, no_title, "junk"], "total": 4}
    dummyjson.routes["search"].mock(return_value=httpx.Response(200, json=payload))
    with caplog.at_level(logging.WARNING, logger=dummyjson_catalog.__name__):
        result = await catalog.search(SearchQuery(keywords=["laptop"]))
    assert ids(result) == [good["id"]]
    assert result.total_matches == 1
    assert "9001" in caplog.text and "9002" in caplog.text


# ---------- domain cases ----------
async def test_headphones_under_100_is_an_honest_empty_result(catalog: DummyJsonCatalog) -> None:
    # The only real "headphones" match is Apple AirPods Max Silver at $549.99.
    assert titles(await catalog.search(SearchQuery(keywords=["headphones"]))) == [
        "Apple AirPods Max Silver"
    ]
    result = await catalog.search(SearchQuery(keywords=["headphones"], max_price=100))
    assert result.products == []
    assert result.total_matches == 0


async def test_all_nine_smartphones_under_300_fit_in_one_search(
    catalog: DummyJsonCatalog,
) -> None:
    """A cap of 8 per search would hide the 9th match (Vivo V9)."""
    result = await catalog.search(SearchQuery(category="smartphones", max_price=300))
    assert len(result.products) == 9
    assert result.total_matches == 9
    assert "Vivo V9" in titles(result)
    assert all(p.price <= 300 for p in result.products)


async def test_total_matches_is_counted_before_the_limit(catalog: DummyJsonCatalog) -> None:
    result = await catalog.search(SearchQuery(category="smartphones", max_price=300, limit=3))
    assert len(result.products) == 3
    assert result.total_matches == 9


# ---------- category + keywords: keywords rank, they never remove ----------
async def test_sneakers_under_100_keeps_the_cleats_that_use_none_of_the_words(
    catalog: DummyJsonCatalog,
) -> None:
    """If keywords filtered the category, Nike Baseball Cleats (tags "footwear, sports
    cleats") would be dropped from "sneakers under $100"."""
    result = await catalog.search(
        SearchQuery(category="mens-shoes", keywords=SHOE_SYNONYMS, max_price=100)
    )
    assert titles(result) == ["Puma Future Rider Trainers", "Nike Baseball Cleats"]
    assert result.keyword_matches == [90]  # "trainers" in the title, "casual shoes" tag
    assert result.total_matches == 2


async def test_category_keywords_put_matches_first_then_the_rest_in_catalog_order(
    catalog: DummyJsonCatalog,
) -> None:
    result = await catalog.search(SearchQuery(category="smartphones", keywords=["vivo", "oppo"]))
    oppo_and_vivo = [125, 126, 127, 134, 135, 136]
    the_rest = [121, 122, 123, 124, 128, 129, 130, 131, 132, 133]
    assert ids(result) == oppo_and_vivo + the_rest
    assert result.keyword_matches == oppo_and_vivo
    assert result.total_matches == 16


async def test_a_brand_keyword_keeps_the_whole_category_with_the_brand_first(
    catalog: DummyJsonCatalog,
) -> None:
    """ "Samsung phones under $600": the model chooses the Samsung phones with product_ids."""
    result = await catalog.search(
        SearchQuery(category="smartphones", keywords=["samsung"], max_price=600)
    )
    assert titles(result)[:2] == ["Samsung Galaxy S7", "Samsung Galaxy S8"]
    assert result.keyword_matches == [131, 132]  # S10 costs $699.99
    assert len(result.products) == result.total_matches == 13
    assert all(p.price <= 600 for p in result.products)


async def test_a_plural_keyword_matches_singular_text(catalog: DummyJsonCatalog) -> None:
    """The Air Jordan (88) says only "sneaker". Substring matching alone found it for
    "sneaker" but not for "sneakers"; the singular form finds it for both."""
    plural = await catalog.search(SearchQuery(category="mens-shoes", keywords=["sneakers"]))
    singular = await catalog.search(SearchQuery(category="mens-shoes", keywords=["sneaker"]))
    assert plural.keyword_matches == singular.keyword_matches == [88, 91, 92]


async def test_a_sort_other_than_relevance_orders_the_whole_category(
    catalog: DummyJsonCatalog,
) -> None:
    result = await catalog.search(
        SearchQuery(category="mens-shoes", keywords=["sneakers"], sort_by="price_asc")
    )
    assert ids(result) == [89, 90, 92, 91, 88]  # $79.99 … $149.99, matches or not
    assert result.keyword_matches == [92, 91, 88]  # in the returned order


async def test_category_keywords_match_tags(catalog: DummyJsonCatalog) -> None:
    # Groceries tagged "fruits": the word "fruit" matches them through tags or text.
    result = await catalog.search(SearchQuery(category="groceries", keywords=["fruit"]))
    matched = {p.title for p in result.products if p.id in result.keyword_matches}
    assert {"Apple", "Kiwi", "Lemon", "Mulberry", "Strawberry"} <= matched
    assert "Beef Steak" not in matched
    assert "Beef Steak" in titles(result)  # kept, after the matches
    assert ids(result)[: len(matched)] == result.keyword_matches
    assert all(p.category == "groceries" for p in result.products)


def _plain_item(item_id: int, **fields: Any) -> dict[str, Any]:
    base = load("category_groceries.json")["products"][0]
    return {**base, "id": item_id, "title": "Item", "description": "Plain.", "tags": []} | fields


@pytest.mark.parametrize(
    "fields",
    [
        {"tags": ["organic"]},
        {"brand": "Organic Valley"},
        {"title": "Organic oats"},
        {"description": "Grown the organic way."},
    ],
    ids=["tag", "brand", "title", "description"],
)
async def test_category_keyword_matches_each_searchable_field(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog, fields: dict[str, Any]
) -> None:
    payload = {"products": [_plain_item(2, tags=["other"]), _plain_item(1, **fields)]}
    dummyjson.routes["category"].mock(return_value=httpx.Response(200, json=payload))
    result = await catalog.search(SearchQuery(category="groceries", keywords=["Organic"]))
    assert ids(result) == [1, 2]  # the match moves first; the other stays
    assert result.keyword_matches == [1]


async def test_category_keyword_does_not_match_the_category_slug(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog
) -> None:
    payload = {"products": [_plain_item(1, category="groceries")]}
    dummyjson.routes["category"].mock(return_value=httpx.Response(200, json=payload))
    result = await catalog.search(SearchQuery(category="groceries", keywords=["groceries"]))
    assert ids(result) == [1]
    assert result.keyword_matches == []


async def test_category_keywords_with_only_short_words_keep_the_catalog_order(
    catalog: DummyJsonCatalog,
) -> None:
    everything = await catalog.search(SearchQuery(category="smartphones"))
    short = await catalog.search(SearchQuery(category="smartphones", keywords=["5g", "x"]))
    assert ids(short) == ids(everything)
    assert short.keyword_matches == []


async def test_the_limit_cuts_non_matches_first(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog
) -> None:
    """No real category has more than 30 products today; if one grows, the keyword matches
    still reach the model because they come first."""
    items = [_plain_item(i) for i in range(1, 33)]
    items += [_plain_item(i, tags=["organic"]) for i in range(33, 36)]
    dummyjson.routes["category"].mock(return_value=httpx.Response(200, json={"products": items}))
    result = await catalog.search(SearchQuery(category="groceries", keywords=["organic"]))
    assert ids(result)[:3] == [33, 34, 35]
    assert len(result.products) == 30
    assert result.total_matches == 35
    assert result.keyword_matches == [33, 34, 35]


async def test_cheap_groceries_sorted_by_price(catalog: DummyJsonCatalog) -> None:
    result = await catalog.search(
        SearchQuery(category="groceries", max_price=5, sort_by="price_asc", limit=3)
    )
    assert [(p.title, p.price) for p in result.products] == [
        ("Lemon", 0.79),
        ("Green Chili Pepper", 0.99),
        ("Water", 0.99),
    ]
    assert result.total_matches > 3


async def test_filters_run_on_all_matches_not_one_page(catalog: DummyJsonCatalog) -> None:
    # The most expensive product overall is far down the list; limit=0 makes it reachable.
    all_products = load("products_all.json")["products"]
    priciest = max(all_products, key=lambda p: p["price"])
    result = await catalog.search(SearchQuery(sort_by="price_desc", limit=1))
    assert ids(result) == [priciest["id"]]
    assert result.total_matches == len(all_products)


# ---------- category cache ----------
class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(dummyjson_catalog, "_monotonic", fake)
    return fake


async def test_concurrent_first_calls_fetch_once(
    dummyjson: respx.MockRouter, http: httpx.AsyncClient, clock: FakeClock
) -> None:
    release = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await release.wait()
        return httpx.Response(200, json=load("category_list.json"))

    dummyjson.routes["categories"].mock(side_effect=slow)
    catalog = DummyJsonCatalog(http, make_settings())
    tasks = [asyncio.create_task(catalog.list_categories()) for _ in range(5)]
    await asyncio.sleep(0)
    release.set()
    results = await asyncio.gather(*tasks)
    assert dummyjson.routes["categories"].call_count == 1
    assert all(r == load("category_list.json") for r in results)


async def test_cache_is_used_until_ttl_then_refetched(
    dummyjson: respx.MockRouter, http: httpx.AsyncClient, clock: FakeClock
) -> None:
    catalog = DummyJsonCatalog(http, make_settings(category_cache_ttl_seconds=60))
    route = dummyjson.routes["categories"]
    await catalog.list_categories()
    clock.now += 59.9
    await catalog.list_categories()
    assert route.call_count == 1
    clock.now += 0.1
    await catalog.list_categories()
    assert route.call_count == 2


async def test_returned_list_is_a_copy(catalog: DummyJsonCatalog, clock: FakeClock) -> None:
    first = await catalog.list_categories()
    first.clear()
    assert await catalog.list_categories() == load("category_list.json")


async def test_failed_fetch_is_not_cached(
    dummyjson: respx.MockRouter, http: httpx.AsyncClient, clock: FakeClock
) -> None:
    route = dummyjson.routes["categories"]
    route.side_effect = [
        httpx.Response(500),
        httpx.Response(200, json=load("category_list.json")),
    ]
    catalog = DummyJsonCatalog(http, make_settings())
    with pytest.raises(CatalogUnavailable):
        await catalog.list_categories()
    assert await catalog.list_categories() == load("category_list.json")
    assert route.call_count == 2


async def test_categories_are_deduplicated_and_blank_entries_dropped(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog
) -> None:
    payload: list[Any] = ["beauty", " ", "beauty", 7, "laptops"]
    dummyjson.routes["categories"].mock(return_value=httpx.Response(200, json=payload))
    assert await catalog.list_categories() == ["beauty", "laptops"]


# ---------- errors ----------
SEARCHES = {
    "category": SearchQuery(category="smartphones"),
    "search": SearchQuery(keywords=["laptop"]),
    "all": SearchQuery(sort_by="price_asc"),
}


def failures() -> list[Any]:
    return [
        pytest.param(httpx.ReadTimeout("slow"), id="read-timeout"),
        pytest.param(httpx.ConnectTimeout("slow"), id="connect-timeout"),
        pytest.param(httpx.ConnectError("refused"), id="connect-error"),
        pytest.param(httpx.RemoteProtocolError("bad"), id="protocol-error"),
        pytest.param(httpx.Response(500), id="http-500"),
        pytest.param(httpx.Response(503), id="http-503"),
        pytest.param(httpx.Response(429), id="http-429"),
        pytest.param(httpx.Response(200, text="<html>not json"), id="bad-json"),
    ]


@pytest.mark.parametrize("route_name", list(SEARCHES))
@pytest.mark.parametrize("failure", failures())
async def test_search_failures_become_catalog_unavailable(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog, route_name: str, failure: Any
) -> None:
    dummyjson.routes[route_name].side_effect = [failure]
    with pytest.raises(CatalogUnavailable) as info:
        await catalog.search(SEARCHES[route_name])
    assert info.value.code == "catalog_unavailable"
    assert info.value.http_status == 503


async def test_one_failed_keyword_request_fails_the_search_after_all_finish(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog
) -> None:
    finished: list[str] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        keyword = request.url.params["q"]
        if keyword == "earphones":
            raise httpx.ConnectError("refused")
        await asyncio.sleep(0.01)  # the other request is still running when one fails
        finished.append(keyword)
        return httpx.Response(200, json=load("search_headphones.json"))

    dummyjson.routes["search"].mock(side_effect=respond)
    with pytest.raises(CatalogUnavailable):
        await catalog.search(SearchQuery(keywords=["headphones", "earphones"]))
    assert finished == ["headphones"]  # waited for, not left running in the background


@pytest.mark.parametrize("failure", failures())
async def test_category_list_failures_become_catalog_unavailable(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog, failure: Any
) -> None:
    dummyjson.routes["categories"].side_effect = [failure]
    with pytest.raises(CatalogUnavailable):
        await catalog.list_categories()


@pytest.mark.parametrize(
    ("route_name", "payload"),
    [
        ("categories", {"not": "a list"}),
        ("search", ["not", "a dict"]),
        ("all", {"items": []}),
    ],
)
async def test_unexpected_payload_shape_becomes_catalog_unavailable(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog, route_name: str, payload: Any
) -> None:
    dummyjson.routes[route_name].mock(return_value=httpx.Response(200, json=payload))
    with pytest.raises(CatalogUnavailable):
        if route_name == "categories":
            await catalog.list_categories()
        else:
            await catalog.search(SEARCHES[route_name])


async def test_category_404_returns_empty(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog
) -> None:
    dummyjson.routes["category"].mock(return_value=httpx.Response(404, json={"message": "x"}))
    result = await catalog.search(SearchQuery(category="gone", keywords=["phone"]))
    assert result.products == []
    assert result.total_matches == 0


async def test_404_on_search_is_still_an_error(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog
) -> None:
    dummyjson.routes["search"].mock(return_value=httpx.Response(404))
    with pytest.raises(CatalogUnavailable):
        await catalog.search(SearchQuery(keywords=["laptop"]))


async def test_unknown_category_returns_empty_like_the_real_api(
    catalog: DummyJsonCatalog,
) -> None:
    # Recorded live: an unknown slug answers 200 with an empty list.
    result = await catalog.search(SearchQuery(category="no-such-category-xyz"))
    assert result.products == []
    assert result.total_matches == 0


async def test_no_library_exception_leaks(
    dummyjson: respx.MockRouter, catalog: DummyJsonCatalog
) -> None:
    dummyjson.routes["all"].side_effect = [httpx.ReadTimeout("slow")]
    with pytest.raises(CatalogUnavailable) as info:
        await catalog.search(SearchQuery(sort_by="rating_desc"))
    assert not isinstance(info.value, httpx.HTTPError)
    assert info.value.message == CatalogUnavailable.default_message


async def test_requests_go_to_the_configured_base_url(
    catalog: DummyJsonCatalog, dummyjson: respx.MockRouter
) -> None:
    await catalog.list_categories()
    assert str(only_call(dummyjson).url).startswith(f"{BASE_URL}/products/")
