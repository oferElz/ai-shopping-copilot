"""Startup storage behavior: corruption check, quarantine, migrations and recovery.

1. Create the parent folder.
2. If the file exists, run `PRAGMA quick_check`. If the check fails or the file isn't a SQLite
   database, rename it (and its `-wal` / `-shm` files) to `chat.db.corrupt-<UTC timestamp>`,
   never deleting or overwriting anything, and return a `StorageNotice`.
3. Enable WAL mode and run Alembic migrations to `head`, in a worker thread (Alembic is
   blocking). Then fail every pending message.
"""

import asyncio
import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite
from alembic.config import Config
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from alembic import command
from app.config import BACKEND_DIR, Settings
from app.contracts.errors import StorageUnavailable
from app.contracts.protocols import ChatRepository
from app.contracts.schemas import StorageNotice
from app.persistence.repository import SqliteChatRepository, translate_storage_error

logger = logging.getLogger(__name__)

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
ALEMBIC_DIR = BACKEND_DIR / "alembic"
_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")
_BUSY_TIMEOUT_SECONDS = 5.0
_SQLITE_HEADER = b"SQLite format 3\x00"


@dataclass
class StorageInitResult:
    repository: ChatRepository
    notice: StorageNotice | None
    engine: AsyncEngine  # the caller disposes it on shutdown


def _has_sqlite_header(path: Path) -> bool:
    with path.open("rb") as file:
        header = file.read(len(_SQLITE_HEADER))
    return header in (b"", _SQLITE_HEADER)  # an empty file is a valid empty database


async def _is_healthy(path: Path) -> bool:
    """`PRAGMA quick_check` on an existing file. False when it isn't a SQLite database.

    The header is checked first without SQLite: opening a non-database with SQLite can
    discard its `-wal` file, which must be kept with the quarantined copy.
    """
    if not await asyncio.to_thread(_has_sqlite_header, path):
        logger.warning("Database file %s is not a SQLite database", path)
        return False
    try:
        async with aiosqlite.connect(path) as db:
            cursor = await db.execute("PRAGMA quick_check")
            rows = list(await cursor.fetchall())
    except sqlite3.DatabaseError as exc:
        logger.warning("Database file %s failed to open: %s", path, exc)
        return False
    healthy = [tuple(row) for row in rows] == [("ok",)]
    if not healthy:
        logger.warning("Database file %s failed quick_check: %s", path, rows[:5])
    return healthy


def _quarantine(path: Path, now: datetime) -> Path:
    """Rename the file and its sidecars aside. Never deletes or overwrites a file."""
    stamp = now.strftime("%Y%m%dT%H%M%S")
    backup = path.with_name(f"{path.name}.corrupt-{stamp}")
    n = 1
    while backup.exists() or any(
        backup.with_name(backup.name + s).exists() for s in _SIDECAR_SUFFIXES
    ):
        backup = path.with_name(f"{path.name}.corrupt-{stamp}-{n}")
        n += 1
    path.rename(backup)
    for suffix in _SIDECAR_SUFFIXES:
        sidecar = path.with_name(path.name + suffix)
        if sidecar.exists():
            # A stale WAL would otherwise be replayed into the fresh database.
            sidecar.rename(backup.with_name(backup.name + suffix))
    return backup


def _notice(backup: Path, now: datetime) -> StorageNotice:
    return StorageNotice(
        kind="recovered_from_corruption",
        message=(
            "Your saved chats could not be read because the history file was damaged. "
            f"A new, empty history was started. The old file was kept as {backup.name}."
        ),
        backup_file=backup.name,
        occurred_at=now,
    )


def _enable_foreign_keys(dbapi_connection: Any, connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_engine_for(path: Path) -> AsyncEngine:
    """Async engine for the SQLite file at `path`, with foreign keys on for every connection."""
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{path.as_posix()}",
        connect_args={"timeout": _BUSY_TIMEOUT_SECONDS},
    )
    event.listen(engine.sync_engine, "connect", _enable_foreign_keys)
    return engine


def _alembic_config() -> Config:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ALEMBIC_DIR))
    return config


def _upgrade_to_head(connection: Connection) -> None:
    config = _alembic_config()
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


def _migrate_blocking(path: Path) -> None:
    """WAL mode, then Alembic migrations to `head`. Blocking: run it in a worker thread.

    Alembic reads its scripts from disk and runs migrations synchronously, so it gets its own
    short-lived sync engine (stdlib `sqlite3`) here instead of borrowing the app's async one.
    """
    engine = create_engine(
        f"sqlite:///{path.as_posix()}", connect_args={"timeout": _BUSY_TIMEOUT_SECONDS}
    )
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            conn.commit()
        with engine.begin() as conn:
            _upgrade_to_head(conn)
    finally:
        engine.dispose()


async def migrate(path: Path) -> None:
    """WAL mode and Alembic migrations to `head`, off the event loop (Alembic is blocking)."""
    await asyncio.to_thread(_migrate_blocking, path)


async def init_storage(settings: Settings) -> StorageInitResult:
    path = settings.database_path
    notice: StorageNotice | None = None
    try:
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        if await asyncio.to_thread(path.exists) and not await _is_healthy(path):
            now = datetime.now(UTC)
            backup = await asyncio.to_thread(_quarantine, path, now)
            logger.error("Corrupt chat database moved aside to %s; starting fresh", backup)
            notice = _notice(backup, now)
    except OSError as exc:
        logger.error("Could not prepare chat storage at %s: %s", path, exc)
        raise StorageUnavailable() from exc

    try:
        await migrate(path)
    except (SQLAlchemyError, sqlite3.Error) as exc:
        error = translate_storage_error(exc)
        logger.error("Chat storage migration failed (%s): %s", error.code, exc)
        raise error from exc

    engine = create_engine_for(path)
    repository = SqliteChatRepository(async_sessionmaker(engine, expire_on_commit=False))
    try:
        interrupted = await repository.fail_pending_messages()
    except Exception:
        await engine.dispose()
        raise
    if interrupted:
        logger.info("Marked %d pending message(s) as interrupted", interrupted)
    return StorageInitResult(repository=repository, notice=notice, engine=engine)
