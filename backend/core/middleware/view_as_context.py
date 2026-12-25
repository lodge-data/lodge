"""The view-as session a request runs in, if any.

While an administrator views a project as someone else, the request runs as
that person and must change nothing. The database half of that guarantee lives
in :mod:`backend.core.db.access_settings`, which makes every transaction of a
view-as request read only. The request half (refusing writes and exports
before they start) reads :func:`active_view_as`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class ViewAs:
    session_id: uuid.UUID
    project_id: uuid.UUID
    admin_user_id: uuid.UUID
    label: str


_current: ContextVar[ViewAs | None] = ContextVar("lodge_view_as", default=None)


def active_view_as() -> ViewAs | None:
    return _current.get()


def enter_view_as(view: ViewAs) -> None:
    """Mark the rest of this request as viewing as someone. Requests reset it."""
    _current.set(view)


@contextmanager
def view_as_scope(view: ViewAs | None) -> Iterator[None]:
    token = _current.set(view)
    try:
        yield
    finally:
        _current.reset(token)


def read_only_detail(view: ViewAs, what: str = "change anything") -> dict[str, str]:
    """The body of every refusal made because the request views as someone."""
    return {
        "code": "view_as_read_only",
        "message": f"You are viewing as {view.label}, so you cannot {what}.",
    }


__all__ = ["ViewAs", "active_view_as", "enter_view_as", "read_only_detail", "view_as_scope"]
