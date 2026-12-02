"""Pure filtering for catalog results. No I/O.

DummyJSON has no price or rating filter, so the catalog fetches every candidate and this module
applies the `SearchQuery` rules: price, rating, sort, dedupe and the final limit.
"""

from collections.abc import Collection, Iterable, Sequence

from app.contracts.schemas import ProductCard, SearchQuery, SearchResult, SortOption


def unique_by_id(products: Iterable[ProductCard]) -> list[ProductCard]:
    """Drops repeated ids; the first occurrence wins and the order is kept."""
    seen: set[int] = set()
    unique: list[ProductCard] = []
    for product in products:
        if product.id not in seen:
            seen.add(product.id)
            unique.append(product)
    return unique


def apply(
    products: Iterable[ProductCard],
    query: SearchQuery,
    keyword_matches: Collection[int] = (),
) -> SearchResult:
    """Dedupe by id (first wins), price (inclusive), rating (inclusive; unrated excluded when
    `min_rating` is set), stable sort, then the limit. `total_matches` is counted before the
    limit. `keyword_matches` (ids that mention a keyword) is narrowed to the returned
    products."""
    kept = [
        product
        for product in unique_by_id(products)
        if (query.max_price is None or product.price <= query.max_price)
        and (
            query.min_rating is None
            or (product.rating is not None and product.rating >= query.min_rating)
        )
    ]
    ordered = sort_products(kept, query.sort_by)
    returned = ordered[: query.limit]
    matched = set(keyword_matches)
    return SearchResult(
        products=returned,
        total_matches=len(ordered),
        keyword_matches=[p.id for p in returned if p.id in matched],
    )


def sort_products(products: Sequence[ProductCard], sort_by: SortOption) -> list[ProductCard]:
    """Stable sort. `relevance` keeps the candidate order. For `rating_desc`, unrated go last."""
    match sort_by:
        case "price_asc":
            return sorted(products, key=lambda p: p.price)
        case "price_desc":
            # Python's sort is stable with reverse=True too: ties keep their candidate order.
            return sorted(products, key=lambda p: p.price, reverse=True)
        case "rating_desc":
            return sorted(
                products,
                key=lambda p: (p.rating is None, -p.rating if p.rating is not None else 0.0),
            )
        case "relevance":
            return list(products)
