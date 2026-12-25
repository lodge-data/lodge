"""``session.get`` for a row a request reads again and again: keep it loaded.

SQLAlchemy's identity map holds instances weakly. A row loaded inside a helper
and dropped when the helper returns is gone by the next ``session.get``, which
queries again. One entity read used to load its project five times this way: the
authorization resolver, the export-control and IRB gates, the FERPA check and the
tenant lookup, each a round trip.

``get_pinned`` keeps the instance referenced from ``session.info`` so later
``session.get`` calls for the same row, from any module, are answered by the
identity map. Freshness is the identity map's, unchanged: the session sees its
own ORM changes to the instance, a commit or rollback expires it (the next
attribute access reloads it), and closing the session discards it.
"""

from __future__ import annotations

from typing import Any, TypeVar

from sqlalchemy.orm import Session

_PINS = "lodge_pinned_rows"
_Row = TypeVar("_Row")


def get_pinned(session: Session, model: type[_Row], ident: Any) -> _Row | None:
    """``session.get(model, ident)``, keeping the instance loaded for the session."""

    row = session.get(model, ident)
    if row is not None:
        session.info.setdefault(_PINS, {})[(model, ident)] = row
    return row


__all__ = ["get_pinned"]
