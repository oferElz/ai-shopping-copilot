"""`ChatService`: the message lifecycle behind the API.

It depends only on the `ChatRepository` and `ShoppingAgent` protocols, so it works with any
implementation (SQLite or in-memory; the real agent or a fake).

One instance serves every request of the app (`app/api/deps.py`), because it holds state that
only works when shared:
- a lock per chat: a second send to the same chat waits, so two replies never interleave and
  the second one's history includes the first reply;
- the ids of the replies an agent is working on right now ("in progress"). A `pending` reply
  that is not in progress can never finish, so a read settles it as `failed`/`interrupted`.

Both live in this process. Several server workers would need a lock in the database instead.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from app.config import Settings
from app.contracts.errors import AppError, InvalidRequest, StorageFull, StorageUnavailable
from app.contracts.protocols import ChatRepository, ShoppingAgent
from app.contracts.schemas import (
    ChatDetail,
    ChatListResponse,
    ChatSummary,
    MessageOut,
    SendMessageRequest,
    SendMessageResponse,
    StorageNotice,
)

logger = logging.getLogger(__name__)

NEW_CHAT_TITLE = "New chat"
TITLE_MAX_CHARS = 60
ELLIPSIS = "…"

_STORAGE_ERRORS = (StorageFull, StorageUnavailable)


def make_title(text: str, max_chars: int = TITLE_MAX_CHARS) -> str:
    """The first `max_chars` characters of `text`, cut at a word boundary, with `…` if cut.

    Whitespace runs (including newlines) become one space, so the sidebar shows one line.
    A single word longer than `max_chars` is cut inside the word.
    """
    clean = " ".join(text.split())
    if len(clean) <= max_chars:
        return clean
    head = clean[:max_chars]
    if clean[max_chars] != " ":
        space = head.rfind(" ")
        if space > 0:
            head = head[:space]
    return head.rstrip() + ELLIPSIS


@dataclass
class _ChatLock:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0  # holders and waiters; the entry is dropped when it reaches 0


class ChatService:
    def __init__(
        self, repository: ChatRepository, agent: ShoppingAgent, settings: Settings
    ) -> None:
        self._repo = repository
        self._agent = agent
        self._settings = settings
        self._locks: dict[str, _ChatLock] = {}
        self._in_progress: set[str] = set()  # reply ids the agent is working on

    async def create_chat(self) -> ChatSummary:
        return await self._repo.create_chat(NEW_CHAT_TITLE)

    async def list_chats(self, notice: StorageNotice | None) -> ChatListResponse:
        return ChatListResponse(chats=await self._repo.list_chats(), storage_notice=notice)

    async def get_chat(self, chat_id: str) -> ChatDetail:
        """The chat, with every `pending` reply that is not in progress settled as
        `failed`/`interrupted` (saved if possible), so it never stays "Searching…".

        Settling happens under the chat's lock, on a fresh read. While a send runs in this
        chat, the chat is returned as stored: the send settles its own reply, and an older
        stuck reply is settled by the first read after it. Without the lock, a read that
        started before a send finished could overwrite its `completed` reply.
        """
        chat = await self._repo.get_chat(chat_id)
        if not any(self._is_stuck(m) for m in chat.messages) or chat_id in self._locks:
            return chat
        async with self._chat_lock(chat_id):
            chat = await self._repo.get_chat(chat_id)
            messages = [await self._settle(m) if self._is_stuck(m) else m for m in chat.messages]
        return chat.model_copy(update={"messages": messages})

    async def send_message(self, chat_id: str, request: SendMessageRequest) -> SendMessageResponse:
        # 1. One send at a time per chat; a second one waits here.
        async with self._chat_lock(chat_id):
            # 2. The chat must exist (ChatNotFound -> 404). Read after the lock, so a reply
            #    that finished while this send waited is part of the history.
            chat = await self._repo.get_chat(chat_id)
            text = request.content

            # 3. Save the user message and the pending reply together, or check and reuse
            #    both messages on a retry.
            if request.retry_of_message_id is None:
                earlier = chat.messages
                user_message, reply = await self._repo.add_exchange(chat_id, text)
            else:
                user_message, old_reply, earlier = self._check_retry(chat, request)
                reply = await self._repo.update_message(
                    old_reply.id, status="pending", content="", groups=[], clear_error=True
                )

            # 4-6. Title, history, agent, outcome. The reply is in progress until it settles.
            reply_id = reply.id
            self._in_progress.add(reply_id)
            try:
                reply = await self._produce_reply(chat, reply_id, text, earlier)
            finally:
                self._in_progress.discard(reply_id)

        # 7. Both messages.
        return SendMessageResponse(user_message=user_message, assistant_message=reply)

    async def _produce_reply(
        self, chat: ChatDetail, reply_id: str, text: str, earlier: list[MessageOut]
    ) -> MessageOut:
        """Steps 4-6 for a saved `pending` reply. Returns the `completed` reply, or saves the
        reply as `failed` and re-raises."""
        try:
            if chat.title == NEW_CHAT_TITLE:
                await self._repo.rename_chat(chat.id, make_title(text))
        except _STORAGE_ERRORS as exc:
            await self._try_save_failed(reply_id, exc)
            raise

        try:
            answer = await self._agent.respond(history=self._history(earlier), user_text=text)
        except AppError as exc:
            # If this save fails too, its storage error goes to the client; the reply is no
            # longer in progress, so the next read settles it as interrupted.
            await self._repo.update_message(reply_id, status="failed", error_code=exc.code)
            raise
        except Exception:
            # A bug in the agent: keep the chat retryable. Not logged here: the app logs every
            # unexpected exception once, with its stack trace (`app.main`).
            await self._repo.update_message(reply_id, status="failed", error_code="internal_error")
            raise

        if answer.tool_calls:
            logger.info(
                "Chat %s reply used tools: %s",
                chat.id,
                [call.name for call in answer.tool_calls],
            )
        try:
            return await self._repo.update_message(
                reply_id, status="completed", content=answer.content, groups=answer.groups
            )
        except _STORAGE_ERRORS as exc:
            await self._try_save_failed(reply_id, exc)
            raise

    async def _try_save_failed(
        self, reply_id: str, error: StorageFull | StorageUnavailable
    ) -> None:
        """One attempt to save the reply as `failed` after a storage error. If it fails as
        well, the reply stays `pending` and the next read settles it as interrupted."""
        try:
            await self._repo.update_message(reply_id, status="failed", error_code=error.code)
        except _STORAGE_ERRORS:
            logger.warning(
                "Could not save reply %s as failed (%s); it will read as interrupted",
                reply_id,
                error.code,
            )

    def _is_stuck(self, message: MessageOut) -> bool:
        return message.status == "pending" and message.id not in self._in_progress

    async def _settle(self, message: MessageOut) -> MessageOut:
        """A stuck reply as `failed`/`interrupted`: saved if possible, returned as failed
        either way."""
        try:
            return await self._repo.update_message(
                message.id, status="failed", error_code="interrupted"
            )
        except _STORAGE_ERRORS:
            logger.warning("Could not save stuck reply %s as interrupted", message.id)
            return message.model_copy(update={"status": "failed", "error_code": "interrupted"})

    @asynccontextmanager
    async def _chat_lock(self, chat_id: str) -> AsyncIterator[None]:
        entry = self._locks.get(chat_id)
        if entry is None:
            entry = self._locks[chat_id] = _ChatLock()
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            entry.users -= 1
            if entry.users == 0:
                del self._locks[chat_id]

    def _history(self, earlier: list[MessageOut]) -> list[MessageOut]:
        limit = self._settings.history_max_messages
        if limit <= 0:
            return []
        completed = [m for m in earlier if m.status == "completed"]
        return completed[-limit:]

    def _check_retry(
        self, chat: ChatDetail, request: SendMessageRequest
    ) -> tuple[MessageOut, MessageOut, list[MessageOut]]:
        """Retry rules. Returns (user message, reply to reuse, messages
        before the user message). Raises `InvalidRequest` when the retry is not allowed."""
        messages = chat.messages
        user_indexes = [i for i, m in enumerate(messages) if m.role == "user"]
        if not user_indexes:
            raise InvalidRequest("There is no message to retry in this chat.")
        last_user_index = user_indexes[-1]
        user_message = messages[last_user_index]
        if user_message.id != request.retry_of_message_id:
            raise InvalidRequest("Only the last message in a chat can be retried.")
        following = messages[last_user_index + 1 : last_user_index + 2]
        reply = following[0] if following else None
        if (
            reply is None
            or reply.role != "assistant"
            or not (reply.status == "failed" or self._is_stuck(reply))
        ):
            raise InvalidRequest("This message has no failed reply to retry.")
        if user_message.content != request.content:
            raise InvalidRequest("A retry must send the same text as the original message.")
        return user_message, reply, messages[:last_user_index]
