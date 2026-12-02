"""HTTP API: the four chat endpoints.

Routes are thin: they call `ChatService`. Errors are `AppError`s, turned into `ErrorResponse`
bodies by the handlers in `app.main`. Paths, status codes, models and declared errors are part
of the OpenAPI contract.
"""

from typing import Any

from fastapi import APIRouter, status

from app.api.deps import ChatServiceDep, ContainerDep
from app.contracts.schemas import (
    ChatDetail,
    ChatListResponse,
    ChatSummary,
    ErrorResponse,
    SendMessageRequest,
    SendMessageResponse,
)

router = APIRouter(prefix="/api", tags=["chats"])

_ERROR_DESCRIPTIONS: dict[int, str] = {
    404: "Chat not found (`chat_not_found`)",
    422: "Invalid request (`validation_error`)",
    429: "The model is rate limited (`rate_limited`)",
    503: "Chat storage is unavailable (`storage_unavailable`)",
    507: "Storage is full (`storage_full`)",
}


_SEND_503 = (
    "The assistant, the catalog or chat storage is unavailable "
    "(`llm_unavailable`, `catalog_unavailable`, `storage_unavailable`)"
)


def _errors(
    *codes: int, overrides: dict[int, str] | None = None
) -> dict[int | str, dict[str, Any]]:
    descriptions = {**_ERROR_DESCRIPTIONS, **(overrides or {})}
    return {code: {"model": ErrorResponse, "description": descriptions[code]} for code in codes}


@router.post(
    "/chats",
    status_code=status.HTTP_201_CREATED,
    response_model=ChatSummary,
    responses=_errors(503, 507),
    operation_id="createChat",
)
async def create_chat(service: ChatServiceDep) -> ChatSummary:
    return await service.create_chat()


@router.get(
    "/chats",
    status_code=status.HTTP_200_OK,
    response_model=ChatListResponse,
    responses=_errors(503),
    operation_id="listChats",
)
async def list_chats(service: ChatServiceDep, container: ContainerDep) -> ChatListResponse:
    return await service.list_chats(container.storage_notice)


@router.get(
    "/chats/{chat_id}",
    status_code=status.HTTP_200_OK,
    response_model=ChatDetail,
    responses=_errors(404, 503),
    operation_id="getChat",
)
async def get_chat(chat_id: str, service: ChatServiceDep) -> ChatDetail:
    return await service.get_chat(chat_id)


@router.post(
    "/chats/{chat_id}/messages",
    status_code=status.HTTP_200_OK,
    response_model=SendMessageResponse,
    responses=_errors(404, 422, 429, 503, 507, overrides={503: _SEND_503}),
    operation_id="sendMessage",
)
async def send_message(
    chat_id: str, body: SendMessageRequest, service: ChatServiceDep
) -> SendMessageResponse:
    return await service.send_message(chat_id, body)
