"""Tool registry for the shopping agent: the three tools the model can call and their results.

Each tool is an object with a `spec(categories)` and an `async run(call, ctx)`. The loop in
`shopping_agent.py` knows no tool by name: tools talk back to it only through the
`TurnContext` (`final` ends the turn with a reply, `cap_hit` ends it at the search cap; at
either cap the loop asks `cap_reply` how to end it).
Adding a tool means adding a class here and listing it in `default_tools()`.

A result group is one search: `search_products` gives every search a `search_id`, and
`show_results` builds each group only from the results of the search it names. A category
search with keywords returns the whole (filtered) category with the keyword matches first, so
for it the model must choose explicitly with `product_ids` (`[]` when nothing fits).

Declared requests: `declare_requests` runs first in a response and fixes this
turn's requests, each with its hard limits (`max_price`, `min_rating`). Every search names a
request; a normal search gets that request's limits (the stricter of declared and given), a
`related` search gets none and its groups are "related". After an accepted `show_results`,
every declared request without a match group gets an empty one ("No matches"). Nothing here
survives the turn: a new `TurnContext` starts with no requests and no limits.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.contracts.protocols import ProductCatalog
from app.contracts.schemas import (
    GroupKind,
    Keyword,
    ProductCard,
    ProductGroup,
    RequestLimits,
    SearchFilters,
    SearchQuery,
    SearchResult,
    SortOption,
    ToolCall,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger(__name__)

MAX_KEYWORDS = 5
MAX_GROUPS = 4
MAX_REQUESTS = 4  # one match group per request fits in MAX_GROUPS
MAX_PRODUCT_IDS = 30  # the largest `SearchQuery.limit`
DESCRIPTION_PREVIEW_CHARS = 120
NO_MATCH_HINT = "No matches. Try other keywords or a category."
# An empty normal CATEGORY search gets a hint that says what is true. With the
# request's declared limits, nothing in that category fits them: "No matches" is a valid
# answer. With stricter limits of its own, only those stricter limits are proven too strict.
EMPTY_CATEGORY_HINT = (
    "Nothing in category '{category}' fits this request's declared limits ({declared}). "
    "Valid next steps: call show_results (this request then shows 'No matches found'), or "
    "make at most one related search (related: true) without the request's limits to offer "
    "the closest options."
)
STRICTER_CATEGORY_HINT = (
    "Nothing in category '{category}' fits this search's own limits ({applied}), which are "
    "stricter than the request's declared limits ({declared}). Valid next steps: search the "
    "category with only the request's limits, or call show_results."
)
SAME_LIMITS_NOTE = (
    "This related search uses limits as strict as the request's declared limits "
    "({strict}; declared: {declared}), so it can't find options outside the request's "
    "limits. That is fine for options without a confirmed attribute; to offer options over "
    "the request's limits, leave those limits out of the related search."
)
# How a turn ends at the step or search cap: the server ends it itself.
CAP_NO_MATCHES = "I couldn't find anything that matches your request."
CAP_NOT_FINISHED = "I couldn't finish this search. Please try narrowing your request."
REPEAT_NOTE = (
    "Same search as {search_id}. Try different keywords or a category, or call show_results."
)
RELATED_NOTE = (
    "Related search: the request's limits were not applied. Its groups are shown as other "
    "options, not as matches."
)
NOT_DECLARED = (
    "No requests are declared for this message yet. Call declare_requests first (it may go "
    "in the same response as the searches), then name a request_id in every search."
)

# Normalized search arguments (request, related, then the effective query): two searches
# with the same key are the same search.
SearchKey = tuple[str, bool, tuple[str, ...], str | None, float | None, float | None, SortOption]


@dataclass
class FinalReply:
    """What `show_results` hands back to the loop when it ends the turn."""

    content: str
    groups: list[ProductGroup]


@dataclass
class SearchRecord:
    """One search of this turn. The catalog call runs in `task`, so an identical search in
    the same response can wait for the same call instead of running it again."""

    search_id: str
    query: SearchQuery  # with the effective limits
    task: asyncio.Task[SearchResult]
    request_id: str
    related: bool
    declared: RequestLimits  # the request's declared limits

    @property
    def runs_with_declared_limits(self) -> bool:
        """True when the effective limits are exactly the request's declared ones (a normal
        search that gave no stricter limit of its own)."""
        return (
            self.query.max_price == self.declared.max_price
            and self.query.min_rating == self.declared.min_rating
        )

    @property
    def needs_product_ids(self) -> bool:
        """A category search with keywords: keywords only rank, so the model must choose."""
        return self.query.category is not None and bool(self.query.keywords)

    @property
    def filters(self) -> SearchFilters:
        return SearchFilters(
            keywords=list(self.query.keywords),
            category=self.query.category,
            max_price=self.query.max_price,
            min_rating=self.query.min_rating,
            sort_by=self.query.sort_by,
        )

    def finished_result(self) -> SearchResult | None:
        """The result once the search succeeded; None while running or after a failure."""
        if not self.task.done() or self.task.cancelled() or self.task.exception() is not None:
            return None
        return self.task.result()


@dataclass
class TurnContext:
    """State for one user message. A new one is made for every turn."""

    catalog: ProductCatalog
    categories: list[str]
    max_searches: int
    result_limit: int  # SEARCH_RESULT_LIMIT: products per search, and per group
    # The requests declared for this turn, by id, in order; None until `declare_requests`
    # succeeds. Once set, they never change within the turn.
    requests: dict[str, DeclaredRequest] | None = None
    searches: dict[str, SearchRecord] = field(default_factory=dict)  # by search_id, in order
    search_ids_by_key: dict[SearchKey, str] = field(default_factory=dict)
    searches_used: int = 0  # repeated searches count too
    cap_hit: bool = False
    show_rejections: int = 0
    final: FinalReply | None = None

    def start_search(
        self, key: SearchKey, query: SearchQuery, *, request: DeclaredRequest, related: bool
    ) -> SearchRecord:
        search_id = f"s{len(self.searches) + 1}"
        record = SearchRecord(
            search_id=search_id,
            query=query,
            task=asyncio.create_task(self.catalog.search(query)),
            request_id=request.id,
            related=related,
            declared=request.limits,
        )
        self.searches[search_id] = record
        self.search_ids_by_key[key] = search_id
        return record

    def earlier_search(self, key: SearchKey) -> SearchRecord | None:
        search_id = self.search_ids_by_key.get(key)
        return self.searches[search_id] if search_id is not None else None


class AgentTool(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def ends_turn(self) -> bool:
        """True for tools that may end the turn. They run after the others in a response."""
        ...

    @property
    def runs_first(self) -> bool:
        """True for tools that set up the turn (declare_requests). In a response they run
        before every other call, one after another, in call order."""
        ...

    def spec(self, categories: Sequence[str]) -> ToolSpec: ...

    async def run(self, call: ToolCall, ctx: TurnContext) -> ToolResult: ...


def error_result(call: ToolCall, message: str) -> ToolResult:
    return ToolResult(call_id=call.id, name=call.name, content={"error": message}, is_error=True)


def _describe_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors(include_url=False):
        location = ".".join(str(item) for item in err["loc"])
        parts.append(f"{location}: {err['msg']}" if location else err["msg"])
    return "; ".join(parts)


# ---------- declare_requests ----------
class DeclaredRequest(BaseModel):
    """One user request of this turn, with its hard limits (only exact values the user
    clearly requires; the model decides that, code enforces them)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=120)
    max_price: float | None = Field(default=None, ge=0)
    min_rating: float | None = Field(default=None, ge=0, le=5)

    @property
    def limits(self) -> RequestLimits:
        return RequestLimits(max_price=self.max_price, min_rating=self.min_rating)


class DeclareRequestsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requests: list[DeclaredRequest] = Field(min_length=1, max_length=MAX_REQUESTS)

    @field_validator("requests")
    @classmethod
    def _unique_ids(cls, value: list[DeclaredRequest]) -> list[DeclaredRequest]:
        ids = [request.id for request in value]
        repeated = sorted({request_id for request_id in ids if ids.count(request_id) > 1})
        if repeated:
            raise ValueError(f"request ids must be unique; repeated: {', '.join(repeated)}")
        return value


def _limits_content(max_price: float | None, min_rating: float | None) -> dict[str, Any]:
    return {"max_price": max_price, "min_rating": min_rating}


class DeclareRequestsTool:
    name = "declare_requests"
    ends_turn = False
    runs_first = True

    def spec(self, categories: Sequence[str]) -> ToolSpec:
        return ToolSpec(
            name=self.name,
            description=(
                "Declare what the user asks for in their CURRENT message, before searching "
                "(it may go in the same response as the first searches; it runs first). One "
                "entry per request. Give max_price or min_rating only for an exact limit the "
                "user clearly requires; the app enforces it on that request's matches. The "
                "requests can't change later in this message, and they do not carry over to "
                "the next message."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "requests": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_REQUESTS,
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {
                                    "type": "string",
                                    "description": "Short id, e.g. 'r1'. Searches name it.",
                                },
                                "label": {
                                    "type": "string",
                                    "description": "What the user asks for, e.g. 'Desk lamps'.",
                                },
                                "max_price": {
                                    "type": "number",
                                    "minimum": 0,
                                    "description": (
                                        "Exact highest price in USD the user requires, "
                                        "inclusive. Leave it out for soft wording or no limit."
                                    ),
                                },
                                "min_rating": {
                                    "type": "number",
                                    "minimum": 0,
                                    "maximum": 5,
                                    "description": (
                                        "Exact lowest rating (0-5) the user requires, "
                                        "inclusive. Leave it out for soft wording or no limit."
                                    ),
                                },
                            },
                            "required": ["id", "label"],
                        },
                    },
                },
                "required": ["requests"],
            },
        )

    async def run(self, call: ToolCall, ctx: TurnContext) -> ToolResult:
        if ctx.requests is not None:
            declared = ", ".join(ctx.requests)
            return error_result(
                call,
                f"Requests are already declared for this message ({declared}) and can't "
                "change. Search with one of these request ids.",
            )
        try:
            args = DeclareRequestsArgs.model_validate(call.arguments)
        except ValidationError as exc:
            return error_result(call, _describe_validation_error(exc))
        ctx.requests = {request.id: request for request in args.requests}
        return ToolResult(
            call_id=call.id,
            name=call.name,
            content={
                "declared": [request.model_dump() for request in args.requests],
                "note": "Every search_products call must name one of these request ids.",
            },
        )


