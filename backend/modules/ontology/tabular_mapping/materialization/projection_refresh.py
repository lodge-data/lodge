"""Post-write projection refreshes for legacy tabular entity rows."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlmodel import Session

from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.materialization.entities import (
    bulk_update_tabular_entity_projection_columns,
)

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def refresh_changed_entity_projection_columns(
    session: Session,
    *,
    row_result: MaterializedRows,
    projection_envelope: ProjectionEnvelope,
) -> None:
    """Refresh only legacy changed rows not stamped by the compiled writer.

    New rows already carry the current envelope, and compiled existing rows
    are stamped by their set-based writer.  Only the legacy ORM path needs
    this bounded refresh; keeping the distinction here prevents a forced
    rerun from physically rewriting every observed entity.
    """

    for entity_id_window in row_result.entity_id_windows(
        5_000,
        "projection_refresh",
        distinct=True,
        include_compiled_existing=False,
    ):
        bulk_update_tabular_entity_projection_columns(
            session,
            entity_ids=set(entity_id_window),
            projection_envelope=projection_envelope,
        )


__all__ = ["refresh_changed_entity_projection_columns"]
