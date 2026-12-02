"""`ProductCatalogContract`: behavior every `ProductCatalog` must have.

Subclass it in a `test_*.py` file and override three fixtures:
- `catalog`;
- `sample_category`: a category with at least 3 products that all fit in one search (at most
  30, the largest `SearchQuery.limit`), with different prices and ratings. If one of them has
  no rating, the missing-rating rule is exercised too;
- `keyword_pair`: two single-word keywords that each match at least one product and together
  match at most 30, where the second one finds at least one product the first one doesn't (so
  the OR-merge is visible). Ideally they also share a product (so the dedupe is visible).
"""

import re

import pytest

from app.contracts.keywords import mentions_any, searchable_fields
from app.contracts.protocols import ProductCatalog
from app.contracts.schemas import ProductCard, SearchQuery, SearchResult, SortOption

MAX_LIMIT = 30  # the largest limit `SearchQuery` allows


def _ids(result: SearchResult) -> list[int]:
    return [p.id for p in result.products]


class ProductCatalogContract:
    @pytest.fixture
    def catalog(self) -> ProductCatalog:
        raise NotImplementedError

    @pytest.fixture
    def sample_category(self) -> str:
        raise NotImplementedError

    @pytest.fixture
    def keyword_pair(self) -> tuple[str, str]:
        raise NotImplementedError

    async def _all_in(self, catalog: ProductCatalog, category: str) -> list[ProductCard]:
        result = await catalog.search(SearchQuery(category=category, limit=MAX_LIMIT))
        assert len(result.products) >= 3, "sample_category needs at least 3 products"
        assert result.total_matches == len(result.products), (
            "sample_category must fit in one search (at most 30 products)"
        )
        return result.products

    async def _keyword_search(self, catalog: ProductCatalog, keyword: str) -> SearchResult:
        result = await catalog.search(SearchQuery(keywords=[keyword]))
        assert result.products, f"keyword_pair: {keyword!r} must match something"
        assert result.total_matches == len(result.products), (
            f"keyword_pair: {keyword!r} must match at most 30 products"
        )
        return result

    # ---------- categories ----------
    async def test_categories_are_unique_non_empty_strings(self, catalog: ProductCatalog) -> None:
        categories = await catalog.list_categories()
        assert categories
        assert all(isinstance(c, str) and c.strip() for c in categories)
        assert len(set(categories)) == len(categories)

    async def test_sample_category_is_listed(
        self, catalog: ProductCatalog, sample_category: str
    ) -> None:
        assert sample_category in await catalog.list_categories()

    async def test_category_filter(self, catalog: ProductCatalog, sample_category: str) -> None:
        products = await self._all_in(catalog, sample_category)
        assert all(p.category == sample_category for p in products)

    async def test_unknown_category_returns_empty(self, catalog: ProductCatalog) -> None:
        result = await catalog.search(SearchQuery(category="no-such-category-xyz"))
        assert result.products == []
        assert result.total_matches == 0

    # ---------- keywords ----------
    async def test_keywords_are_or_merged_in_first_seen_order(
        self, catalog: ProductCatalog, keyword_pair: tuple[str, str]
    ) -> None:
        first, second = keyword_pair
        a = _ids(await self._keyword_search(catalog, first))
        b = _ids(await self._keyword_search(catalog, second))
        assert set(b) - set(a), "keyword_pair: the second keyword must find something new"

        both = await catalog.search(SearchQuery(keywords=[first, second]))
        expected = a + [product_id for product_id in b if product_id not in a]
        assert len(expected) <= MAX_LIMIT, "keyword_pair must match at most 30 products together"
        assert both.total_matches == len(expected)
        assert _ids(both) == expected

    async def test_keyword_search_applies_filters_and_sort(
        self, catalog: ProductCatalog, keyword_pair: tuple[str, str]
    ) -> None:
        keywords = list(keyword_pair)
        everything = await catalog.search(SearchQuery(keywords=keywords))
        prices = sorted(p.price for p in everything.products)
        boundary = prices[len(prices) // 2]
        result = await catalog.search(
            SearchQuery(keywords=keywords, max_price=boundary, sort_by="price_desc")
        )
        assert result.products
        assert all(p.price <= boundary for p in result.products)
        assert [p.price for p in result.products] == sorted(
            (p.price for p in result.products), reverse=True
        )
        expected = {p.id for p in everything.products if p.price <= boundary}
        assert set(_ids(result)) == expected

    async def test_category_with_keyword_ranks_the_products_that_mention_it_first(
        self, catalog: ProductCatalog, sample_category: str
    ) -> None:
        """Keywords never remove a product from a category: the products that mention one
        (`app.contracts.keywords`) come first, then the rest, both in catalog order."""
        products = await self._all_in(catalog, sample_category)
        words = re.findall(r"[a-z]{4,}", products[-1].title.lower())
        assert words, "the last product of sample_category needs a title word of 4+ letters"
        word = words[0]
        result = await catalog.search(SearchQuery(category=sample_category, keywords=[word]))
        matched = [p.id for p in products if mentions_any([word], searchable_fields(p))]
        rest = [p.id for p in products if p.id not in matched]
        assert products[-1].id in matched
        assert rest, f"{word!r} must not match every product of sample_category"
        assert _ids(result) == matched + rest
        assert result.keyword_matches == matched
        assert result.total_matches == len(products)

    async def test_keyword_matches_of_keyword_only_and_plain_searches(
        self, catalog: ProductCatalog, sample_category: str, keyword_pair: tuple[str, str]
    ) -> None:
        by_keywords = await catalog.search(SearchQuery(keywords=list(keyword_pair)))
        assert by_keywords.keyword_matches == _ids(by_keywords)  # every hit is a match
        plain = await catalog.search(SearchQuery(category=sample_category))
        assert plain.keyword_matches == []

    # ---------- filters ----------
    async def test_max_price_is_inclusive(
        self, catalog: ProductCatalog, sample_category: str
    ) -> None:
        products = await self._all_in(catalog, sample_category)
        prices = sorted({p.price for p in products})
        boundary = prices[len(prices) // 2]
        result = await catalog.search(
            SearchQuery(category=sample_category, max_price=boundary, limit=MAX_LIMIT)
        )
        assert result.products
        assert all(p.price <= boundary for p in result.products)
        assert any(p.price == boundary for p in result.products), "max_price must be inclusive"
        expected = {p.id for p in products if p.price <= boundary}
        assert set(_ids(result)) == expected

    async def test_max_price_below_everything(
        self, catalog: ProductCatalog, sample_category: str
    ) -> None:
        products = await self._all_in(catalog, sample_category)
        cheapest = min(p.price for p in products)
        if cheapest == 0:
            pytest.skip("sample category has a free product")
        result = await catalog.search(
            SearchQuery(category=sample_category, max_price=cheapest / 2, limit=MAX_LIMIT)
        )
        assert result.products == []
        assert result.total_matches == 0

    async def test_min_rating_is_inclusive_and_excludes_missing(
        self, catalog: ProductCatalog, sample_category: str
    ) -> None:
        products = await self._all_in(catalog, sample_category)
        ratings = sorted({p.rating for p in products if p.rating is not None})
        assert ratings, "sample_category needs rated products"
        boundary = ratings[len(ratings) // 2]
        result = await catalog.search(
            SearchQuery(category=sample_category, min_rating=boundary, limit=MAX_LIMIT)
        )
        assert result.products
        assert all(p.rating is not None and p.rating >= boundary for p in result.products)
        assert any(p.rating == boundary for p in result.products), "min_rating must be inclusive"
        expected = {p.id for p in products if p.rating is not None and p.rating >= boundary}
        assert set(_ids(result)) == expected

    async def test_min_rating_zero_still_excludes_missing(
        self, catalog: ProductCatalog, sample_category: str
    ) -> None:
        result = await catalog.search(
            SearchQuery(category=sample_category, min_rating=0, limit=MAX_LIMIT)
        )
        assert result.products
        assert all(p.rating is not None for p in result.products)

    # ---------- limit and total_matches ----------
    async def test_limit(self, catalog: ProductCatalog, sample_category: str) -> None:
        await self._all_in(catalog, sample_category)
        one = await catalog.search(SearchQuery(category=sample_category, limit=1))
        two = await catalog.search(SearchQuery(category=sample_category, limit=2))
        assert len(one.products) == 1
        assert len(two.products) == 2

    async def test_total_matches_counts_before_the_limit(
        self, catalog: ProductCatalog, sample_category: str
    ) -> None:
        products = await self._all_in(catalog, sample_category)
        result = await catalog.search(SearchQuery(category=sample_category, limit=1))
        assert len(result.products) == 1
        assert result.total_matches == len(products)

    async def test_total_matches_is_never_below_the_returned_count(
        self, catalog: ProductCatalog, sample_category: str, keyword_pair: tuple[str, str]
    ) -> None:
        for query in (
            SearchQuery(category=sample_category, limit=2),
            SearchQuery(sort_by="price_asc"),
            SearchQuery(keywords=list(keyword_pair), limit=1),
            SearchQuery(category="no-such-category-xyz"),
        ):
            result = await catalog.search(query)
            assert result.total_matches >= len(result.products), query
            assert len(result.products) <= query.limit, query

    async def test_default_limit_is_the_maximum(self, catalog: ProductCatalog) -> None:
        assert SearchQuery().limit == MAX_LIMIT
        everything = await catalog.search(SearchQuery(sort_by="price_asc"))
        assert len(everything.products) == min(everything.total_matches, MAX_LIMIT)

    async def test_default_limit_keeps_a_nine_item_match(self, catalog: ProductCatalog) -> None:
        """No hidden cap: a match of 9 products shows all 9."""
        cheapest_first = await catalog.search(SearchQuery(sort_by="price_asc"))
        assert cheapest_first.total_matches >= 9, "the catalog needs at least 9 products"
        ninth_price = cheapest_first.products[8].price
        result = await catalog.search(SearchQuery(sort_by="price_asc", max_price=ninth_price))
        if result.total_matches > MAX_LIMIT:
            pytest.skip("too many products share the 9th lowest price")
        assert len(result.products) >= 9
        assert len(result.products) == result.total_matches

    # ---------- sorting and dedupe ----------
    @pytest.mark.parametrize("sort_by", ["relevance", "price_asc", "price_desc", "rating_desc"])
    async def test_sort_by(
        self, catalog: ProductCatalog, sample_category: str, sort_by: SortOption
    ) -> None:
        result = await catalog.search(
            SearchQuery(category=sample_category, sort_by=sort_by, limit=MAX_LIMIT)
        )
        assert len(result.products) >= 3
        prices = [p.price for p in result.products]
        if sort_by == "price_asc":
            assert prices == sorted(prices)
        elif sort_by == "price_desc":
            assert prices == sorted(prices, reverse=True)
        elif sort_by == "rating_desc":
            # Where unrated products go is not specified, so only the rated order is checked.
            rated = [p.rating for p in result.products if p.rating is not None]
            assert rated == sorted(rated, reverse=True)

    async def test_sort_applies_before_limit(
        self, catalog: ProductCatalog, sample_category: str
    ) -> None:
        products = await self._all_in(catalog, sample_category)
        cheapest = min(p.price for p in products)
        top = await catalog.search(
            SearchQuery(category=sample_category, sort_by="price_asc", limit=1)
        )
        assert [p.price for p in top.products] == [cheapest]

    async def test_unique_ids(
        self, catalog: ProductCatalog, sample_category: str, keyword_pair: tuple[str, str]
    ) -> None:
        for query in (
            SearchQuery(category=sample_category, limit=MAX_LIMIT),
            SearchQuery(sort_by="price_asc", limit=MAX_LIMIT),
            SearchQuery(keywords=list(keyword_pair)),
        ):
            result = await catalog.search(query)
            assert len(_ids(result)) == len(set(_ids(result)))
            assert len(result.products) <= query.limit