def _stricter_max(declared: float | None, given: float | None) -> float | None:
    if declared is None or given is None:
        return given if declared is None else declared
    return min(declared, given)


def _stricter_min(declared: float | None, given: float | None) -> float | None:
    if declared is None or given is None:
        return given if declared is None else declared
    return max(declared, given)


# ---------- search_products ----------
class SearchProductsArgs(BaseModel):
    """Validated `search_products` arguments (the model never sets the limit)."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1)
    related: bool = False
    keywords: list[Keyword] = Field(default_factory=list, max_length=MAX_KEYWORDS)
    category: str | None = None
    max_price: float | None = Field(default=None, ge=0)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    sort_by: SortOption = "relevance"

    @field_validator("keywords", mode="before")
    @classmethod
    def _clean_keywords(cls, value: object) -> object:
        """Same cleaning as `SearchQuery`: strip, drop empty ones and repeats (ignoring case).
        `null` means no keywords."""
        if value is None:
            return []
        if not isinstance(value, list):
            return value  # the type check reports it
        cleaned: list[object] = []
        seen: set[str] = set()
        for item in value:
            if isinstance(item, str):
                item = item.strip()
                if not item or item.casefold() in seen:
                    continue
                seen.add(item.casefold())
            cleaned.append(item)
        return cleaned

    def has_criteria(self) -> bool:
        return bool(self.keywords) or self.category is not None or self.sort_by != "relevance"

    def to_query(self, request: DeclaredRequest, limit: int) -> SearchQuery:
        """The query that runs. A normal search gets the stricter of the request's declared
        limits and its own (the model can't loosen them); a related search only its own."""
        max_price, min_rating = self.max_price, self.min_rating
        if not self.related:
            max_price = _stricter_max(request.max_price, max_price)
            min_rating = _stricter_min(request.min_rating, min_rating)
        return SearchQuery(
            keywords=self.keywords,
            category=self.category,
            max_price=max_price,
            min_rating=min_rating,
            sort_by=self.sort_by,
            limit=limit,
        )


def search_key(request_id: str, related: bool, query: SearchQuery) -> SearchKey:
    keywords = tuple(sorted(keyword.casefold() for keyword in query.keywords))
    return (
        request_id,
        related,
        keywords,
        query.category,
        query.max_price,
        query.min_rating,
        query.sort_by,
    )


def record_content(record: SearchRecord, result: SearchResult) -> dict[str, Any]:
    """`search_content` plus the request the search serves and the limits that were applied."""
    content: dict[str, Any] = {
        "request_id": record.request_id,
        "related": record.related,
        "limits_applied": _limits_content(record.query.max_price, record.query.min_rating),
    }
    content.update(search_content(record.search_id, record.query, result))
    if result.total_matches == 0 and not record.related and record.query.category is not None:
        content["hint"] = _empty_category_hint(record)
    if record.related:
        content["note_related"] = RELATED_NOTE
        note = _same_limits_note(record)
        if note is not None:
            content["note_limits"] = note
    return content


def _number(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _limits_text(max_price: float | None, min_rating: float | None) -> str:
    parts = []
    if max_price is not None:
        parts.append(f"max_price {_number(max_price)}")
    if min_rating is not None:
        parts.append(f"min_rating {_number(min_rating)}")
    return ", ".join(parts) or "no limits"


def _empty_category_hint(record: SearchRecord) -> str:
    """The hint of an empty normal category search: what it proves, and the valid next steps."""
    declared = _limits_text(record.declared.max_price, record.declared.min_rating)
    if record.runs_with_declared_limits:
        return EMPTY_CATEGORY_HINT.format(category=record.query.category, declared=declared)
    return STRICTER_CATEGORY_HINT.format(
        category=record.query.category,
        applied=_limits_text(record.query.max_price, record.query.min_rating),
        declared=declared,
    )


def _same_limits_note(record: SearchRecord) -> str | None:
    """For a related search whose own limits are as strict as the request's declared ones:
    it can't find anything outside them. It still runs (valid for unconfirmed attributes)."""
    query, declared = record.query, record.declared
    strict_price = (
        query.max_price is not None
        and declared.max_price is not None
        and query.max_price <= declared.max_price
    )
    strict_rating = (
        query.min_rating is not None
        and declared.min_rating is not None
        and query.min_rating >= declared.min_rating
    )
    if not (strict_price or strict_rating):
        return None
    return SAME_LIMITS_NOTE.format(
        strict=_limits_text(
            query.max_price if strict_price else None,
            query.min_rating if strict_rating else None,
        ),
        declared=_limits_text(declared.max_price, declared.min_rating),
    )


def search_content(search_id: str, query: SearchQuery, result: SearchResult) -> dict[str, Any]:
    """What the model sees for one search. Each product gets `keyword_match`
    only when the search had keywords."""
    matched = set(result.keyword_matches) if query.keywords else None
    content: dict[str, Any] = {
        "search_id": search_id,
        "total_matches": result.total_matches,
        "returned": len(result.products),
        "truncated": result.total_matches > len(result.products),
        "products": [_product_summary(product, matched) for product in result.products],
    }
    if result.total_matches == 0:
        content["hint"] = NO_MATCH_HINT
    return content


def _product_summary(product: ProductCard, keyword_matches: set[int] | None) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "id": product.id,
        "title": product.title,
        "price": product.price,
        "rating": product.rating,
        "category": product.category,
        "brand": product.brand,
        "tags": list(product.tags),
        "description": product.description[:DESCRIPTION_PREVIEW_CHARS],
    }
    if keyword_matches is not None:
        summary["keyword_match"] = product.id in keyword_matches
    return summary


class SearchProductsTool:
    name = "search_products"
    ends_turn = False
    runs_first = False

    def spec(self, categories: Sequence[str]) -> ToolSpec:
        category_schema: dict[str, Any] = {
            "type": "string",
            "description": "Category slug from the catalog.",
        }
        if categories:
            category_schema["enum"] = list(categories)
        return ToolSpec(
            name=self.name,
            description=(
                "Search the product catalog for one declared request. Give `keywords` or a "
                "`category` (or both), or a `sort_by` other than relevance. The request's "
                "hard limits are applied unless `related` is true. Returns a `search_id` and "
                "the matching products with their ids and tags."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "request_id": {
                        "type": "string",
                        "description": "The id of the declared request this search serves.",
                    },
                    "related": {
                        "type": "boolean",
                        "description": (
                            "true = look for other options outside the request (over its "
                            "limits, or without a requested attribute): its limits are not "
                            "applied and its groups are shown as related. Default false."
                        ),
                    },
                    "keywords": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_KEYWORDS,
                        "items": {"type": "string"},
                        "description": (
                            f"1-{MAX_KEYWORDS} synonyms or alternatives, matched with OR, each "
                            "a word or short phrase of at most 40 characters, e.g. "
                            '["sofa", "couch", "settee"].'
                        ),
                    },
                    "category": category_schema,
                    "max_price": {
                        "type": "number",
                        "minimum": 0,
                        "description": (
                            "Highest price in USD, inclusive, for this search only. It can "
                            "only tighten the request's declared max_price."
                        ),
                    },
                    "min_rating": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": 5,
                        "description": (
                            "Lowest rating (0-5), inclusive, for this search only. It can only "
                            "tighten the request's declared min_rating."
                        ),
                    },
                    "sort_by": {
                        "type": "string",
                        "enum": ["relevance", "price_asc", "price_desc", "rating_desc"],
                        "description": "Sort order. Default relevance.",
                    },
                },
                "required": ["request_id"],
            },
        )

    async def run(self, call: ToolCall, ctx: TurnContext) -> ToolResult:
        # Everything up to the first `await` is synchronous, so concurrent calls in one
        # response reserve their search slots and search ids one after another, in call order.
        if ctx.requests is None:
            return error_result(call, NOT_DECLARED)
        try:
            args = SearchProductsArgs.model_validate(call.arguments)
        except ValidationError as exc:
            return error_result(call, _describe_validation_error(exc))
        request = ctx.requests.get(args.request_id)
        if request is None:
            return error_result(
                call,
                f"Unknown request_id {args.request_id!r}. Use one of: {', '.join(ctx.requests)}.",
            )
        if args.category is not None and args.category not in ctx.categories:
            return error_result(
                call,
                f"Unknown category {args.category!r}. Use one of: {', '.join(ctx.categories)}.",
            )
        if not args.has_criteria():
            return error_result(
                call, "Give keywords or a category, or a sort_by other than relevance."
            )
        if ctx.searches_used >= ctx.max_searches:
            ctx.cap_hit = True
            return error_result(call, "Search limit for this message reached.")
        ctx.searches_used += 1

        query = args.to_query(request, ctx.result_limit)
        key = search_key(request.id, args.related, query)
        earlier = ctx.earlier_search(key)
        if earlier is not None:
            logger.info("search_products: repeated search %s, not run again", earlier.search_id)
            content = record_content(earlier, await earlier.task)
            content["note"] = REPEAT_NOTE.format(search_id=earlier.search_id)
            return ToolResult(call_id=call.id, name=call.name, content=content)

        record = ctx.start_search(key, query, request=request, related=args.related)
        result = await record.task
        return ToolResult(call_id=call.id, name=call.name, content=record_content(record, result))


