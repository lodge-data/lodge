"""Projection-run setup for tabular ontology materialization."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import text as sa_text
from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    envelope_from_run,
    start_projection_run,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    tabular_relationship_projector_id,
    tabular_relationship_write_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.source_snapshot import (
    pinned_source_materialization,
)
from backend.modules.ontology.tabular_mapping.projectors.entity import (
    TABULAR_ENTITY_PROJECTOR_KEY,
    tabular_entity_projector_id,
    tabular_entity_write_scope,
)


def start_tabular_materialization_projection(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation_entity_type: str,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    context: dict[str, Any],
    projection_policy_id: str | None,
    projection_trigger_kind: str | None,
    projection_stage_statuses: Mapping[str, Any] | None,
    projection_metadata: Mapping[str, Any] | None,
) -> tuple[Any, ProjectionEnvelope, ProjectionEnvelope]:
    source_materialization = pinned_source_materialization(session, datatable=datatable, run=run)
    # A materialization run retains one projection identity across lease
    # attempts. Its committed prefix already points at this row; creating a
    # fresh projection for every retry forced resume to rewrite millions of
    # contribution, provenance, entity, and index entries before doing useful
    # suffix work. Attempt identity belongs to the materialization lease, not
    # to this projection audit record.
    existing_projection = session.exec(
        select(OntologyProjectionRun)
        .where(
            OntologyProjectionRun.metadata_json["tabular_materialization_run_id"].astext
            == str(run.id),
            col(OntologyProjectionRun.status) == "running",
        )
        .order_by(col(OntologyProjectionRun.created_at).desc())
    ).first()
    expected_projector_id = tabular_entity_projector_id(mapping.id)
    expected_write_scope = tabular_entity_write_scope(mapping.id, validation_entity_type)
    if (
        existing_projection is not None
        and existing_projection.project_id == mapping.project_id
        and existing_projection.tenant_id == tenant_id
        and existing_projection.source_asset_id == datatable.id
        and existing_projection.source_materialization_id
        == (source_materialization.id if source_materialization else None)
        and (existing_projection.metadata_json or {}).get("source_transaction_id")
        == (str(run.source_transaction_id) if run.source_transaction_id else None)
        and existing_projection.projector_id == expected_projector_id
        and existing_projection.write_scope == expected_write_scope
    ):
        projection_envelope = envelope_from_run(existing_projection)
        relationship_projection_envelope = ProjectionEnvelope(
            run_id=projection_envelope.run_id,
            project_id=projection_envelope.project_id,
            tenant_id=projection_envelope.tenant_id,
            project_branch_id=projection_envelope.project_branch_id,
            source=projection_envelope.source,
            projector_id=tabular_relationship_projector_id(mapping.id),
            write_scope=tabular_relationship_write_scope(mapping.id),
            actor_id=projection_envelope.actor_id,
            confidence=projection_envelope.confidence,
            review_status=projection_envelope.review_status,
        )
        return existing_projection, projection_envelope, relationship_projection_envelope

    # A running projection with incompatible source/scope cannot own this run.
    # Close it before creating the correct identity so the Runs UI has no
    # orphaned running record.
    session.execute(
        sa_text(
            """
            UPDATE ontology_projection_runs
            SET status = 'failed',
                completed_at = now(),
                failure_summary = 'superseded by a retry attempt of the same materialization run',
                stage_statuses = COALESCE(
                    (
                        SELECT jsonb_object_agg(
                            stage.key,
                            CASE WHEN stage.value->>'status' = 'running'
                                 THEN jsonb_set(stage.value, '{status}', '"failed"')
                                 ELSE stage.value END
                        )
                        FROM jsonb_each(stage_statuses) AS stage(key, value)
                    ),
                    stage_statuses
                )
            WHERE status = 'running'
              AND metadata_json->>'tabular_materialization_run_id' = :run_id
            """
        ),
        {"run_id": str(run.id)},
    )
    projection_run, projection_envelope = start_projection_run(
        session,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=datatable.id,
        source_materialization_id=source_materialization.id if source_materialization else None,
        policy_id=projection_policy_id,
        trigger_kind=projection_trigger_kind
        or str(context.get("producer_kind") or "tabular_ontology"),
        projector_id=expected_projector_id,
        write_scope=expected_write_scope,
        actor_id=actor_id,
        metadata={
            "entity_projector_key": TABULAR_ENTITY_PROJECTOR_KEY,
            "deterministic_relationship_projector_key": TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
            "semantic_fact_lift_projector_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
            "tabular_materialization_run_id": str(run.id),
            "mapping_id": str(mapping.id),
            "mapping_version": mapping.version,
            "schema_fingerprint": run.schema_fingerprint,
            "source_transaction_id": str(datatable.live_transaction_id)
            if datatable.live_transaction_id
            else None,
            **dict(projection_metadata or {}),
        },
        stage_statuses=dict(
            projection_stage_statuses
            or {
                "entity_projection": {"status": "running"},
                "deterministic_relationship_projection": {"status": "pending"},
                "stale_cleanup": {"status": "pending"},
            }
        ),
    )
    relationship_projection_envelope = ProjectionEnvelope(
        run_id=projection_envelope.run_id,
        project_id=projection_envelope.project_id,
        tenant_id=projection_envelope.tenant_id,
        project_branch_id=projection_envelope.project_branch_id,
        source=projection_envelope.source,
        projector_id=tabular_relationship_projector_id(mapping.id),
        write_scope=tabular_relationship_write_scope(mapping.id),
        actor_id=projection_envelope.actor_id,
        confidence=projection_envelope.confidence,
        review_status=projection_envelope.review_status,
    )
    return projection_run, projection_envelope, relationship_projection_envelope
