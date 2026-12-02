"""Startup storage behavior and runtime error translation."""

import json
import logging
import sqlite3
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiosqlite
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import Settings
from app.contracts.errors import ChatNotFound, StorageFull, StorageUnavailable
from app.contracts.schemas import ProductCard, ProductGroup, SearchFilters
from app.persistence import storage as storage_module
from app.persistence.storage import StorageInitResult, init_storage

GROUP = ProductGroup(
    label="Headphones",
    products=[
        ProductCard(
            id=101,
            title="Apple AirPods Max Silver",
            description="Premium over-ear headphones.",
            price=549.99,
            thumbnail="https://cdn.dummyjson.com/x/thumbnail.webp",
            category="mobile-accessories",
            brand="Apple",
            rating=3.47,
        )
    ],
)


async def _reopen(settings: Settings) -> StorageInitResult:
    return await init_storage(settings)


# ---------- startup ----------
async def test_fresh_start_creates_database_without_notice(settings: Settings) -> None:
    assert not settings.database_path.parent.exists()
    result = await init_storage(settings)
    try:
        assert settings.database_path.is_file()
        assert result.notice is None
        assert await result.repository.list_chats() == []
    finally:
        await result.engine.dispose()


async def test_wal_mode_and_migrations_at_head(storage: StorageInitResult) -> None:
    async with storage.engine.connect() as conn:
        mode = (await conn.exec_driver_sql("PRAGMA journal_mode")).scalar_one()
        version = (await conn.exec_driver_sql("SELECT version_num FROM alembic_version")).all()
        tables = {
            row[0]
            for row in (
                await conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='table'")
            ).all()
        }
    assert mode.lower() == "wal"
    assert [tuple(v) for v in version] == [("0001_initial",)]
    assert {"chats", "messages"} <= tables


async def test_valid_database_keeps_chats_and_gives_no_notice(settings: Settings) -> None:
    first = await init_storage(settings)
    chat = await first.repository.create_chat("Kept")
    await first.repository.add_message(
        chat.id, role="assistant", content="Here", status="completed", groups=[GROUP]
    )
    await first.engine.dispose()

    second = await _reopen(settings)
    try:
        assert second.notice is None
        detail = await second.repository.get_chat(chat.id)
        assert detail.title == "Kept"
        assert detail.messages[0].groups == [GROUP]
        assert not list(settings.database_path.parent.glob("*.corrupt-*"))
    finally:
        await second.engine.dispose()


async def test_garbage_file_is_quarantined_and_a_fresh_db_is_created(settings: Settings) -> None:
    path = settings.database_path
    path.parent.mkdir(parents=True)
    garbage = b"this is not a sqlite database" * 200
    path.write_bytes(garbage)
    wal = path.with_name(path.name + "-wal")
    wal.write_bytes(b"stale wal")

    result = await init_storage(settings)
    try:
        notice = result.notice
        assert notice is not None
        assert notice.kind == "recovered_from_corruption"
        assert notice.backup_file.startswith("chat.db.corrupt-")
        assert notice.backup_file in notice.message
        assert notice.occurred_at.tzinfo is not None

        backup = path.with_name(notice.backup_file)
        assert backup.read_bytes() == garbage  # moved, never deleted or overwritten
        assert backup.with_name(backup.name + "-wal").read_bytes() == b"stale wal"

        # The fresh database works.
        chat = await result.repository.create_chat("New chat")
        assert [c.id for c in await result.repository.list_chats()] == [chat.id]
    finally:
        await result.engine.dispose()

    # The next start sees a healthy database: no new notice, the old backup is untouched.
    again = await _reopen(settings)
    try:
        assert again.notice is None
        assert len(list(path.parent.glob("chat.db.corrupt-*[0-9]"))) == 1
    finally:
        await again.engine.dispose()


async def test_damaged_pages_fail_quick_check_and_are_quarantined(settings: Settings) -> None:
    first = await init_storage(settings)
    for i in range(50):
        chat = await first.repository.create_chat(f"chat {i}")
        await first.repository.add_message(
            chat.id, role="user", content="x" * 500, status="completed"
        )
    await first.engine.dispose()

    path = settings.database_path
    data = bytearray(path.read_bytes())
    assert len(data) > 4096 * 4
    data[4096 * 2 : 4096 * 4] = b"\xff" * (4096 * 2)  # wreck pages 3-4, keep the header
    path.write_bytes(bytes(data))

    result = await _reopen(settings)
    try:
        assert result.notice is not None
        assert path.with_name(result.notice.backup_file).read_bytes() == bytes(data)
        assert await result.repository.list_chats() == []
    finally:
        await result.engine.dispose()