# ---------- show_results ----------
class ShowGroupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str = Field(min_length=1)
    search_id: str = Field(min_length=1)
    # None = the whole search; [] = nothing in that search fits (an empty "No matches" group).
    product_ids: list[int] | None = Field(default=None, max_length=MAX_PRODUCT_IDS)
    # None = "match" for a normal search. A related search's groups are always "related".
    kind: GroupKind | None = None


class ShowResultsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1)
    groups: list[ShowGroupArgs] = Field(default_factory=list, max_length=MAX_GROUPS)


class ShowResultsTool:
    name = "show_results"
    ends_turn = True
    runs_first = False

    def spec(self, categories: Sequence[str]) -> ToolSpec:
        return ToolSpec(
            name=self.name,
            description=(
                "Show the reply and the product cards, and end the turn. Each group shows the "
                "results of one search_products call of this turn, named by its search_id. "
                "Match groups come first; related groups are shown after them as other "
                "options. A declared request without a match group is shown as 'No matches'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "Short reply text shown above the cards.",
                    },
                    "groups": {
                        "type": "array",
                        "maxItems": MAX_GROUPS,
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {
                                    "type": "string",
                                    "description": "e.g. 'Desk lamps under $50'.",
                                },
                                "search_id": {
                                    "type": "string",
                                    "description": "The search_id of the search behind it.",
                                },
                                "product_ids": {
                                    "type": "array",
                                    "maxItems": MAX_PRODUCT_IDS,
                                    "items": {"type": "integer"},
                                    "description": (
                                        "The products of that search to show: every one "
                                        "that fits the request, keyword_match or not. [] "
                                        "when none fits. Required for a search with a "
                                        "category and keywords; otherwise leave it out to "
                                        "show all of its results."
                                    ),
                                },
                                "kind": {
                                    "type": "string",
                                    "enum": ["match", "related"],
                                    "description": (
                                        "Default 'match'. 'related' for a borderline fit. "
                                        "A related search's groups are always 'related'."
                                    ),
                                },
                            },
                            "required": ["label", "search_id"],
                        },
                    },
                },
                "required": ["message", "groups"],
            },
        )

    async def run(self, call: ToolCall, ctx: TurnContext) -> ToolResult:
        try:
            args = ShowResultsArgs.model_validate(call.arguments)
        except ValidationError as exc:
            return error_result(call, _describe_validation_error(exc))

        built: list[tuple[str, ProductGroup]] = []  # (request_id, group)
        problems: list[str] = []
        for group in args.groups:
            result = _build_group(group, ctx)
            if isinstance(result, str):
                problems.append(result)
            else:
                built.append(result)

        if problems:
            ctx.show_rejections += 1
            if ctx.show_rejections == 1:
                return error_result(call, _rejection_message(problems, ctx))
            logger.warning(
                "show_results rejected twice (%s); replying without products", "; ".join(problems)
            )
            groups: list[ProductGroup] = []  # no "No matches" either: matches may exist
        else:
            groups = _final_groups(built, ctx)

        ctx.final = FinalReply(content=args.message, groups=groups)
        return ToolResult(
            call_id=call.id,
            name=call.name,
            content={"shown": sum(len(g.products) for g in groups)},
        )


