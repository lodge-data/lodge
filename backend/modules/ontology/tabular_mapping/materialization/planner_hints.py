"""Transaction-scoped PostgreSQL planner hints for cold-page bulk statements."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session


@contextmanager
def bitmap_heap_reads(session: Session) -> Iterator[None]:
    """Prefer a bitmap heap scan for the statements inside.

    For a few thousand ids on cold pages the planner picks an index scan, which
    reads one heap page at a time; a bitmap heap scan reads them in physical
    order and prefetches up to the server's ``effective_io_concurrency``. The
    ``SET LOCAL`` is restored after the block; if a statement fails, the
    aborted transaction's rollback discards it instead (a restore there would
    only raise ``InFailedSqlTransaction`` over the real error).
    """

    if session.get_bind().dialect.name != "postgresql":
        yield
        return
    session.execute(text("SET LOCAL enable_indexscan = off"))
    yield
    session.execute(text("SET LOCAL enable_indexscan = on"))


__all__ = ["bitmap_heap_reads"]
