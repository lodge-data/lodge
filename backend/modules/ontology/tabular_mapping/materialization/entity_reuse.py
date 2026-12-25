"""Reuse intact entity evidence while rebuilding relationships for the same source."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_baseline import (
    has_intervening_materialization_attempt,
    mapping_unchanged_since,
    output_semantics,
)
from backend.modules.ontology.projection.materialization_semantics import (
    RELATIONSHIP_IDENTITY_OPTION,
)
from backend.modules.ontology.tabular_mapping.common import _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    add_source_defined_identifier_claims_for_row,
)


def certified_entity_baseline(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
) -> TabularOntologyMaterializationRun | None:
    """Certify identical entity inputs, without certifying any relationship output.

    This has the same intact-baseline contract as source-delta reuse. Explicit
    force rebuild repairs independently removed evidence instead of reusing it.
    """
    if (
        (run.execution_options or {}).get("force_rebuild")
        or run.mapping_id != mapping.id
        or mapping.datatable_id != datatable.id
        or run.datatable_id != datatable.id
        or run.project_id != mapping.project_id
        or datatable.project_id != mapping.project_id
        or run.tenant_id != mapping.tenant_id
        or datatable.tenant_id != mapping.tenant_id
        or run.project_branch_id != mapping.project_branch_id
        or run.schema_fingerprint != mapping.schema_fingerprint
        or run.source_transaction_id is None
        or run.source_transaction_id != datatable.live_transaction_id
    ):
        return None
    prior = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
            TabularOntologyMaterializationRun.datatable_id == datatable.id,
            TabularOntologyMaterializationRun.project_id == mapping.project_id,
            TabularOntologyMaterializationRun.tenant_id == mapping.tenant_id,
            TabularOntologyMaterializationRun.project_branch_id == run.project_branch_id,
            TabularOntologyMaterializationRun.status == "completed",
            TabularOntologyMaterializationRun.id != run.id,
            col(TabularOntologyMaterializationRun.started_at) <= run.started_at,
        )
        .order_by(
            col(TabularOntologyMaterializationRun.started_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
        .limit(1)
    ).first()
    if (
        prior is None
        or prior.failed_row_count
        or prior.failures
        or prior.completed_at is None
        or prior.source_transaction_id != run.source_transaction_id
        or prior.schema_fingerprint != mapping.schema_fingerprint
        or not mapping_unchanged_since(prior, mapping)
        or _utc(prior.completed_at) > _utc(run.started_at)
    ):
        return None
    expected = output_semantics(run.execution_options)
    observed = output_semantics(prior.execution_options)
    expected.pop(RELATIONSHIP_IDENTITY_OPTION, None)
    observed.pop(RELATIONSHIP_IDENTITY_OPTION, None)
    expected.pop("relationship_dependency_fingerprint", None)
    observed.pop("relationship_dependency_fingerprint", None)
    if expected != observed or has_intervening_materialization_attempt(
        session, baseline=prior, run=run
    ):
        return None
    return prior


def _utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def reusable_contribution_ids(
    session: Session,
    *,
    existing: dict[str, Any],
    row_keys: Iterable[str],
    mapping: TabularOntologyMapping,
    entity_type: str,
    before: datetime | None,
) -> set[uuid.UUID]:
    """Validate one bounded window of active, unmodified, exactly scoped outputs."""
    if before is None:
        return set()
    candidates = list(
        {
            prior.id
            for key in row_keys
            if (prior := existing.get(key)) is not None and prior.id is not None
        }
    )
    reusable: set[uuid.UUID] = set()
    contribution = EntityTabularContribution
    for start in range(0, len(candidates), 10_000):
        reusable.update(
            session.exec(
                select(col(contribution.id))
                .join(
                    Entity,
                    col(Entity.id) == col(contribution.entity_id),
                )
                .where(
                    col(contribution.id).in_(candidates[start : start + 10_000]),
                    contribution.mapping_id == mapping.id,
                    contribution.datatable_id == mapping.datatable_id,
                    contribution.project_id == mapping.project_id,
                    contribution.tenant_id == mapping.tenant_id,
                    owned_by_clause(contribution, mapping.project_branch_id),
                    col(contribution.relationship_id).is_(None),
                    col(contribution.updated_at) <= before,
                    Entity.project_id == mapping.project_id,
                    Entity.tenant_id == mapping.tenant_id,
                    owned_by_clause(Entity, mapping.project_branch_id),
                    Entity.entity_type == entity_type,
                    col(Entity.archived_at).is_(None),
                    col(Entity.updated_at) <= before,
                )
            ).all()
        )
    return reusable


def record_reused_entity(
    *,
    session: Session,
    row: dict[str, Any],
    row_key: str,
    identities: dict[str, Any],
    prior: Any,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: Any,
    projection_envelope: Any,
    result: Any,
    identifier_claim_specs: Any,
    identifier_namespaces: Any,
) -> _EntityEndpointRef:
    """Record current observation while retaining the last-changing physical evidence."""
    entity = _EntityEndpointRef(
        id=prior.entity_id,
        project_id=mapping.project_id,
        tenant_id=mapping.tenant_id,
        entity_type=validation.entity_type,
    )
    result.entity_count += 1
    result.record_materialized_entity(
        row_key=row_key,
        entity=entity,
        identities=identities,
        identity_filter={**identities, **validation.row_filter},
        contribution_id=prior.id,
        is_new=False,
        compiled_existing=True,
    )
    if identifier_claim_specs:
        # Resolve existing claim IDs without refreshing unchanged evidence;
        # any missing claim is restored through the ordinary claim writer.
        result.identifier_claim_count += add_source_defined_identifier_claims_for_row(
            session,
            specs=identifier_claim_specs,
            namespaces=identifier_namespaces,
            row=row,
            entity=entity,
            contribution={
                "id": prior.id,
                "mapping_id": mapping.id,
                "row_key": row_key,
                "identity_values": identities,
                "source_transaction_id": datatable.live_transaction_id,
            },
            projection_envelope=projection_envelope,
            pending_values=result.pending_reused_identifier_claim_values,
        )
    return entity