def _final_groups(
    built: Sequence[tuple[str, ProductGroup]], ctx: TurnContext
) -> list[ProductGroup]:
    """Match groups (in the model's order), then an empty match group for each declared request
    that has none, then the related groups (an empty related group says nothing: dropped)."""
    requests = ctx.requests or {}
    matches = [group for _, group in built if group.kind == "match"]
    related = [group for _, group in built if group.kind == "related" and group.products]
    with_match = {request_id for request_id, group in built if group.kind == "match"}
    no_matches = [
        _no_matches_group(request)
        for request_id, request in requests.items()
        if request_id not in with_match
    ]
    if no_matches:
        logger.info("show_results: no match group for %s; added 'No matches'", len(no_matches))
    return [*matches, *no_matches, *related]


def _no_matches_group(request: DeclaredRequest) -> ProductGroup:
    """The automatic empty match group of a declared request ("No matches found")."""
    return ProductGroup(
        label=request.label, products=[], kind="match", request_limits=request.limits
    )


# ---------- the cap ending ----------
def cap_reply(ctx: TurnContext) -> FinalReply:
    """How the server ends a turn at the step or search cap. Never with products.

    Only when every declared request is proven empty does the reply get each request's
    automatic "No matches" group; otherwise it has no groups (matches may exist, so
    "No matches" would be false) and asks the user to narrow the request."""
    requests = ctx.requests
    if requests and all(_proven_empty(request_id, ctx) for request_id in requests):
        logger.info("cap: every declared request proven empty; 'No matches' groups")
        return FinalReply(
            content=CAP_NO_MATCHES,
            groups=[_no_matches_group(request) for request in requests.values()],
        )
    return FinalReply(content=CAP_NOT_FINISHED, groups=[])


