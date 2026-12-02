"""Schema rules: keywords, search results and old snapshots."""

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.contracts.errors import NotFound
from app.contracts.schemas import (
    MessageOut,
    ProductCard,
    ProductGroup,
    RequestLimits,
    SearchFilters,
    SearchQuery,
    SearchResult,
)


# ---------- SearchQuery ----------
def test_search_query_defaults() -> None:
    query = SearchQuery()
    assert query.keywords == []
    assert query.limit == 30
    assert query.sort_by == "relevance"


def test_keywords_are_stripped_and_empty_or_repeated_ones_dropped() -> None:
    query = SearchQuery(keywords=[" headphones ", "", "   ", "Earbuds", "HEADPHONES"])
    assert query.keywords == ["headphones", "Earbuds"]


def test_at_most_five_keywords_after_cleaning() -> None:
    five = ["a1", "b2", "c3", "d4", "e5"]
    assert SearchQuery(keywords=[*five, "", "A1"]).keywords == five
    with pytest.raises(ValidationError):
        SearchQuery(keywords=[*five, "f6"])


def test_keyword_length_is_1_to_40() -> None:
    assert SearchQuery(keywords=["x" * 40]).keywords == ["x" * 40]
    with pytest.raises(ValidationError):
        SearchQuery(keywords=["x" * 41])


@pytest.mark.parametrize("keywords", ["headphones", [1], None])
def test_keywords_must_be_a_list_of_strings(keywords: Any) -> None:
    with pytest.raises(ValidationError):
        SearchQuery(keywords=keywords)


@pytest.mark.parametrize("limit", [0, 31])
def test_limit_is_1_to_30(limit: int) -> None:
    with pytest.raises(ValidationError):
        SearchQuery(limit=limit)


def test_the_old_query_field_is_rejected() -> None:
    """`query` was replaced by `keywords`; passing it must fail, not search everything."""
    with pytest.raises(ValidationError):
        SearchQuery.model_validate({"query": "headphones"})


# ---------- SearchResult ----------
def test_search_result_total_cannot_be_negative() -> None:
    with pytest.raises(ValidationError):
        SearchResult(products=[], total_matches=-1)


# ---------- groups and snapshots ----------
OLD_CARD: dict[str, Any] = {
    "id": 101,
    "title": "Apple AirPods Max Silver",
    "description": "Premium over-ear headphones.",
    "price": 549.99,
    "thumbnail": "https://cdn.dummyjson.com/x/thumbnail.webp",
    "category": "mobile-accessories",
    "brand": "Apple",
    "rating": 3.47,
}


def test_a_snapshot_saved_before_round_2_still_loads() -> None:
    old_message = {
        "id": "m1",
        "chat_id": "c1",
        "role": "assistant",
        "content": "Here you go",
        "status": "completed",
        "groups": [{"label": "Headphones", "products": [OLD_CARD]}],
        "error_code": None,
        "created_at": datetime(2026, 11, 30, tzinfo=UTC).isoformat(),
    }
    message = MessageOut.model_validate(old_message)
    [group] = message.groups
    assert group.filters == SearchFilters()
    assert group.products[0].tags == []
    assert group.kind == "match"
    assert group.request_limits is None


def test_a_session_09_snapshot_without_kind_loads_as_a_match_group() -> None:
    group = ProductGroup.model_validate(
        {
            "label": "Phones under $300",
            "products": [{**OLD_CARD, "tags": []}],
            "filters": {"category": "smartphones", "max_price": 300},
        }
    )
    assert group.kind == "match"
    assert group.request_limits is None
    assert group.filters.max_price == 300


def test_a_related_group_round_trips_with_its_request_limits() -> None:
    group = ProductGroup(
        label="Laptops above $1,000",
        products=[ProductCard.model_validate(OLD_CARD)],
        kind="related",
        request_limits=RequestLimits(max_price=1000),
    )
    loaded = ProductGroup.model_validate_json(group.model_dump_json())
    assert loaded == group
    assert loaded.kind == "related"
    assert loaded.request_limits == RequestLimits(max_price=1000, min_rating=None)


def test_group_kind_is_match_or_related() -> None:
    with pytest.raises(ValidationError):
        ProductGroup(label="x", products=[], kind="other")  # type: ignore[arg-type]


def test_a_group_round_trips_with_its_filters() -> None:
    group = ProductGroup(
        label="Headphones under $600",
        products=[ProductCard.model_validate({**OLD_CARD, "tags": ["electronics"]})],
        filters=SearchFilters(
            keywords=["headphones", "earphones"],
            category="mobile-accessories",
            max_price=600,
            min_rating=4,
            sort_by="price_asc",
        ),
    )
    assert ProductGroup.model_validate_json(group.model_dump_json()) == group


def test_an_empty_group_is_allowed() -> None:
    group = ProductGroup(label="Laptops under $1,000", products=[])
    assert group.products == []


def test_filters_and_tags_are_always_in_the_response_schema() -> None:
    group_schema = ProductGroup.model_json_schema(mode="serialization")
    assert set(group_schema["required"]) == {
        "label",
        "products",
        "filters",
        "kind",
        "request_limits",
    }
    assert set(group_schema["$defs"]["RequestLimits"]["required"]) == {"max_price", "min_rating"}
    card = group_schema["$defs"]["ProductCard"]
    assert "tags" in card["required"]
    filters = group_schema["$defs"]["SearchFilters"]
    assert set(filters["required"]) == {
        "keywords",
        "category",
        "max_price",
        "min_rating",
        "sort_by",
    }


# ---------- errors ----------
def test_not_found_error() -> None:
    error = NotFound()
    assert (error.code, error.http_status) == ("not_found", 404)
    assert error.message
