"""`ProductCatalog` backed by the DummyJSON Products API (https://dummyjson.com/docs/products)."""

import asyncio
import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from app.catalog import product_filter
from app.config import Settings
from app.contracts import keywords as keyword_rule
from app.contracts.errors import CatalogUnavailable
from app.contracts.schemas import ProductCard, SearchQuery, SearchResult

if TYPE_CHECKING:
    from app.contracts.protocols import ProductCatalog

logger = logging.getLogger(__name__)

# Only the fields a `ProductCard` needs (DummyJSON always adds `id`).
CARD_FIELDS = ("title", "description", "price", "thumbnail", "category", "brand", "rating", "tags")

# Read through the module so tests can patch the clock.
_monotonic = time.monotonic


class DummyJsonCatalog:
    """Turns a `SearchQuery` into real DummyJSON products.

    Candidates:
    - `category` (with or without keywords) → `/products/category/{slug}`, every product of it.
      Keywords never remove a product there: the products that mention one (title,
      description, brand or tags; singular or plural) come first, then the rest, both in
      catalog order (`app.contracts.keywords`);
    - keywords only → one `/products/search?q=<keyword>` per keyword, run concurrently, merged
      in first-seen order; every hit counts as a keyword match;
    - neither → `/products`.

    Every request sends `limit=0` (all matches), so `product_filter` sees every candidate before
    it filters, sorts, counts `total_matches` and cuts to `limit`.
    """

    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        self._http = http
        self._base_url = settings.dummyjson_base_url
        self._timeout = settings.http_timeout_seconds
        self._cache_ttl = settings.category_cache_ttl_seconds
        self._categories: list[str] | None = None
        self._categories_expire_at = 0.0
        self._categories_lock = asyncio.Lock()

    # ---------- Categories ----------
    async def list_categories(self) -> list[str]:
        cached = self._fresh_categories()
        if cached is not None:
            return cached
        async with self._categories_lock:
            # Another caller may have filled the cache while we waited for the lock.
            cached = self._fresh_categories()
            if cached is not None:
                return cached
            data = await self._get_json("/products/category-list", {})
            categories = _parse_categories(data)
            self._categories = categories
            self._categories_expire_at = _monotonic() + self._cache_ttl
            return list(categories)

    def _fresh_categories(self) -> list[str] | None:
        if self._categories is not None and _monotonic() < self._categories_expire_at:
            return list(self._categories)
        return None

    # ---------- Search ----------
    async def search(self, query: SearchQuery) -> SearchResult:
        matched: set[int] = set()
        if query.category is not None:
            path = f"/products/category/{quote(query.category, safe='')}"
            in_category = _to_cards(await self._get_products(path, {}, missing_is_empty=True))
            cards, matched = keyword_rule.rank_by_keywords(in_category, query.keywords)
        elif query.keywords:
            cards = await self._search_keywords(query.keywords)
            matched = {card.id for card in cards}
        else:
            cards = _to_cards(await self._get_products("/products", {}))
        return product_filter.apply(cards, query, matched)

    async def _search_keywords(self, keywords: Sequence[str]) -> list[ProductCard]:
        """One search request per keyword, all at once. All hits of the 1st keyword come
        first, then the new hits of the 2nd, … (`product_filter` removes the repeats)."""
        pages = await asyncio.gather(
            *(self._get_products("/products/search", {"q": keyword}) for keyword in keywords),
            return_exceptions=True,
        )
        # Every request has finished (none is left running): raise the first failure in
        # keyword order.
        cards: list[ProductCard] = []
        for page in pages:
            if isinstance(page, BaseException):
                raise page
            cards.extend(_to_cards(page))
        return cards

    async def _get_products(
        self, path: str, params: dict[str, str], *, missing_is_empty: bool = False
    ) -> list[dict[str, Any]]:
        all_params = {**params, "limit": "0", "select": ",".join(CARD_FIELDS)}
        data = await self._get_json(path, all_params, missing_is_empty=missing_is_empty)
        if data is None:
            return []
        products = data.get("products") if isinstance(data, dict) else None
        if not isinstance(products, list):
            logger.error("DummyJSON %s returned no product list", path)
            raise CatalogUnavailable()
        return [item for item in products if isinstance(item, dict)]

    # ---------- HTTP ----------
    async def _get_json(
        self, path: str, params: dict[str, str], *, missing_is_empty: bool = False
    ) -> Any:
        """GET and decode JSON. Returns None for a 404 when `missing_is_empty` is set.
        Every failure (timeout, connection, non-2xx, bad JSON) becomes `CatalogUnavailable`."""
        url = f"{self._base_url}{path}"
        try:
            response = await self._http.get(url, params=params, timeout=self._timeout)
        except httpx.TimeoutException as exc:
            logger.warning("DummyJSON timeout on %s: %r", path, exc)
            raise CatalogUnavailable() from exc
        except httpx.HTTPError as exc:
            logger.warning("DummyJSON request failed on %s: %r", path, exc)
            raise CatalogUnavailable() from exc
        if response.status_code == httpx.codes.NOT_FOUND and missing_is_empty:
            return None
        if not response.is_success:
            logger.warning("DummyJSON %s answered HTTP %d", path, response.status_code)
            raise CatalogUnavailable()
        try:
            return response.json()
        except ValueError as exc:
            logger.warning("DummyJSON %s returned invalid JSON", path)
            raise CatalogUnavailable() from exc


def _parse_categories(data: Any) -> list[str]:
    if not isinstance(data, list):
        logger.error("DummyJSON category list is not a list")
        raise CatalogUnavailable()
    slugs = (item.strip() for item in data if isinstance(item, str))
    return list(dict.fromkeys(slug for slug in slugs if slug))


def _to_cards(items: list[dict[str, Any]]) -> list[ProductCard]:
    cards: list[ProductCard] = []
    for item in items:
        try:
            cards.append(ProductCard.model_validate(_with_clean_tags(item)))
        except ValidationError as exc:
            logger.warning(
                "Skipping DummyJSON product %r: %d invalid field(s)",
                item.get("id"),
                exc.error_count(),
            )
    return cards


def _with_clean_tags(item: dict[str, Any]) -> dict[str, Any]:
    """Tags only help the model judge relevance: odd tags are dropped, never the product."""
    if "tags" not in item:
        return item
    tags = item["tags"]
    if isinstance(tags, list) and all(isinstance(tag, str) for tag in tags):
        return item
    clean = [tag for tag in tags if isinstance(tag, str)] if isinstance(tags, list) else []
    return {**item, "tags": clean}


if TYPE_CHECKING:

    def _static_protocol_check(catalog: DummyJsonCatalog) -> ProductCatalog:
        return catalog  # mypy proves DummyJsonCatalog implements ProductCatalog
