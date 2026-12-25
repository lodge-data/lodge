"""Execute branch-worker fixtures with the production worker scope and database role."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.io.postgres_staging import _state_key
from backend.core.middleware.principal_context import principal_scope
from backend.workers import access_context


@contextmanager
def operator_role(session: Session) -> Iterator[None]:
    previous = session.scalar(text("SELECT current_setting('role')"))
    temporary = text(
        "SELECT relname FROM pg_class WHERE relnamespace=pg_my_temp_schema() AND relkind='r'"
    )
    before = set(session.scalars(temporary))
    session.execute(text("SET ROLE NONE"))

    def bind_operator(_session, _transaction, connection):
        connection.execute(text("SET ROLE NONE"))

    event.listen(session, "after_begin", bind_operator)
    try:
        yield
    except BaseException:
        session.rollback()
        raise
    finally:
        # Real worker commits drop these tables. A savepoint fixture only
        # releases savepoints, so remove the worker's newly created temporaries
        # while their owner role is still active, preserving pre-existing ones.
        quote = session.get_bind().dialect.identifier_preparer.quote
        for name in set(session.scalars(temporary)) - before:
            session.execute(text(f"DROP TABLE IF EXISTS pg_temp.{quote(name)} CASCADE"))
            # The connection outlives this scope, so forget its reusable COPY stages too.
            session.connection().info.pop(_state_key(name), None)
        event.remove(session, "after_begin", bind_operator)
        restore = "NONE" if previous == "none" else quote(previous)
        session.execute(text(f"SET ROLE {restore}"))


@contextmanager
def branch_worker_scope(session: Session) -> Iterator[None]:
    # The shared savepoint cannot be replaced with the worker's independent
    # owner connection. Bind its real role explicitly for this worker delivery.
    with (
        principal_scope(None),
        patch.object(access_context, "_worker_pid", os.getpid()),
        access_context.scheduler_access_scope(),
        operator_role(session),
    ):
        try:
            yield
        except BaseException:
            session.rollback()
            raise
