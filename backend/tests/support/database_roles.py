"""Explicit owner operations inside a runtime-role test transaction."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.tests.support.test_database import RUNTIME_ROLE


@contextmanager
def owner_role(session: Session) -> Iterator[None]:
    session.execute(text("SET ROLE NONE"))
    try:
        yield
    finally:
        session.execute(text(f'SET ROLE "{RUNTIME_ROLE}"'))


@contextmanager
def system_scope(session: Session) -> Iterator[None]:
    """Act as a system worker: no principal, owner role.

    The resolution worker applies merges this way. The fixture's guest
    principal is refused by every admitted write, a merge's profile fold
    among them.
    """
    with principal_scope(None), owner_role(session):
        yield
