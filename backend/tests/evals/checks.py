"""Eval checks: what a reply is measured by.

Two kinds of checks:
- HARD: our code guarantees it, so a failure means a bug in our code. It must pass in every
  run. The hard rules are the same for every case (`check_hard_rules`).
- JUDGMENT: it depends on how the model read the message (which limits it declared, whether
  it treated a message as a refinement, which products it judged relevant, the wording of its
  reply). It is a model quality signal, reported as a pass rate over several runs.

Checks look at what the user sees (match and related groups, products, prices, ratings, tags,
"No matches" groups) and at the model's declaration, never at the wording, except the two
reply-text heuristics named as such.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cached_property
from typing import Literal

from pydantic import ValidationError

from app.agent.tools import DeclaredRequest, DeclareRequestsArgs, SearchProductsArgs
from app.contracts.protocols import ProductCatalog
from app.contracts.schemas import (
    AgentReply,
    MessageOut,
    ProductCard,
    ProductGroup,
    SearchFilters,
    SearchQuery,
    SearchResult,
)

CheckKind = Literal["hard", "judgment"]


class CatalogChanged(Exception):
    """The live catalog no longer has what a case relies on: the case itself is invalid."""


@dataclass(frozen=True)
class CheckResult:
    name: str
    kind: CheckKind
    passed: bool
    detail: str = ""


def filters_of(query: SearchQuery) -> SearchFilters:
    return SearchFilters.model_validate(query.model_dump(exclude={"limit"}))


class RecordingCatalog:
    """Wraps the real catalog and remembers every search and every id it returned."""

    def __init__(self, inner: ProductCatalog) -> None:
        self._inner = inner
        self.queries: list[SearchQuery] = []
        self.returned_ids: set[int] = set()

    async def list_categories(self) -> list[str]:
        return await self._inner.list_categories()

    async def search(self, query: SearchQuery) -> SearchResult:
        self.queries.append(query)
        result = await self._inner.search(query)
        self.returned_ids.update(p.id for p in result.products)
        return result


@dataclass(frozen=True)
class TraceSearch:
    """A `search_products` call from the trace, with the filters the server ran it with."""

    request_id: str
    related: bool
    filters: SearchFilters


@dataclass
class Outcome:
    reply: AgentReply
    recorded: RecordingCatalog
    catalog: ProductCatalog  # the real catalog, for expectations (not recorded)
    history: list[MessageOut]
    results: list[CheckResult] = field(default_factory=list)

    # ---------- recording ----------
    def hard(self, name: str, passed: bool, detail: str = "") -> None:
        self.results.append(CheckResult(name, "hard", passed, "" if passed else detail))

    def judgment(self, name: str, passed: bool, detail: str = "") -> None:
        self.results.append(CheckResult(name, "judgment", passed, "" if passed else detail))

    @property
    def failures(self) -> list[str]:
        return [
            f"{r.kind}: {r.name}" + (f" ({r.detail})" if r.detail else "")
            for r in self.results
            if not r.passed
        ]

    # ---------- what the user sees ----------
    @property
    def shown(self) -> list[ProductCard]:
        return [p for g in self.reply.groups for p in g.products]

    @property
    def shown_ids(self) -> set[int]:
        return {p.id for p in self.shown}

    @property
    def match_groups(self) -> list[ProductGroup]:
        return [g for g in self.reply.groups if g.kind == "match"]

    @property
    def matched(self) -> list[ProductCard]:
        """Every product shown as a match."""
        return [p for g in self.match_groups for p in g.products]

    @property
    def has_empty_match_group(self) -> bool:
        return any(not g.products for g in self.match_groups)

    # ---------- what the model declared and searched (from the trace) ----------
    @cached_property
    def declared(self) -> list[DeclaredRequest] | None:
        """The accepted declaration: the first `declare_requests` call that validates (the
        server freezes it; later calls are rejected). None when nothing was declared."""
        for call in self.reply.tool_calls:
            if call.name != "declare_requests":
                continue
            try:
                return DeclareRequestsArgs.model_validate(call.arguments).requests
            except ValidationError:
                continue
        return None

    @property
    def declared_max_prices(self) -> list[float | None]:
        return [r.max_price for r in self.declared or []]

    @property
    def declared_min_ratings(self) -> list[float | None]:
        return [r.min_rating for r in self.declared or []]

    @cached_property
    def trace_searches(self) -> list[TraceSearch]:
        requests = {r.id: r for r in self.declared or []}
        searches: list[TraceSearch] = []
        for call in self.reply.tool_calls:
            if call.name != "search_products":
                continue
            try:
                args = SearchProductsArgs.model_validate(call.arguments)
            except ValidationError:
                continue
            request = requests.get(args.request_id)
            if request is None:
                continue
            query = args.to_query(request, limit=30)
            searches.append(TraceSearch(request.id, args.related, filters_of(query)))
        return searches

    def request_ids_of(self, group: ProductGroup) -> set[str]:
        """The declared requests a group can belong to: its search's request, or, for the
        automatic "No matches" group (no search behind it), the request with its label."""
        if not group.products and group.filters == SearchFilters():
            return {r.id for r in self.declared or [] if r.label == group.label}
        return {
            s.request_id
            for s in self.trace_searches
            if s.filters == group.filters and (group.kind == "related" or not s.related)
        }

    @property
    def searched(self) -> bool:
        return any(c.name == "search_products" for c in self.reply.tool_calls)


# ---------- hard rules: guaranteed by our code, for every case ----------
def check_hard_rules(o: Outcome) -> None:
    unknown = sorted(o.shown_ids - o.recorded.returned_ids)
    o.hard(
        "no invented ids",
        not unknown,
        f"shown ids not returned by this turn's searches: {unknown}",
    )

    groups = o.reply.groups
    o.hard(
        "groups only after a declaration",
        not groups or o.declared is not None,
        "groups shown without an accepted declare_requests",
    )

    declared_limits = [r.limits for r in o.declared or []]
    foreign = [g.label for g in groups if g.request_limits not in declared_limits]
    o.hard(
        "group request_limits equal a declared request",
        not foreign,
        f"groups {foreign} carry limits of no declared request",
    )

    over: list[str] = []
    for g in o.match_groups:
        limits = g.request_limits
        if limits is None:
            continue  # reported by the rule above
        for p in g.products:
            if limits.max_price is not None and p.price > limits.max_price:
                over.append(f"{p.id} ${p.price} > ${limits.max_price:g} in {g.label!r}")
            if limits.min_rating is not None and (p.rating is None or p.rating < limits.min_rating):
                over.append(f"{p.id} rated {p.rating} < {limits.min_rating:g} in {g.label!r}")
    o.hard("match groups within their request's declared limits", not over, "; ".join(over))

    if groups and o.declared is not None:
        covered = set().union(*(o.request_ids_of(g) for g in o.match_groups))
        missing = [r.id for r in o.declared if r.id not in covered]
        o.hard(
            "every declared request has a match group",
            not missing,
            f"requests without a match group: {missing}",
        )

    searched = [filters_of(q) for q in o.recorded.queries]
    stray = [g.label for g in groups if g.products and g.filters not in searched]
    o.hard(
        "non-empty groups have the filters of a real search",
        not stray,
        f"groups {stray} have filters of no search",
    )


# ---------- judgment helpers ----------
def titles(products: Iterable[ProductCard]) -> list[str]:
    return sorted(p.title for p in products)


def searchable_text(p: ProductCard) -> str:
    return " ".join([p.title, p.description, p.brand or "", *p.tags]).lower()


def states(p: ProductCard, word: str) -> bool:
    """The product's own data (title, description, brand or tags) states the word."""
    return word.lower() in searchable_text(p)


