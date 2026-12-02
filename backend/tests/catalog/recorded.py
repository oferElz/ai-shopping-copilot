"""Real DummyJSON responses (recorded 2026-11-30 with `limit=0` and the card fields + tags),
served through respx like the real API. Used by the catalog tests and the agent's retrieval
regression tests.

No test touches the network: respx rejects any request that no route matches.
"""

import json
import re
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import respx

from app.config import Settings

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BASE_URL = "https://dummyjson.test"
# Built once: a new SSL context per client costs ~0.4 s on Windows. respx answers every
# request, so it is never used for a real handshake.
SSL_CONTEXT = ssl.create_default_context()

CATEGORY_FIXTURES = {
    "smartphones": "category_smartphones.json",
    "groceries": "category_groceries.json",
    "mobile-accessories": "category_mobile-accessories.json",
    "mens-shoes": "category_mens-shoes.json",
    "laptops": "category_laptops.json",
}
SEARCH_FIXTURES = {
    "headphones": "search_headphones.json",
    "laptop": "search_laptop.json",
    "earphones": "search_earphones.json",
    "earbuds": "search_earbuds.json",
    "sneakers": "search_sneakers.json",
}


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def empty_products() -> dict[str, Any]:
    # What the real API answers for an unknown category or a search with no match.
    return {"products": [], "total": 0, "skip": 0, "limit": 0}


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "dummyjson_base_url": BASE_URL,
        "http_timeout_seconds": 2.5,
        "category_cache_ttl_seconds": 3600,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def _category_response(request: httpx.Request, slug: str) -> httpx.Response:
    name = CATEGORY_FIXTURES.get(slug)
    return httpx.Response(200, json=load(name) if name else empty_products())


def _search_response(request: httpx.Request) -> httpx.Response:
    name = SEARCH_FIXTURES.get(request.url.params.get("q", "").lower())
    return httpx.Response(200, json=load(name) if name else empty_products())


@contextmanager
def recorded_dummyjson() -> Iterator[respx.MockRouter]:
    """A respx router that serves the recorded fixtures like the real API. Unknown categories
    and searches answer `200` with an empty list, as the real API does."""
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        router.get("/products/category-list", name="categories").respond(
            200, json=load("category_list.json")
        )
        router.get(
            url__regex=re.escape(BASE_URL) + r"/products/category/(?P<slug>[^/?]+)",
            name="category",
        ).mock(side_effect=_category_response)
        router.get("/products/search", name="search").mock(side_effect=_search_response)
        router.get("/products", name="all").respond(200, json=load("products_all.json"))
        yield router
