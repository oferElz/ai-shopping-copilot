"""Boundaries between parts: the interfaces each implementation and fake must satisfy.

All `ChatRepository` methods may raise `StorageFull` or `StorageUnavailable`.
"""

from typing import Protocol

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
    ProductGroup,
    SearchQuery,
    SearchResult,
    ToolSpec,
)


class ChatRepository(Protocol):
    async def create_chat(self, title: str) -> ChatSummary: ...

    async def list_chats(self) -> list[ChatSummary]:
        """Newest `updated_at` first."""
        ...

    async def get_chat(self, chat_id: str) -> ChatDetail:
        """Raises `ChatNotFound`. Messages oldest first; a row that can't be parsed is
        skipped and logged (warning)."""
        ...

    async def rename_chat(self, chat_id: str, title: str) -> None:
        """Raises `ChatNotFound`."""
        ...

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
        """Bumps `chat.updated_at`. Raises `ChatNotFound`."""
        ...

    async def add_exchange(self, chat_id: str, user_content: str) -> tuple[MessageOut, MessageOut]:
        """In ONE transaction: save the user message (`completed`) and an empty assistant
        message (`pending`), and bump `chat.updated_at`. Returns (user, assistant). On any
        failure neither message is saved. Raises `ChatNotFound`."""
        ...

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
        """`None` = unchanged. Bumps `chat.updated_at`. Unknown id -> `LookupError`
        (programming error -> 500)."""
        ...

    async def fail_pending_messages(self) -> int:
        """Startup: every pending message -> failed with `error_code="interrupted"`.
        Returns how many."""
        ...


class ProductCatalog(Protocol):
    async def list_categories(self) -> list[str]:
        """Category slugs; cached. Raises `CatalogUnavailable`."""
        ...

    async def search(self, query: SearchQuery) -> SearchResult:
        """Which products are candidates:
        - keywords only: one keyword search per keyword, run concurrently, merged in
          first-seen order (all hits of the 1st keyword, then new hits of the 2nd, ...);
        - category (with or without keywords): every product of that category. Keywords never
          remove one; they only rank: the products that mention a keyword come first, then
          the rest, both in catalog order (the rule is in `app.contracts.keywords`);
        - neither: every product.
        Then: every result matches category / max_price / min_rating (inclusive); when
        min_rating is set, products without a rating are excluded; sorted by sort_by
        ("relevance" keeps the candidate order); unique ids; `total_matches` = the count
        before the limit; len(products) <= limit; `keyword_matches` = the returned ids that
        mention a keyword. Unknown category -> no products, total 0.
        Raises `CatalogUnavailable`."""
        ...


class LlmClient(Protocol):
    async def generate(
        self,
        *,
        system: str,
        messages: list[LlmMessage],
        tools: list[ToolSpec],
    ) -> LlmResponse:
        """Raises `LlmRateLimited`, `LlmUnavailable`."""
        ...


class ShoppingAgent(Protocol):
    async def respond(self, *, history: list[MessageOut], user_text: str) -> AgentReply:
        """history: completed messages only, oldest first, already bounded by the caller.
        Raises `LlmRateLimited`, `LlmUnavailable`, `CatalogUnavailable`."""
        ...