def required_in_match(o: Outcome, name: str, expected: Iterable[ProductCard]) -> None:
    """REQUIRED: every expected product is in a match group."""
    matched = {p.id for p in o.matched}
    missing = [p for p in expected if p.id not in matched]
    o.judgment(name, not missing, f"not in a match group: {titles(missing)}")


def forbidden_in_match(o: Outcome, name: str, bad: Callable[[ProductCard], bool]) -> None:
    """FORBIDDEN: no product for which `bad` holds is in a match group."""
    found = [p for p in o.matched if bad(p)]
    o.judgment(name, not found, f"in a match group: {[f'{p.title} (${p.price})' for p in found]}")


def declares_max_prices(o: Outcome, expected: list[float | None]) -> None:
    """The declaration's max_price values, one per request, in any order."""
    got = o.declared_max_prices
    name = "declares " + (
        ", ".join("no max_price" if v is None else f"max_price {v:g}" for v in expected)
    )
    passed = o.declared is not None and sorted(got, key=_order) == sorted(expected, key=_order)
    o.judgment(name, passed, f"declared {got if o.declared is not None else 'nothing'}")


def _order(value: float | None) -> float:
    return -1.0 if value is None else value


NEGATIONS = (
    " no ",
    " not ",
    "n't",
    " none",
    "unfortunately",
    "without",
    "cannot",
    "unable",
)


def no_attribute_claim(text: str, word: str) -> bool:
    """Heuristic (judgment only): the reply either doesn't mention the attribute, or mentions
    it next to a negation ("no phone is described as silver")."""
    lowered = f" {text.lower()} "
    if word.lower() not in lowered:
        return True
    return any(negation in lowered for negation in NEGATIONS)


async def catalog_products(o: Outcome, **query: object) -> list[ProductCard]:
    """Expectations come from the live catalog at run time."""
    return (await o.catalog.search(SearchQuery.model_validate(query))).products


def expect_catalog(condition: bool, message: str) -> None:
    if not condition:
        raise CatalogChanged(message)
