"""The records linked to the principal a transaction is stamped as.

These are the caller's own rows of ``access_principal_links`` (the links
linked-record grant rules read), read through ``lodge_viewer_linked_records``,
which answers only for the stamped user or guest, so nobody else's links can
be read here. The ids are candidates: callers keep the ones the caller may read.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session


def stamped_linked_entity_ids(session: Session, project_id: uuid.UUID) -> list[uuid.UUID]:
    """The stamped principal's linked entity ids, in id order (user or guest only)."""
    return list(
        session.execute(
            text("SELECT entity_id FROM lodge_viewer_linked_records(:project)"),
            {"project": project_id},
        ).scalars()
    )


__all__ = ["stamped_linked_entity_ids"]
