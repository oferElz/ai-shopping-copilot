"""Shared data shapes: API bodies, tool arguments, catalog results and model messages."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

SortOption = Literal["relevance", "price_asc", "price_desc", "rating_desc"]
MessageRole = Literal["user", "assistant"]
MessageStatus = Literal["pending", "completed", "failed"]
GroupKind = Literal["match", "related"]
ErrorCode = Literal[
    "validation_error",
    "chat_not_found",
    "rate_limited",
    "llm_unavailable",
    "catalog_unavailable",
    "storage_unavailable",
    "storage_full",
    "internal_error",
    "not_found",  # HTTP only: an unknown route (404/405); unknown chats stay "chat_not_found"
    "interrupted",  # message-level only: a pending reply that is no longer running
]


# ---------- Products ----------
class ProductCard(BaseModel):
    # Fields with defaults are always serialized, so the response schema lists them as required.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: int
    title: str
    description: str  # full text; the UI shows all of it
    price: float = Field(ge=0)  # USD
    thumbnail: str  # image URL from DummyJSON
    category: str
    brand: str | None = None
    rating: float | None = Field(default=None, ge=0, le=5)
    tags: list[str] = Field(default_factory=list)  # lets the model judge relevance


class SearchFilters(BaseModel):
    """The real arguments of the search behind a group (not shown in the UI; tests and evals
    check them)."""

    # Fields with defaults are always serialized, so the response schema lists them as required.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    keywords: list[str] = Field(default_factory=list)
    category: str | None = None
    max_price: float | None = None
    min_rating: float | None = None
    sort_by: SortOption = "relevance"


class RequestLimits(BaseModel):
    """The hard limits the model declared for one user request in one turn.
    Code enforces them on that request's match groups. `None` = no limit."""

    # Fields with defaults are always serialized, so the response schema lists them as required.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    max_price: float | None = None  # USD, inclusive
    min_rating: float | None = None  # inclusive


class ProductGroup(BaseModel):
    """One group = one search. `products` may be empty: "no matches for <label>".

    `kind`: "match" = the products fit the request and respect its declared
    limits; "related" = other options outside the request (over its limits, or not confirmed
    to have a requested attribute). `request_limits` = the declared limits of the request the
    group belongs to; `None` in older snapshots, saved without declared limits."""

    # Fields with defaults are always serialized, so the response schema lists them as required.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    label: str  # e.g. "Laptops under $1,000"
    products: list[ProductCard]
    # Older snapshots have no filters: they load with the defaults.
    filters: SearchFilters = Field(default_factory=SearchFilters)
    # Snapshots saved before declared requests have neither: a match group without limits.
    kind: GroupKind = "match"
    request_limits: RequestLimits | None = None


# ---------- Chats (API) ----------
class MessageOut(BaseModel):
    # Fields with defaults are always serialized, so the response schema lists them as required.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: str
    chat_id: str
    role: MessageRole
    content: str
    status: MessageStatus
    groups: list[ProductGroup] = Field(default_factory=list)
    error_code: ErrorCode | None = None
    created_at: datetime


class ChatSummary(BaseModel):
    id: str
    title: str  # "New chat" until the first user message
    created_at: datetime
    updated_at: datetime


class ChatDetail(ChatSummary):
    messages: list[MessageOut]  # oldest first


class StorageNotice(BaseModel):
    kind: Literal["recovered_from_corruption"]
    message: str  # user-facing sentence
    backup_file: str  # file name of the moved-aside database
    occurred_at: datetime


class ChatListResponse(BaseModel):
    # Fields with defaults are always serialized, so the response schema lists them as required.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    chats: list[ChatSummary]  # newest updated_at first
    storage_notice: StorageNotice | None = None


class SendMessageRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=2000)  # stripped; whitespace-only -> 422
    retry_of_message_id: str | None = None  # rules in `ChatService._check_retry`


class SendMessageResponse(BaseModel):
    user_message: MessageOut
    assistant_message: MessageOut


class ErrorResponse(BaseModel):
    code: ErrorCode
    message: str  # user-facing, safe to show


# ---------- Catalog ----------
Keyword = Annotated[str, StringConstraints(min_length=1, max_length=40)]


class SearchQuery(BaseModel):
    # An unknown field (e.g. `query`) is an error, never a silent match-everything.
    model_config = ConfigDict(extra="forbid")

    # Synonyms or alternatives, matched with OR. Each is stripped; empty ones and repeats
    # (ignoring case) are dropped before the 1-5 / 1-40 rules are checked.
    keywords: list[Keyword] = Field(default_factory=list, max_length=5)
    category: str | None = None  # category slug
    max_price: float | None = Field(default=None, ge=0)  # inclusive
    min_rating: float | None = Field(default=None, ge=0, le=5)  # inclusive
    sort_by: SortOption = "relevance"
    limit: int = Field(default=30, ge=1, le=30)

    @field_validator("keywords", mode="before")
    @classmethod
    def _clean_keywords(cls, value: object) -> object:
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


class SearchResult(BaseModel):
    products: list[ProductCard]  # <= limit, after filter, sort and dedupe
    total_matches: int = Field(ge=0)  # matches before the limit was applied
    # Ids of the returned products that mention a keyword: with a category,
    # the keyword rule of `app.contracts.keywords`; for a keyword-only search, every returned
    # product; without keywords, none.
    keyword_matches: list[int] = Field(default_factory=list)


# ---------- Agent ----------
class ToolCallRecord(BaseModel):
    name: str
    arguments: dict[str, Any]


class AgentReply(BaseModel):
    content: str
    groups: list[ProductGroup] = Field(default_factory=list)
    # trace for logs and evals; not stored
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)


# ---------- LLM (provider-neutral) ----------
class ToolSpec(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema object


class ToolCall(BaseModel):
    id: str  # provider id, or generated by the client if the provider has none
    name: str
    arguments: dict[str, Any]


class ToolResult(BaseModel):
    call_id: str
    name: str
    content: dict[str, Any]
    is_error: bool = False


class LlmMessage(BaseModel):
    role: Literal["user", "assistant", "tool"]
    text: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)  # only for role="assistant"
    tool_results: list[ToolResult] = Field(default_factory=list)  # only for role="tool"


class LlmResponse(BaseModel):
    text: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
