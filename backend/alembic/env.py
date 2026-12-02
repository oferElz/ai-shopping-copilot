"""Alembic environment (async template).

`init_storage` passes an open sync connection in `config.attributes["connection"]` and runs
this from a worker thread, so migrations never block the app's event loop. Without one (the
`alembic` CLI), an async engine is created for `DATABASE_PATH`.
"""

import asyncio
from logging.config import fileConfig

from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import context
from app.config import get_settings
from app.persistence.models import Base

config = context.config
target_metadata = Base.metadata


def _do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,  # SQLite needs batch mode for most ALTER TABLE changes
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations() -> None:
    path = get_settings().database_path
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}")
    async with engine.connect() as connection:
        await connection.run_sync(_do_run_migrations)
        await connection.commit()
    await engine.dispose()


def _run_offline() -> None:
    path = get_settings().database_path
    context.configure(
        url=f"sqlite:///{path.as_posix()}",
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


given: Connection | None = config.attributes.get("connection")
if given is not None:
    _do_run_migrations(given)
elif context.is_offline_mode():
    _run_offline()
else:
    if config.config_file_name is not None:
        fileConfig(config.config_file_name)
    asyncio.run(_run_async_migrations())
