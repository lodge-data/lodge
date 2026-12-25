"""Validation for destructive mapping purges bound to reviewed previews."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.utils.datetime import to_aware_utc
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
)


def assert_reviewed_mapping_purge_preview_current(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    preview_run_id: uuid.UUID,
    scope: str = "all",
) -> TabularOntologyMappingPurgeRun:
    """Return the exact reviewed preview, or reject stale destructive counts.

    The preview must be of the same scope as the purge it authorizes: a
    links-only preview never shows the entity counts a full purge removes.
    """

    preview = session.exec(
        select(TabularOntologyMappingPurgeRun)
        .where(
            col(TabularOntologyMappingPurgeRun.id) == preview_run_id,
            col(TabularOntologyMappingPurgeRun.tenant_id) == mapping.tenant_id,
            col(TabularOntologyMappingPurgeRun.project_id) == mapping.project_id,
            col(TabularOntologyMappingPurgeRun.project_branch_id) == mapping.project_branch_id,
            col(TabularOntologyMappingPurgeRun.mapping_id) == mapping.id,
            col(TabularOntologyMappingPurgeRun.dry_run).is_(True),
            col(TabularOntologyMappingPurgeRun.status) == "completed",
        )
        .limit(1)
    ).first()
    if preview is None or preview.completed_at is None:
        raise ValueError("Choose a completed purge preview for this mapping")
    if preview.scope != scope:
        raise ValueError(
            "This preview covers a different purge scope; run and review a preview of this scope"
        )
    # A purge of either scope that finished after the preview changed what the
    # preview counted, without touching the mapping row or its materializations.
    purged_since = session.exec(
        select(TabularOntologyMappingPurgeRun.id)
        .where(
            col(TabularOntologyMappingPurgeRun.mapping_id) == mapping.id,
            col(TabularOntologyMappingPurgeRun.project_branch_id) == mapping.project_branch_id,
            col(TabularOntologyMappingPurgeRun.dry_run).is_(False),
            col(TabularOntologyMappingPurgeRun.status) == "completed",
            col(TabularOntologyMappingPurgeRun.completed_at) > preview.completed_at,
        )
        .limit(1)
    ).first()
    output_changed = session.exec(
        select(TabularOntologyMaterializationRun.id)
        .where(
            col(TabularOntologyMaterializationRun.tenant_id) == mapping.tenant_id,
            col(TabularOntologyMaterializationRun.project_id) == mapping.project_id,
            col(TabularOntologyMaterializationRun.project_branch_id) == mapping.project_branch_id,
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id,
            col(TabularOntologyMaterializationRun.updated_at) > preview.completed_at,
        )
        .limit(1)
    ).first()
    # The mapping row's timestamp comes back naive from the ORM while the
    # purge run's completed_at is timezone-aware; compare on one clock. The
    # naive value is UTC because every write goes through TimestampMixin's
    # utcnow() default; a raw SQL NOW() write here would break that.
    if (
        to_aware_utc(mapping.updated_at) > to_aware_utc(preview.completed_at)
        or output_changed is not None
        or purged_since is not None
    ):
        raise ValueError("Mapping outputs changed after this preview; run and review a new preview")
    if mapping.status == "purged" and not any(preview.counts.values()):
        raise ValueError("This mapping's outputs have already been purged")
    return preview


__all__ = ["assert_reviewed_mapping_purge_preview_current"]