async def test_quarantine_never_overwrites_an_existing_backup(settings: Settings) -> None:
    path = settings.database_path
    path.parent.mkdir(parents=True)
    path.write_bytes(b"garbage one" * 100)
    first = await init_storage(settings)
    await first.engine.dispose()
    assert first.notice is not None

    # Corrupt again within the same second: a second, distinct backup is created.
    for leftover in path.parent.glob("chat.db*"):
        if "corrupt" not in leftover.name:
            leftover.unlink()
    path.write_bytes(b"garbage two" * 100)
    second = await init_storage(settings)
    await second.engine.dispose()
    assert second.notice is not None

    backups = {p.name: p.read_bytes() for p in path.parent.glob("chat.db.corrupt-*")}
    assert b"garbage one" * 100 in backups.values()
    assert b"garbage two" * 100 in backups.values()


async def test_pending_messages_become_interrupted_on_startup(settings: Settings) -> None:
    first = await init_storage(settings)
    chat = await first.repository.create_chat("New chat")
    done = await first.repository.add_message(
        chat.id, role="user", content="laptops", status="completed"
    )
    pending = await first.repository.add_message(
        chat.id, role="assistant", content="", status="pending"
    )
    await first.engine.dispose()  # the server stops mid-reply

    second = await _reopen(settings)
    try:
        by_id = {m.id: m for m in (await second.repository.get_chat(chat.id)).messages}
        assert by_id[done.id].status == "completed"
        assert by_id[pending.id].status == "failed"
        assert by_id[pending.id].error_code == "interrupted"
    finally:
        await second.engine.dispose()


