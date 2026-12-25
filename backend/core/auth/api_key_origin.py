"""Which API keys the current work traces back to.

A key can start agent work that outlives its request: a chat whose goal keeps
continuing, an agent task, a pipeline run, an operation that invokes an agent.
That work runs as the key's owner, so without a record of the key it would
carry none of the key's limits. The key ids travel two ways:

* ambient, in this context variable, for the request or agent run in progress
  (set by API-key authentication and by the runners of key-originated agent
  work, see :func:`api_key_origin_scope`);
* persisted, in ``origin_api_key_ids`` on the rows that author or start later
  work (conversations, agent tasks, automations with their versions, steps and
  triggers, operation types, operational rules, pipeline runs, operation
  runs). :func:`register_api_key_origin` stamps a row from the ambient value
  when it is inserted and when one of its content columns changes, never on
  bookkeeping writes, so a key that merely starts or reads someone else's work
  does not become that work's author.

The list only grows: a row an API key created or edited stays attributed to
that key. Runs fold in the origin of what they execute when they are created.
Today the record is read by the branch merge check (``merge:branches``). Rows
written before the column existed read as ``[]``, the same as work started by
a signed-in person.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from sqlalchemy import event, inspect

_ORIGIN: ContextVar[tuple[str, ...]] = ContextVar("lodge_api_key_origin", default=())


def current_api_key_origin() -> tuple[str, ...]:
    """The API key ids behind the work in progress, as sorted strings."""

    return _ORIGIN.get()


def _merged(*groups: Iterable[Any]) -> tuple[str, ...]:
    return tuple(sorted({str(uuid.UUID(str(key))) for group in groups for key in group}))


def add_api_key_origin(key_ids: Iterable[Any]) -> None:
    """Add key ids to the ambient origin for the rest of this task.

    For request handlers and coroutines whose context is discarded when they
    finish (an asyncio task runs in a copy). Code on a long-lived thread must
    use :func:`api_key_origin_scope` so the value cannot outlive its work.
    """

    _ORIGIN.set(_merged(_ORIGIN.get(), key_ids))


@contextmanager
def api_key_origin_scope(key_ids: Iterable[Any]) -> Iterator[tuple[str, ...]]:
    """Run a block with ``key_ids`` added to the ambient origin, then restore it."""

    token = _ORIGIN.set(_merged(_ORIGIN.get(), key_ids))
    try:
        yield _ORIGIN.get()
    finally:
        _ORIGIN.reset(token)


def _stamp(target: Any) -> None:
    """Fold the ambient origin into ``target``; nothing without one.

    So work started by a signed-in person, a schedule or a worker writes exactly
    what it wrote before.
    """

    ambient = _ORIGIN.get()
    if not ambient:
        return
    merged = list(_merged(target.origin_api_key_ids or [], ambient))
    if merged != list(target.origin_api_key_ids or []):
        target.origin_api_key_ids = merged


def register_api_key_origin(model: type, *, content_columns: Iterable[str] = ()) -> None:
    """Stamp ``model`` rows on insert, and on updates that change ``content_columns``."""

    columns = tuple(content_columns)

    def on_insert(_mapper: Any, _connection: Any, target: Any) -> None:
        _stamp(target)

    def on_update(_mapper: Any, _connection: Any, target: Any) -> None:
        state = inspect(target)
        if any(state.attrs[name].history.has_changes() for name in columns):
            _stamp(target)

    event.listen(model, "before_insert", on_insert)
    if columns:
        event.listen(model, "before_update", on_update)


def origin_of(*rows: Any) -> list[str]:
    """The union of ``origin_api_key_ids`` over ``rows`` (``None`` rows skipped)."""

    return list(_merged(*((row.origin_api_key_ids or []) for row in rows if row is not None)))


__all__ = [
    "add_api_key_origin",
    "api_key_origin_scope",
    "current_api_key_origin",
    "origin_of",
    "register_api_key_origin",
]
