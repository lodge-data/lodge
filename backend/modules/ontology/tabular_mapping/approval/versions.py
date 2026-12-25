"""Mapping versions: the next version number, and retiring the one it replaces.

Superseding takes the predecessor's automatic-refresh pause along: an
operator's pause outlives an edit, so the new version starts paused when any
version it replaces was paused, and only resuming turns automatic refresh back
on.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.materialization_run_cancellation import (
    cancel_queued_runs_of_inactive_mapping,
)
from backend.modules.ontology.tabular_mapping.common import _tenant_filter
from backend.modules.project_branches.copy_on_write import ensure_working_copy


def next_mapping_version(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> int:
    stmt = select(TabularOntologyMapping.version).where(
        col(TabularOntologyMapping.datatable_id) == datatable_id
    )
    stmt = _tenant_filter(stmt, TabularOntologyMapping, tenant_id)
    versions = list(session.scalars(stmt).all())
    return (max(versions) if versions else 0) + 1


def inherited_operator_settings(replaced: list[TabularOntologyMapping]) -> dict[str, Any]:
    """What a new version keeps from the versions it replaces: its pause and write-back."""

    paused = next((m for m in replaced if m.automatic_refresh_paused_at is not None), None)
    configured = next((m for m in replaced if m.source_writeback), None)
    return {
        "automatic_refresh_paused_at": paused.automatic_refresh_paused_at if paused else None,
        "automatic_refresh_paused_by": paused.automatic_refresh_paused_by if paused else None,
        "source_writeback": dict(configured.source_writeback) if configured else {},
    }


def supersede(
    session: Session,
    mapping: TabularOntologyMapping,
    *,
    actor_id: uuid.UUID | None,
) -> None:
    superseded = ensure_working_copy(
        session,
        mapping,
        resource_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
        display_name=mapping.name,
        actor_id=actor_id,
    )
    superseded.status = "superseded"
    session.add(superseded)
    cancel_queued_runs_of_inactive_mapping(session, mapping=superseded)
