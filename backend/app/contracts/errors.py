"""Error model: every error the app can return, with its HTTP status and code.

Each implementation translates its library's exceptions into these types. No `httpx`,
`sqlalchemy` or `google.genai` exception may cross a boundary.
"""

from typing import ClassVar

from app.contracts.schemas import ErrorCode


class AppError(Exception):
    code: ClassVar[ErrorCode] = "internal_error"
    http_status: ClassVar[int] = 500
    default_message: ClassVar[str] = "Something went wrong. Please try again."

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class InvalidRequest(AppError):
    code = "validation_error"
    http_status = 422
    default_message = "The request is not valid. Please check it and try again."


class ChatNotFound(AppError):
    code = "chat_not_found"
    http_status = 404
    default_message = "This chat no longer exists."


class NotFound(AppError):
    """An unknown route (404) or a method the route doesn't have (405). Not for chats."""

    code = "not_found"
    http_status = 404
    default_message = "This address does not exist."


class LlmRateLimited(AppError):
    code = "rate_limited"
    http_status = 429
    default_message = "The assistant is busy right now. Please try again in a minute."


class LlmUnavailable(AppError):
    code = "llm_unavailable"
    http_status = 503
    default_message = "The assistant is not available right now. Please try again later."


class CatalogUnavailable(AppError):
    code = "catalog_unavailable"
    http_status = 503
    default_message = "The product catalog is not available right now. Please try again later."


class StorageUnavailable(AppError):
    code = "storage_unavailable"
    http_status = 503
    default_message = "Chat history is not available right now. Please try again later."


class StorageFull(AppError):
    code = "storage_full"
    http_status = 507
    default_message = "Storage is full, so this chat could not be saved. Free some disk space."
