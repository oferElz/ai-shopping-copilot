"""`product_filter` rules: pure functions, hand-made products."""

import pytest

from app.catalog import product_filter
from app.contracts.schemas import ProductCard, SearchQuery, SearchResult, SortOption


def card(pid: int, price: float, rating: float | None = 4.0, title: str = "") -> ProductCard:
    return ProductCard(
        id=pid,
        title=title or f"Product {pid}",
        description="desc",
        price=price,
        thumbnail=f"https://img.test/{pid}.webp",
        category="cat",
        rating=rating,
    )


def ids(result: SearchResult | list[ProductCard]) -> list[int]:
    products = result.products if isinstance(result, SearchResult) else result
    return [p.id for p in products]


# ---------- price ----------
def test_price_equal_to_max_price_is_included() -> None:
    products = [card(1, 99.99), card(2, 100.0), card(3, 100.01)]
    result = product_filter.apply(products, SearchQuery(max_price=100.0))
    assert ids(result) == [1, 2]


def test_max_price_zero_keeps_only_free_products() -> None:
    result = product_filter.apply([card(1, 0.0), card(2, 0.01)], SearchQuery(max_price=0))
    assert ids(result) == [1]


def test_no_max_price_keeps_everything() -> None:
    products = [card(1, 1.0), card(2, 10_000.0)]
    assert ids(product_filter.apply(products, SearchQuery())) == [1, 2]


# ---------- rating ----------
def test_min_rating_is_inclusive() -> None:
    products = [card(1, 1, rating=3.99), card(2, 1, rating=4.0), card(3, 1, rating=4.5)]
    assert ids(product_filter.apply(products, SearchQuery(min_rating=4.0))) == [2, 3]


def test_min_rating_excludes_products_without_rating() -> None:
    products = [card(1, 1, rating=None), card(2, 1, rating=0.0)]
    assert ids(product_filter.apply(products, SearchQuery(min_rating=0))) == [2]


def test_without_min_rating_unrated_products_stay() -> None:
    products = [card(1, 1, rating=None), card(2, 1, rating=2.0)]
    assert ids(product_filter.apply(products, SearchQuery())) == [1, 2]


def test_price_and_rating_combine() -> None:
    products = [card(1, 50, 4.8), card(2, 150, 4.9), card(3, 40, 3.0), card(4, 60, None)]
    query = SearchQuery(max_price=100, min_rating=4.5)
    assert ids(product_filter.apply(products, query)) == [1]


# ---------- sort ----------
UNSORTED = [card(1, 30, 4.1), card(2, 10, 4.9), card(3, 20, 3.5)]


def test_relevance_keeps_api_order() -> None:
    assert ids(product_filter.apply(UNSORTED, SearchQuery(sort_by="relevance"))) == [1, 2, 3]


def test_price_asc() -> None:
    assert ids(product_filter.apply(UNSORTED, SearchQuery(sort_by="price_asc"))) == [2, 3, 1]


def test_price_desc() -> None:
    assert ids(product_filter.apply(UNSORTED, SearchQuery(sort_by="price_desc"))) == [1, 3, 2]


def test_rating_desc() -> None:
    assert ids(product_filter.apply(UNSORTED, SearchQuery(sort_by="rating_desc"))) == [2, 1, 3]


def test_rating_desc_puts_unrated_last() -> None:
    products = [card(1, 1, None), card(2, 1, 1.0), card(3, 1, 5.0)]
    assert ids(product_filter.apply(products, SearchQuery(sort_by="rating_desc"))) == [3, 2, 1]


@pytest.mark.parametrize("sort_by", ["price_asc", "price_desc"])
def test_price_sorts_are_stable(sort_by: SortOption) -> None:
    # Same price: the API order (5, 6, 7) must survive in both directions.
    products = [card(5, 10), card(1, 1), card(6, 10), card(9, 99), card(7, 10)]
    result = ids(product_filter.apply(products, SearchQuery(sort_by=sort_by, limit=20)))
    tied = [pid for pid in result if pid in (5, 6, 7)]
    assert tied == [5, 6, 7]


def test_rating_sort_is_stable() -> None:
    products = [
        card(5, 1, 4.0),
        card(1, 1, 5.0),
        card(6, 1, 4.0),
        card(8, 1, None),
        card(7, 1, 4.0),
    ]
    result = ids(product_filter.apply(products, SearchQuery(sort_by="rating_desc")))
    assert result == [1, 5, 6, 7, 8]


# ---------- dedupe and limit ----------
def test_dedupe_keeps_first_occurrence() -> None:
    products = [card(1, 10, title="first"), card(2, 20), card(1, 10, title="second")]
    result = product_filter.apply(products, SearchQuery())
    assert ids(result) == [1, 2]
    assert result.products[0].title == "first"
    assert result.total_matches == 2


def test_limit_cuts_after_sorting() -> None:
    products = [card(i, price=100 - i) for i in range(1, 11)]
    result = product_filter.apply(products, SearchQuery(sort_by="price_asc", limit=3))
    assert ids(result) == [10, 9, 8]


def test_total_matches_counts_unique_filtered_products_before_the_limit() -> None:
    products = [card(i, price=i) for i in range(1, 41)] + [card(1, price=1)]
    result = product_filter.apply(products, SearchQuery(max_price=35, limit=30))
    assert len(result.products) == 30
    assert result.total_matches == 35


def test_default_limit_keeps_more_than_eight() -> None:
    products = [card(i, price=i) for i in range(1, 10)]
    result = product_filter.apply(products, SearchQuery())
    assert ids(result) == list(range(1, 10))
    assert result.total_matches == 9


def test_limit_counts_unique_products() -> None:
    products = [card(1, 1), card(1, 1), card(2, 1), card(3, 1)]
    assert ids(product_filter.apply(products, SearchQuery(limit=2))) == [1, 2]


def test_empty_input() -> None:
    result = product_filter.apply([], SearchQuery(max_price=10, sort_by="price_asc"))
    assert result == SearchResult(products=[], total_matches=0)


def test_unique_by_id_keeps_first_and_order() -> None:
    products = [card(3, 1, title="a"), card(1, 1), card(3, 1, title="b"), card(2, 1)]
    unique = product_filter.unique_by_id(products)
    assert ids(unique) == [3, 1, 2]
    assert unique[0].title == "a"


# ---------- keyword matches ----------
def test_keyword_matches_are_narrowed_to_the_returned_products_in_their_order() -> None:
    products = [card(1, 50), card(2, 5), card(3, 20), card(4, 500)]
    query = SearchQuery(max_price=100, sort_by="price_asc", limit=2)
    result = product_filter.apply(products, query, keyword_matches={1, 3, 4})
    assert ids(result) == [2, 3]
    assert result.keyword_matches == [3]  # 1 was cut by the limit, 4 by the price


def test_no_keyword_matches_by_default() -> None:
    assert product_filter.apply([card(1, 5)], SearchQuery()).keyword_matches == []
