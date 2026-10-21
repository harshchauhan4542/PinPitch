"""Alembic environment: uses the app's models and DATABASE_URL."""
import sys
from pathlib import Path

from alembic import context

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from web import models  # noqa: E402,F401  (registers tables)
from web.database import Base, engine  # noqa: E402

target_metadata = Base.metadata


def run_migrations_offline():
    context.configure(url=str(engine.url), target_metadata=target_metadata, literal_binds=True,
                      render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    with engine.connect() as connection:
        if connection.dialect.name == "sqlite":
            # SQLite changes columns by copying the table and dropping the old one. With foreign keys on,
            # that drop would cascade-delete every row pointing at the table (memberships, leads...).
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
        if connection.dialect.name == "postgresql":
            # Several containers may start at once: only one migrates, the others wait for it.
            from sqlalchemy import text
            connection.execute(text("SELECT pg_advisory_lock(7272026)"))
            connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True,
                          compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
