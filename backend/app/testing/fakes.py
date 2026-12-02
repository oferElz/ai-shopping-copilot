"""Deterministic fakes for tests and e2e runs: catalog, repository, models and agents.

Every fake implements a protocol from `app.contracts.protocols`. The `_static_protocol_checks`
function at the bottom lets mypy prove that.
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from app.contracts import keywords as keyword_rule
from app.contracts.errors import AppError, ChatNotFound
from app.contracts.schemas import (
    AgentReply,
    ChatDetail,
    ChatSummary,
    ErrorCode,
    LlmMessage,
    LlmResponse,
    MessageOut,
    MessageRole,
    MessageStatus,
    ProductCard,
    ProductGroup,
    SearchFilters,
    SearchQuery,
    SearchResult,
    ToolCall,
    ToolCallRecord,
    ToolResult,
    ToolSpec,
)

if TYPE_CHECKING:
    from app.contracts.protocols import (
        ChatRepository,
        LlmClient,
        ProductCatalog,
        ShoppingAgent,
    )

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
PRODUCTS_FIXTURE = FIXTURES_DIR / "products.json"


def load_fixture_products() -> list[ProductCard]:
    """The real DummyJSON products saved in `fixtures/products.json` (sync file read)."""
    raw: list[dict[str, Any]] = json.loads(PRODUCTS_FIXTURE.read_text(encoding="utf-8"))
    return [ProductCard.model_validate(item) for item in raw]


# ---------- Catalog ----------
def _matches_keyword(product: ProductCard, keyword: str) -> bool:
    """Stands in for DummyJSON's search: any word of 3+ letters of `keyword` appears in the
    title, description, category, brand or tags (case-insensitive substring; unlike a
    category search, no singular/plural forms)."""
    fields = [*keyword_rule.searchable_fields(product), product.category]
    text = " ".join(fields).lower()
    return any(word in text for word in keyword_rule.keyword_words([keyword]))


def _passes_filters(product: ProductCard, query: SearchQuery) -> bool:
    if query.max_price is not None and product.price > query.max_price:
        return False
    return query.min_rating is None or (
        product.rating is not None and product.rating >= query.min_rating
    )


def _unique(products: list[ProductCard]) -> list[ProductCard]:
    seen: set[int] = set()
    unique: list[ProductCard] = []
    for product in products:
        if product.id not in seen:
            seen.add(product.id)
            unique.append(product)
    return unique


def _candidates(
    products: list[ProductCard], query: SearchQuery
) -> tuple[list[ProductCard], set[int]]:
    """Which products a query looks at, in "relevance" order, before the filters, and the ids
    of those that mention a keyword."""
    if query.category is not None:
        in_category = [p for p in products if p.category == query.category]
        return keyword_rule.rank_by_keywords(in_category, query.keywords)
    if query.keywords:
        merged: list[ProductCard] = []
        for keyword in query.keywords:
            merged.extend(p for p in products if _matches_keyword(p, keyword))
        hits = _unique(merged)
        return hits, {p.id for p in hits}
    return list(products), set()


def _sort_products(products: list[ProductCard], sort_by: str) -> list[ProductCard]:
    if sort_by == "price_asc":
        return sorted(products, key=lambda p: p.price)
    if sort_by == "price_desc":
        return sorted(products, key=lambda p: p.price, reverse=True)
    if sort_by == "rating_desc":
        # Products without a rating go last.
        return sorted(
            products, key=lambda p: (p.rating is None, -(p.rating if p.rating is not None else 0))
        )
    return list(products)  # "relevance": keep the candidate order


class FakeCatalog:
    """`ProductCatalog` over the fixture, with the same candidate rules as `DummyJsonCatalog`:

    - keywords only: a keyword matches when any of its words of 3+ letters appears in the
      title, description, category, brand or tags (case-insensitive; this stands in for
      DummyJSON's search). Hits are merged keyword by keyword, in first-seen order.
    - category (with or without keywords): every product of that category. Keywords only
      rank: products that mention one (`app.contracts.keywords`) first, then the rest, both
      in fixture order.
    - neither: every product.

    Then filter, dedupe, sort and limit; `total_matches` is counted before the limit.
    Without `products`, the fixture file is read on first use, in a thread, so async code
    never blocks on it.
    """

    def __init__(self, products: list[ProductCard] | None = None) -> None:
        self._products = (
            [p.model_copy(deep=True) for p in products] if products is not None else None
        )
        self.search_calls: list[SearchQuery] = []

    async def _all(self) -> list[ProductCard]:
        if self._products is None:
            self._products = await asyncio.to_thread(load_fixture_products)
        return self._products

    async def list_categories(self) -> list[str]:
        return sorted({p.category for p in await self._all()})

    async def search(self, query: SearchQuery) -> SearchResult:
        self.search_calls.append(query.model_copy(deep=True))
        candidates, keyword_matches = _candidates(await self._all(), query)
        matches = _unique([p for p in candidates if _passes_filters(p, query)])
        ordered = _sort_products(matches, query.sort_by)
        returned = ordered[: query.limit]
        return SearchResult(
            products=[p.model_copy(deep=True) for p in returned],
            total_matches=len(ordered),
            keyword_matches=[p.id for p in returned if p.id in keyword_matches],
        )


# ---------- Chat repository ----------
class _MonotonicClock:
    """UTC timestamps that always increase, so ordering is stable even when the system clock
    has coarse resolution (Windows)."""

    def __init__(self) -> None:
        self._last = datetime.min.replace(tzinfo=UTC)

    def now(self) -> datetime:
        current = datetime.now(UTC)
        if current <= self._last:
            current = self._last + timedelta(microseconds=1)
        self._last = current
        return current


class InMemoryChatRepository:
    """`ChatRepository` with dicts. Always returns copies, never internal objects."""

    def __init__(self) -> None:
        self._chats: dict[str, ChatSummary] = {}
        self._messages: dict[str, MessageOut] = {}
        self._chat_messages: dict[str, list[str]] = {}
        self._clock = _MonotonicClock()

    def _require_chat(self, chat_id: str) -> ChatSummary:
        chat = self._chats.get(chat_id)
        if chat is None:
            raise ChatNotFound()
        return chat

    def _touch(self, chat_id: str) -> None:
        chat = self._chats[chat_id]
        self._chats[chat_id] = chat.model_copy(update={"updated_at": self._clock.now()})

    def _store_message(
        self,
        chat_id: str,
        *,
        role: MessageRole,
        content: str,
        status: MessageStatus,
        groups: list[ProductGroup] | None = None,
        error_code: ErrorCode | None = None,
    ) -> MessageOut:
        message = MessageOut(
            id=str(uuid4()),
            chat_id=chat_id,
            role=role,
            content=content,
            status=status,
            groups=copy.deepcopy(groups) if groups is not None else [],
            error_code=error_code,
            created_at=self._clock.now(),
        )
        self._messages[message.id] = message
        self._chat_messages[chat_id].append(message.id)
        return message

    async def create_chat(self, title: str) -> ChatSummary:
        now = self._clock.now()
        chat = ChatSummary(id=str(uuid4()), title=title, created_at=now, updated_at=now)
        self._chats[chat.id] = chat
        self._chat_messages[chat.id] = []
        return chat.model_copy(deep=True)

    async def list_chats(self) -> list[ChatSummary]:
        chats = sorted(self._chats.values(), key=lambda c: c.updated_at, reverse=True)
        return [c.model_copy(deep=True) for c in chats]

    async def get_chat(self, chat_id: str) -> ChatDetail:
        chat = self._require_chat(chat_id)
        messages = [
            self._messages[mid].model_copy(deep=True) for mid in self._chat_messages[chat_id]
        ]
        messages.sort(key=lambda m: m.created_at)
        return ChatDetail(**chat.model_dump(), messages=messages)

    async def rename_chat(self, chat_id: str, title: str) -> None:
        chat = self._require_chat(chat_id)
        self._chats[chat_id] = chat.model_copy(update={"title": title})

    async def add_message(
        self,
        chat_id: str,
        *,
        role: MessageRole,
        content: str,
        status: MessageStatus,
        groups: list[ProductGroup] | None = None,
        error_code: ErrorCode | None = None,
    ) -> MessageOut:
        self._require_chat(chat_id)
        message = self._store_message(
            chat_id, role=role, content=content, status=status, groups=groups, error_code=error_code
        )
        self._touch(chat_id)
        return message.model_copy(deep=True)

    async def add_exchange(self, chat_id: str, user_content: str) -> tuple[MessageOut, MessageOut]:
        # Nothing can fail after the check, so both messages are saved or neither is.
        self._require_chat(chat_id)
        user = self._store_message(chat_id, role="user", content=user_content, status="completed")
        assistant = self._store_message(chat_id, role="assistant", content="", status="pending")
        self._touch(chat_id)
        return user.model_copy(deep=True), assistant.model_copy(deep=True)

    async def update_message(
        self,
        message_id: str,
        *,
        content: str | None = None,
        status: MessageStatus | None = None,
        groups: list[ProductGroup] | None = None,
        error_code: ErrorCode | None = None,
        clear_error: bool = False,
    ) -> MessageOut:
        message = self._messages.get(message_id)
        if message is None:
            raise LookupError(f"unknown message id {message_id!r}")
        changes: dict[str, Any] = {}
        if content is not None:
            changes["content"] = content
        if status is not None:
            changes["status"] = status
        if groups is not None:
            changes["groups"] = copy.deepcopy(groups)
        if clear_error:
            changes["error_code"] = None
        if error_code is not None:
            changes["error_code"] = error_code
        updated = message.model_copy(update=changes, deep=True)
        self._messages[message_id] = updated
        self._touch(updated.chat_id)
        return updated.model_copy(deep=True)

    async def fail_pending_messages(self) -> int:
        count = 0
        for message_id, message in self._messages.items():
            if message.status == "pending":
                self._messages[message_id] = message.model_copy(
                    update={"status": "failed", "error_code": "interrupted"}
                )
                count += 1
        return count


# ---------- Agents ----------
def _keyword_from(text: str) -> str:
    """The user text as one search keyword (a keyword is 1-40 characters)."""
    return text.strip()[:40].rstrip()


class FakeShoppingAgent:
    """If the text contains "flight", answers with text only. Otherwise searches with
    `keywords=[user_text]` and returns one group labeled with the text, carrying that
    search's filters. When nothing matches, the group is empty (the "no matches" signal)."""

    def __init__(self, catalog: ProductCatalog) -> None:
        self._catalog = catalog

    async def respond(self, *, history: list[MessageOut], user_text: str) -> AgentReply:
        if "flight" in user_text.lower():
            return AgentReply(
                content="I can only help with products from the catalog, not flights."
            )
        query = SearchQuery(keywords=[_keyword_from(user_text)])
        result = await self._catalog.search(query)
        record = ToolCallRecord(name="search_products", arguments={"keywords": query.keywords})
        group = ProductGroup(
            label=user_text,
            products=result.products,
            filters=SearchFilters.model_validate(query.model_dump(exclude={"limit"})),
        )
        content = (
            f'Here is what I found for "{user_text}".'
            if result.products
            else f'I found no products for "{user_text}".'
        )
        return AgentReply(content=content, groups=[group], tool_calls=[record])


class FailingShoppingAgent:
    """Always raises the given error."""

    def __init__(self, error: AppError) -> None:
        self._error = error

    async def respond(self, *, history: list[MessageOut], user_text: str) -> AgentReply:
        raise self._error


# ---------- LLM clients ----------
@dataclass(frozen=True)
class RecordedLlmCall:
    system: str
    messages: list[LlmMessage]
    tools: list[ToolSpec]


class ScriptedLlmClient:
    """Returns the given responses in order and records every call in `.calls`.
    Raises `AssertionError` when it runs out."""

    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = [r.model_copy(deep=True) for r in responses]
        self.calls: list[RecordedLlmCall] = []

    async def generate(
        self,
        *,
        system: str,
        messages: list[LlmMessage],
        tools: list[ToolSpec],
    ) -> LlmResponse:
        self.calls.append(
            RecordedLlmCall(
                system=system,
                messages=[m.model_copy(deep=True) for m in messages],
                tools=[t.model_copy(deep=True) for t in tools],
            )
        )
        index = len(self.calls) - 1
        if index >= len(self._responses):
            raise AssertionError(
                f"ScriptedLlmClient ran out of responses: call {index + 1}, "
                f"only {len(self._responses)} scripted"
            )
        return self._responses[index].model_copy(deep=True)


class RuleBasedFakeLlm:
    """Deterministic `LlmClient` for e2e runs (no key, no network):

    - last user text contains "flight" -> text only;
    - no tool results yet in this turn -> one response with `declare_requests` (one request
      "r1", label = the user text, no limits) and `search_products(request_id="r1",
      keywords=[<last user text>])`. If the text contains "alternatives", the same search
      also runs with `related: true`, so e2e sees a related group;
    - otherwise -> `show_results` with one group per `search_id` returned in this turn,
      label = the user text (related searches: "Similar to <text>"), no `product_ids` (the
      whole search is shown). A search with 0 results still gets its group, so the UI shows
      "No matches" (an empty related group is dropped by the server);
    - text only when no search in this turn succeeded, or when `show_results` was already
      rejected once (so it never loops).
    """

    MAX_GROUPS = 4

    def __init__(self) -> None:
        self._counter = 0

    def _next_id(self) -> str:
        self._counter += 1
        return f"fake-call-{self._counter}"

    async def generate(
        self,
        *,
        system: str,
        messages: list[LlmMessage],
        tools: list[ToolSpec],
    ) -> LlmResponse:
        last_user_index = max(
            (i for i, m in enumerate(messages) if m.role == "user" and m.text is not None),
            default=None,
        )
        if last_user_index is None:
            return LlmResponse(text="What are you looking for?")
        user_text = messages[last_user_index].text or ""
        if "flight" in user_text.lower():
            return LlmResponse(text="I can only help with products from the catalog, not flights.")

        turn_results = [
            result
            for message in messages[last_user_index + 1 :]
            if message.role == "tool"
            for result in message.tool_results
        ]
        if not turn_results:
            return LlmResponse(tool_calls=self._declare_and_search(user_text))
        if any(r.name == "show_results" for r in turn_results):
            # show_results was rejected once; end the turn without products.
            return LlmResponse(text=f'Here is what I found for "{user_text}".')
        return self._show_results(user_text, turn_results)

    def _declare_and_search(self, user_text: str) -> list[ToolCall]:
        """The first response of a turn: declare one request, then search for the text (and
        once more as a related search when the text asks for "alternatives")."""
        keywords = [_keyword_from(user_text)]
        calls = [
            ToolCall(
                id=self._next_id(),
                name="declare_requests",
                arguments={"requests": [{"id": "r1", "label": user_text[:120]}]},
            ),
            ToolCall(
                id=self._next_id(),
                name="search_products",
                arguments={"request_id": "r1", "keywords": keywords},
            ),
        ]
        if "alternatives" in user_text.lower():
            calls.append(
                ToolCall(
                    id=self._next_id(),
                    name="search_products",
                    arguments={"request_id": "r1", "keywords": keywords, "related": True},
                )
            )
        return calls

    def _show_results(self, user_text: str, turn_results: list[ToolResult]) -> LlmResponse:
        """`show_results` with one group per search of this turn; text only when no search
        succeeded."""
        search_ids: list[str] = []
        related_ids: set[str] = set()
        found_products = False
        for result in turn_results:
            if result.name != "search_products" or result.is_error:
                continue
            search_id = result.content.get("search_id")
            if isinstance(search_id, str) and search_id not in search_ids:
                search_ids.append(search_id)
                if result.content.get("related") is True:
                    related_ids.add(search_id)
                else:
                    found_products = found_products or bool(result.content.get("products"))
        if not search_ids:
            return LlmResponse(text=f'I could not search for "{user_text}".')
        message = (
            f'Here is what I found for "{user_text}".'
            if found_products
            else f'I found no products for "{user_text}".'
        )
        groups = [
            {
                "label": f"Similar to {user_text}" if search_id in related_ids else user_text,
                "search_id": search_id,
            }
            for search_id in search_ids[: self.MAX_GROUPS]
        ]
        return LlmResponse(
            tool_calls=[
                ToolCall(
                    id=self._next_id(),
                    name="show_results",
                    arguments={"message": message, "groups": groups},
                )
            ]
        )


def _static_protocol_checks() -> None:  # pragma: no cover - checked by mypy, never run
    if TYPE_CHECKING:
        catalog: ProductCatalog = FakeCatalog()
        _repo: ChatRepository = InMemoryChatRepository()
        _agent: ShoppingAgent = FakeShoppingAgent(catalog)
        _failing: ShoppingAgent = FailingShoppingAgent(AppError())
        _scripted: LlmClient = ScriptedLlmClient([])
        _rules: LlmClient = RuleBasedFakeLlm()
