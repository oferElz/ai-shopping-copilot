"""`SqliteChatRepository`: the `ChatRepository` protocol on SQLite.

- Each method runs in one transaction (`session.begin()`).
- Library errors are translated: "database or disk is full" -> `StorageFull`; any other
  database error -> `StorageUnavailable`. No SQLAlchemy or sqlite3 exception leaves this class.
- A message row that fails validation is skipped with a warning, so one bad row never hides
  the rest of a chat.
"""

import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.contracts.errors import ChatNotFound, StorageFull, StorageUnavailable
from app.contracts.schemas import (
    ChatDetail,
    ChatSummary,
    ErrorCode,
    MessageOut,
    MessageRole,
    MessageStatus,
    ProductGroup,
)
from app.persistence.models import ChatRow, MessageRow

logger = logging.getLogger(__name__)

_GROUPS = TypeAdapter(list[ProductGroup])
_DISK_FULL = "database or disk is full"


def _encode_groups(groups: list[ProductGroup] | None) -> str:
    return _GROUPS.dump_json(groups or []).decode("utf-8")


def translate_storage_error(exc: BaseException) -> StorageFull | StorageUnavailable:
    """Map a SQLAlchemy / sqlite3 error to the contract error types."""
    if _DISK_FULL in str(exc).lower():
        return StorageFull()
    return StorageUnavailable()


class _MonotonicClock:
    """UTC timestamps that always increase, so message order is stable even when the system
    clock has coarse resolution (Windows) or two writes land in the same microsecond."""

    def __init__(self) -> None:
        self._last = datetime.min.replace(tzinfo=UTC)

    def now(self) -> datetime:
        current = datetime.now(UTC)
        if current <= self._last:
            current = self._last + timedelta(microseconds=1)
        self._last = current
        return current


def _chat_summary(row: ChatRow) -> ChatSummary:
    return ChatSummary(
        id=row.id, title=row.title, created_at=row.created_at, updated_at=row.updated_at
    )


def _message_out(row: MessageRow) -> MessageOut:
    """Raises `ValidationError` when the stored row is not a valid message."""
    groups = _GROUPS.validate_json(row.groups_json)
    return MessageOut.model_validate(
        {
            "id": row.id,
            "chat_id": row.chat_id,
            "role": row.role,
            "content": row.content,
            "status": row.status,
            "groups": groups,
            "error_code": row.error_code,
            "created_at": row.created_at,
        }
    )


class SqliteChatRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory
        self._clock = _MonotonicClock()

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[AsyncSession]:
        try:
            async with self._sessions() as session, session.begin():
                yield session
        except (SQLAlchemyError, sqlite3.Error) as exc:
            error = translate_storage_error(exc)
            logger.error("Chat storage error (%s): %s", error.code, exc)
            raise error from exc

    async def _require_chat(self, session: AsyncSession, chat_id: str) -> ChatRow:
        row = await session.get(ChatRow, chat_id)
        if row is None:
            raise ChatNotFound()
        return row

    async def _touch(self, session: AsyncSession, chat_id: str) -> None:
        await session.execute(
            update(ChatRow).where(ChatRow.id == chat_id).values(updated_at=self._clock.now())
        )

    async def create_chat(self, title: str) -> ChatSummary:
        now = self._clock.now()
        row = ChatRow(id=str(uuid4()), title=title, created_at=now, updated_at=now)
        async with self._transaction() as session:
            session.add(row)
        return _chat_summary(row)

    async def list_chats(self) -> list[ChatSummary]:
        async with self._transaction() as session:
            result = await session.scalars(
                select(ChatRow).order_by(ChatRow.updated_at.desc(), ChatRow.id)
            )
            rows = list(result)
        chats: list[ChatSummary] = []
        for row in rows:
            try:
                chats.append(_chat_summary(row))
            except ValidationError as exc:
                logger.warning("Skipping unreadable chat row %s: %s", row.id, exc)
        return chats

    async def get_chat(self, chat_id: str) -> ChatDetail:
        async with self._transaction() as session:
            chat_row = await self._require_chat(session, chat_id)
            result = await session.scalars(
                select(MessageRow)
                .where(MessageRow.chat_id == chat_id)
                .order_by(MessageRow.created_at, MessageRow.id)
            )
            message_rows = list(result)
        try:
            summary = _chat_summary(chat_row)
        except ValidationError as exc:
            logger.error("Unreadable chat row %s: %s", chat_id, exc)
            raise StorageUnavailable() from exc
        messages: list[MessageOut] = []
        for row in message_rows:
            try:
                messages.append(_message_out(row))
            except ValidationError as exc:
                logger.warning(
                    "Skipping unreadable message row %s in chat %s: %s", row.id, chat_id, exc
                )
        return ChatDetail(**summary.model_dump(), messages=messages)

    async def rename_chat(self, chat_id: str, title: str) -> None:
        async with self._transaction() as session:
            row = await self._require_chat(session, chat_id)
            row.title = title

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
        async with self._transaction() as session:
            chat = await self._require_chat(session, chat_id)
            row = self._new_message(
                chat_id,
                role=role,
                content=content,
                status=status,
                groups=groups,
                error_code=error_code,
            )
            session.add(row)
            chat.updated_at = row.created_at
        return _message_out(row)

    async def add_exchange(self, chat_id: str, user_content: str) -> tuple[MessageOut, MessageOut]:
        """The user message (`completed`) and an empty reply (`pending`) in ONE transaction,
        so a send never leaves a user message without its reply."""
        async with self._transaction() as session:
            chat = await self._require_chat(session, chat_id)
            user = self._new_message(chat_id, role="user", content=user_content, status="completed")
            reply = self._new_message(chat_id, role="assistant", content="", status="pending")
            session.add_all([user, reply])
            chat.updated_at = reply.created_at
        return _message_out(user), _message_out(reply)

    def _new_message(
        self,
        chat_id: str,
        *,
        role: MessageRole,
        content: str,
        status: MessageStatus,
        groups: list[ProductGroup] | None = None,
        error_code: ErrorCode | None = None,
    ) -> MessageRow:
        return MessageRow(
            id=str(uuid4()),
            chat_id=chat_id,
            role=role,
            content=content,
            status=status,
            groups_json=_encode_groups(groups),
            error_code=error_code,
            created_at=self._clock.now(),
        )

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
        async with self._transaction() as session:
            row = await session.get(MessageRow, message_id)
            if row is None:
                raise LookupError(f"unknown message id {message_id!r}")
            changes: dict[str, Any] = {}
            if content is not None:
                changes["content"] = content
            if status is not None:
                changes["status"] = status
            if groups is not None:
                changes["groups_json"] = _encode_groups(groups)
            if clear_error:
                changes["error_code"] = None
            if error_code is not None:
                changes["error_code"] = error_code
            for name, value in changes.items():
                setattr(row, name, value)
            await self._touch(session, row.chat_id)
        return _message_out(row)

    async def fail_pending_messages(self) -> int:
        async with self._transaction() as session:
            result = await session.execute(
                update(MessageRow)
                .where(MessageRow.status == "pending")
                .values(status="failed", error_code="interrupted")
                .returning(MessageRow.id)
            )
            count = len(result.all())
        return count
