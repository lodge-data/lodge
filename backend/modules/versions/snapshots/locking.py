"""Keep automatic snapshot contents and their source labels consistent."""

import uuid
from typing import TypeVar

from sqlalchemy import text
from sqlmodel import Session, SQLModel

from backend.modules.assets import AssetKind

_Source = TypeVar("_Source", bound=SQLModel)


def locked_snapshot_source(
    session: Session, model: type[_Source], asset_id: uuid.UUID, kind: AssetKind
) -> _Source | None:
    """Hold source and history locks through payload collection and insertion.

    The source row is locked for update, as the capture trigger locks it: child
    writers hold their parent through its foreign key, so the snapshot waits for
    them and later writers wait for the snapshot.
    """
    source = session.get(model, asset_id, populate_existing=True, with_for_update=True)
    if source is not None:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"asset_version:{kind.value}:{asset_id}"},
        )
    return source