async def test_migrations_run_off_the_event_loop(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Alembic reads its scripts from disk and runs synchronously, so it runs in a thread."""
    threads: list[int] = []
    upgrade = storage_module._upgrade_to_head

    def recording_upgrade(connection: Any) -> None:
        threads.append(threading.get_ident())
        upgrade(connection)

    monkeypatch.setattr(storage_module, "_upgrade_to_head", recording_upgrade)
    result = await init_storage(settings)
    await result.engine.dispose()
    assert len(threads) == 1
    assert threads[0] != threading.get_ident()  # not the event loop's thread


async def test_unusable_folder_raises_storage_unavailable(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("a file where the data folder should be")
    settings = Settings(_env_file=None, database_path=blocker / "chat.db")
    with pytest.raises(StorageUnavailable):
        await init_storage(settings)


# ---------- runtime errors ----------
def _raising(message: str) -> Any:
    """A `Session.flush` replacement that fails like SQLite does when writing."""

    def flush(self: Session, objects: object = None) -> None:
        raise OperationalError("INSERT ...", {}, sqlite3.OperationalError(message))

    return flush


async def test_disk_full_becomes_storage_full(
    storage: StorageInitResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await storage.repository.create_chat("New chat")
    monkeypatch.setattr(Session, "flush", _raising("database or disk is full"))
    with pytest.raises(StorageFull):
        await storage.repository.add_message(chat.id, role="user", content="hi", status="completed")
    with pytest.raises(StorageFull):
        await storage.repository.create_chat("another")


async def test_other_database_errors_become_storage_unavailable(
    storage: StorageInitResult, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await storage.repository.create_chat("New chat")
    monkeypatch.setattr(Session, "flush", _raising("database is locked"))
    with pytest.raises(StorageUnavailable):
        await storage.repository.rename_chat(chat.id, "x")


# ---------- all-or-nothing writes ----------
@dataclass
class _SqlLog:
    statements: list[str] = field(default_factory=list)  # first words of each statement
    commits: int = 0

    def sent_in_failed_transaction(self) -> list[str]:
        """The statements sent between the previous commit and the one that failed."""
        end = self.statements.index("COMMIT FAILED")
        start = max((i for i, s in enumerate(self.statements[:end]) if s == "COMMIT"), default=-1)
        return self.statements[start + 1 : end]


@contextmanager
def _sql_log(
    storage: StorageInitResult, monkeypatch: pytest.MonkeyPatch, *, fail_commit: int | None = None
) -> Iterator[_SqlLog]:
    """Records the SQL sent to SQLite. With `fail_commit=n`, the n-th DBAPI commit fails like
    a full disk: AFTER its transaction's statements were sent, before they are committed."""
    sync_engine = storage.engine.sync_engine
    dialect = sync_engine.dialect
    commit = dialect.do_commit
    log = _SqlLog()

    def do_commit(dbapi_connection: Any) -> None:
        log.commits += 1
        if log.commits == fail_commit:
            log.statements.append("COMMIT FAILED")
            raise sqlite3.OperationalError("database or disk is full")
        log.statements.append("COMMIT")
        commit(dbapi_connection)

    def record(*args: Any) -> None:
        statement: str = args[2]  # (conn, cursor, statement, parameters, context, many)
        log.statements.append(" ".join(statement.split()[:3]))

    with monkeypatch.context() as patch:
        patch.setattr(dialect, "do_commit", do_commit)
        event.listen(sync_engine, "before_cursor_execute", record)
        try:
            yield log
        finally:
            event.remove(sync_engine, "before_cursor_execute", record)


async def _committed_state(path: Path, chat_id: str) -> tuple[Any, ...]:
    """The chat's `updated_at` and messages as committed, read on a separate connection."""
    async with aiosqlite.connect(path) as db:
        chat = await (
            await db.execute("SELECT updated_at FROM chats WHERE id = ?", (chat_id,))
        ).fetchall()
        messages = await (
            await db.execute(
                "SELECT id, role, status, content, error_code FROM messages"
                " WHERE chat_id = ? ORDER BY created_at",
                (chat_id,),
            )
        ).fetchall()
    return tuple(chat), tuple(messages)


Write = Callable[[], Awaitable[object]]


async def _assert_all_or_nothing(
    storage: StorageInitResult,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    prepare: Callable[[], Awaitable[tuple[str, Write]]],
) -> None:
    """`prepare()` makes a fresh chat and returns (chat id, the write to test). The write is
    run once to count its commits, then once per commit with that commit failing. Whichever
    commit fails, the chat must be exactly as before: no message written, none changed, and
    no `updated_at` bump. A write split into two transactions would keep the first one's rows
    and fail here."""
    _, write = await prepare()
    with _sql_log(storage, monkeypatch) as probe:
        await write()
    assert probe.commits >= 1

    for failing in range(1, probe.commits + 1):
        chat_id, write = await prepare()
        before = await _committed_state(settings.database_path, chat_id)
        detail_before = await storage.repository.get_chat(chat_id)

        with (
            _sql_log(storage, monkeypatch, fail_commit=failing) as log,
            pytest.raises(StorageFull),
        ):
            await write()

        sent = log.sent_in_failed_transaction()
        assert any(s.startswith(("INSERT INTO messages", "UPDATE messages")) for s in sent), sent
        assert any(s.startswith("UPDATE chats") for s in sent), sent
        assert await _committed_state(settings.database_path, chat_id) == before
        assert await storage.repository.get_chat(chat_id) == detail_before


async def test_add_exchange_is_all_or_nothing_when_the_commit_fails(
    storage: StorageInitResult, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = storage.repository

    async def prepare() -> tuple[str, Write]:
        chat = await repo.create_chat("New chat")
        await repo.add_message(chat.id, role="user", content="earlier", status="completed")
        return chat.id, lambda: repo.add_exchange(chat.id, "headphones")

    await _assert_all_or_nothing(storage, settings, monkeypatch, prepare)


@pytest.mark.parametrize("operation", ["add_message", "update_message"])
async def test_failed_commit_saves_nothing(
    storage: StorageInitResult,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    repo = storage.repository

    async def prepare() -> tuple[str, Write]:
        chat = await repo.create_chat("New chat")
        _, reply = await repo.add_exchange(chat.id, "headphones")
        if operation == "add_message":
            return chat.id, lambda: repo.add_message(
                chat.id, role="user", content="more", status="completed"
            )
        return chat.id, lambda: repo.update_message(
            reply.id, status="completed", content="done", groups=[GROUP]
        )

    await _assert_all_or_nothing(storage, settings, monkeypatch, prepare)


# ---------- storage cleared ----------
async def test_tables_missing_at_runtime_are_storage_unavailable_not_a_crash(
    storage: StorageInitResult,
) -> None:
    """Something else empties the database while the server runs: the tables are gone."""
    chat = await storage.repository.create_chat("New chat")
    async with storage.engine.begin() as conn:
        await conn.exec_driver_sql("DROP TABLE messages")
    with pytest.raises(StorageUnavailable):
        await storage.repository.get_chat(chat.id)


async def test_database_file_deleted_between_two_starts_gives_an_empty_history(
    settings: Settings,
) -> None:
    """The file is deleted while the server is stopped (Windows can't delete an open file).
    The next start creates a fresh database without a notice: nothing was damaged, so there
    is nothing to back up. Old chats are gone, so their URLs get `chat_not_found`."""
    first = await init_storage(settings)
    old = await first.repository.create_chat("Old chat")
    await first.repository.add_exchange(old.id, "headphones")
    await first.engine.dispose()  # the server stops

    path = settings.database_path
    for file in (path, *(path.with_name(path.name + s) for s in ("-wal", "-shm"))):
        file.unlink(missing_ok=True)
    assert not path.exists()

    second = await init_storage(settings)
    try:
        assert second.notice is None
        assert path.is_file()
        assert await second.repository.list_chats() == []
        with pytest.raises(ChatNotFound):
            await second.repository.get_chat(old.id)
        new = await second.repository.create_chat("New chat")
        assert [c.id for c in await second.repository.list_chats()] == [new.id]
        assert not list(path.parent.glob("*.corrupt-*"))
    finally:
        await second.engine.dispose()


# ---------- unreadable rows ----------
async def _insert_raw_message(
    storage: StorageInitResult, chat_id: str, message_id: str, **values: str | None
) -> None:
    row: dict[str, str | None] = {
        "id": message_id,
        "chat_id": chat_id,
        "role": "assistant",
        "content": "raw",
        "status": "completed",
        "groups": "[]",
        "error_code": None,
        "created_at": "2099-01-01T00:00:00.000000+00:00",
        **values,
    }
    async with storage.engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO messages (id, chat_id, role, content, status, groups, error_code,"
                " created_at) VALUES (:id, :chat_id, :role, :content, :status, :groups,"
                " :error_code, :created_at)"
            ),
            row,
        )


@pytest.mark.parametrize(
    "bad",
    [
        {"groups": "{not json"},
        {"groups": '[{"label": "x", "products": [{"id": "nope"}]}]'},
        {"role": "system"},
        {"status": "weird"},
        {"error_code": "not_a_code"},
        {"created_at": "yesterday"},
    ],
    ids=["bad-json", "bad-product", "bad-role", "bad-status", "bad-error-code", "bad-date"],
)
async def test_broken_message_row_is_skipped_and_chat_still_loads(
    storage: StorageInitResult, bad: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    repo = storage.repository
    chat = await repo.create_chat("New chat")
    before = await repo.add_message(chat.id, role="user", content="hi", status="completed")
    await _insert_raw_message(storage, chat.id, "broken-row", **bad)
    after = await repo.add_message(
        chat.id, role="assistant", content="ok", status="completed", groups=[GROUP]
    )

    with caplog.at_level(logging.WARNING, logger="app.persistence.repository"):
        detail = await repo.get_chat(chat.id)

    assert [m.id for m in detail.messages] == [before.id, after.id]
    assert detail.messages[1].groups == [GROUP]
    assert any("broken-row" in r.getMessage() for r in caplog.records)


async def test_old_snapshot_without_filters_and_tags_still_loads(
    storage: StorageInitResult,
) -> None:
    """A reply saved by an older schema: its group has no `filters` and its card no `tags`."""
    card = GROUP.products[0].model_dump(exclude={"tags"})
    old_groups = json.dumps(
        [{"label": "Headphones", "products": [card]}, {"label": "Empty", "products": []}]
    )
    chat = await storage.repository.create_chat("Old chat")
    await _insert_raw_message(storage, chat.id, "old-row", groups=old_groups)

    groups = (await storage.repository.get_chat(chat.id)).messages[0].groups

    assert [g.label for g in groups] == ["Headphones", "Empty"]
    assert groups[0].filters == SearchFilters()
    assert groups[0].products[0].tags == []
    assert groups[0].products[0].model_dump(exclude={"tags"}) == card
    assert groups[1].products == []


async def test_deleting_a_chat_cascades_to_its_messages(storage: StorageInitResult) -> None:
    chat = await storage.repository.create_chat("New chat")
    await storage.repository.add_message(chat.id, role="user", content="hi", status="completed")
    async with storage.engine.begin() as conn:
        await conn.exec_driver_sql("DELETE FROM chats")
        left = (await conn.exec_driver_sql("SELECT COUNT(*) FROM messages")).scalar_one()
    assert left == 0
