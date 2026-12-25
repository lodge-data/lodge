"""Retire a tabular ontology mapping without touching its outputs.

Retirement only stops future materialization, including a run already
queued. The entities, relationships, and evidence the mapping already wrote
stay in place until a separate worker-backed purge run removes them, which
``enqueue_mapping_purge_run`` permits only once the mapping is no longer
active.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.projection.materialization_run_cancellation import (
    cancel_queued_runs_of_inactive_mapping,
)
from backend.modules.project_branches.copy_on_write import ensure_working_copy


class MappingRetireConfirmationError(ValueError):
    """The caller did not type the mapping's exact name."""


def retire_tabular_mapping(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    confirm_mapping_name: str | None,
) -> TabularOntologyMapping:
    """Mark ``mapping`` retired and return the row that now carries the status.

    A mapping that is already inactive (retired, superseded, or purged) is
    returned unchanged, so repeating the request is safe and never demotes a
    purged mapping back to retired.

    Inside a project branch a Main-owned mapping is forked first, so the
    retirement is a branch decision that merge promotes while Main keeps
    materializing. The returned row is that working copy.
    """
    if confirm_mapping_name != mapping.name:
        raise MappingRetireConfirmationError(
            f'Type the exact mapping name to retire it: "{mapping.name}"'
        )
    if mapping.status != "active":
        return mapping
    mapping = ensure_working_copy(
        session,
        mapping,
        resource_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
        display_name=mapping.name,
        actor_id=actor_id,
    )
    mapping.status = "retired"
    session.add(mapping)
    cancel_queued_runs_of_inactive_mapping(session, mapping=mapping)
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=tenant_id,
            actor_id=actor_id,
            verb="ontology.tabular.mapping.retired",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=mapping.datatable_id,
            project_id=mapping.project_id,
            payload={
                "mapping_id": str(mapping.id),
                "datatable_id": str(mapping.datatable_id),
                "mapping_name": mapping.name,
            },
        ),
    )
    return mapping