def _proven_empty(request_id: str, ctx: TurnContext) -> bool:
    """A request is proven empty when at least one normal CATEGORY search ran with exactly its
    declared limits (no stricter ones of its own) and returned 0 products, and none of its
    normal searches returned a product. An empty keyword-only search (it may miss products)
    or an empty search with stricter limits of its own proves nothing. Related searches
    don't count: they don't search within the request."""
    normal = [
        record
        for record in ctx.searches.values()
        if record.request_id == request_id and not record.related
    ]
    results = [record.finished_result() for record in normal]
    if any(result is None or result.total_matches > 0 for result in results):
        return False
    return any(
        record.query.category is not None and record.runs_with_declared_limits for record in normal
    )


def _build_group(group: ShowGroupArgs, ctx: TurnContext) -> tuple[str, ProductGroup] | str:
    """The group's cards, only from its search, in the search's order, with its request id;
    or what is wrong."""
    record = ctx.searches.get(group.search_id)
    result = record.finished_result() if record is not None else None
    if record is None or result is None:
        return f"unknown search_id {group.search_id!r} (group {group.label!r})"

    products = result.products
    if group.product_ids is None and record.needs_product_ids:
        return (
            f"group {group.label!r}: search {group.search_id} has a category and keywords, so "
            "give product_ids: every product of it that fits the request, keyword_match or "
            "not ([] if none fits)"
        )
    if group.product_ids:
        wanted = set(group.product_ids)
        found = {product.id for product in products}
        dropped = sorted(wanted - found)
        if dropped == sorted(wanted):
            return (
                f"none of the product_ids {sorted(wanted)} of group {group.label!r} came from "
                f"search {group.search_id}"
            )
        if dropped:
            logger.warning(
                "show_results: dropped ids not in search %s: %s", group.search_id, dropped
            )
        products = [product for product in products if product.id in wanted]
    elif group.product_ids is not None:
        products = []  # [] = nothing in that search fits

    kind: GroupKind = "related" if record.related else (group.kind or "match")
    if record.related and group.kind == "match":
        logger.info(
            "show_results: group %r of related search %s stays related",
            group.label,
            record.search_id,
        )
    request = (ctx.requests or {})[record.request_id]  # every search names a declared request
    return record.request_id, ProductGroup(
        label=group.label,
        products=[product.model_copy(deep=True) for product in products],
        filters=record.filters,
        kind=kind,
        request_limits=request.limits,
    )


def _rejection_message(problems: Sequence[str], ctx: TurnContext) -> str:
    available = ", ".join(
        f"{search_id} ({len(result.products)} products)"
        for search_id, record in ctx.searches.items()
        if (result := record.finished_result()) is not None
    )
    hint = (
        f"Use a search_id from this turn: {available}."
        if available
        else "Call search_products first."
    )
    return (
        f"Cannot show: {'; '.join(problems)}. {hint} Give only ids from that search's results, "
        "or [] when none fits. Leave out product_ids to show a whole search, except for a "
        "search with a category and keywords."
    )


def default_tools() -> list[AgentTool]:
    return [DeclareRequestsTool(), SearchProductsTool(), ShowResultsTool()]
