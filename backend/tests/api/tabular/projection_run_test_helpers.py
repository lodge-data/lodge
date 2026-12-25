"""Shared projection-run API test fixtures."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.models.assets.materializations import AssetMaterialization
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
    OntologyGraphFactProposal,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import REVIEW_STATUS_PROPOSED
from backend.modules.ontology.projection.runner import DEFAULT_PROJECTION_STAGE_ORDER
from backend.modules.ontology.tabular_mapping.projectors.entity import TABULAR_ENTITY_PROJECTOR_KEY


def seed_projection_run(
    session: Session,
    project: Project,
    *,
    status: str = "completed",
    started_at: datetime | None = None,
) -> tuple[DataTable, OntologyProjectionRun]:
    started = started_at or datetime(2026, 5, 19, 10, 0, tzinfo=timezone.utc)
    completed = started + timedelta(seconds=12) if status != "running" else None
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Projection Accounts",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "account_id", "type": "TEXT"}],
        row_count=2,
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Projection Accounts mapping",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "account", "identity_columns": ["account_id"]},
    )
    session.add(mapping)
    session.flush()
    materialization = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="completed_with_errors",
        started_at=started,
        completed_at=completed,
        row_count=2,
        entity_count=2,
        relationship_count=1,
        failed_row_count=1,
        failures=[{"error": "missing relationship target"}],
    )
    session.add(materialization)
    session.flush()
    source_materialization = AssetMaterialization(
        tenant_id=project.tenant_id,
        asset_kind=AssetKind.DATATABLE.value,
        asset_id=table.id,
        emitted_at=started,
        metadata_json={"tabular_materialization_run_id": str(materialization.id)},
    )
    session.add(source_materialization)
    session.flush()
    run = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=table.id,
        source_materialization_id=source_materialization.id,
        policy_id="legacy:manual",
        trigger_kind="manual",
        projector_id=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture-mapping",
        write_scope=f"{TABULAR_ENTITY_PROJECTOR_KEY}:fixture-mapping:entity_type:account",
        status=status,
        stage_statuses={
            "entity_projection": {
                "status": "completed",
                "details": {"entities": 2, "rows": 2, "failures": 1},
            },
            "entity_resolution": {
                "status": "skipped",
                "details": {"reason": "fixture cleanup not required"},
            },
            "profile_consolidation": {
                "status": "completed",
                "details": {"profiles_materialized": 1},
            },
            "deterministic_relationship_projection": {
                "status": "completed",
                "details": {"relationships": 1},
            },
            "inferred_relationship_projection": {
                "status": "completed",
                "details": {"proposals_created": 1, "needs_review": 1},
            },
            "review_decisions": {
                "status": "completed",
                "details": {"needs_review": 1},
            },
            "graph_writes": {
                "status": "completed",
                "details": {"entities": 1, "relationships": 1},
            },
            "stale_cleanup": {
                "status": "skipped",
                "details": {"reason": "fixture cleanup not required"},
            },
        },
        started_at=started,
        completed_at=completed,
        metadata_json={
            "projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER),
            "projection_target_asset_key": "tabular_ontology",
            "tabular_materialization_run_id": str(materialization.id),
        },
    )
    session.add(run)
    session.flush()
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Acme",
        projection_run_id=run.id,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Globex",
    )
    session.add(source)
    session.add(target)
    session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="knows",
        projection_run_id=run.id,
    )
    session.add(relationship)
    session.flush()
    session.add(
        OntologyEntityContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=table.id,
            contribution_key="account:acme",
            extractor_id="fixture",
            entity_type="account",
            entity_name="Acme",
            canonical_entity_id=source.id,
            projection_run_id=run.id,
            projector_id=run.projector_id,
            write_scope=run.write_scope,
        )
    )
    session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=table.id,
            contribution_key="knows:acme:globex",
            relationship_type="knows",
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_id=relationship.id,
            projection_run_id=run.id,
            projector_id="tabular_relationship_join:fixture-mapping",
            write_scope="tabular_relationship_join:fixture-mapping",
        )
    )
    session.add(
        OntologyPropertyProvenance(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=source.id,
            property_name="sector",
            value_fingerprint="abc123",
            value_type="string",
            source_kind=AssetKind.DATATABLE.value,
            source_id=table.id,
            projection_run_id=run.id,
            projector_id=run.projector_id,
            write_scope=run.write_scope,
        )
    )
    session.add(
        EntityProfile(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=source.id,
            display_name="Acme",
            source_fingerprint="abc123",
            projection_run_id=run.id,
        )
    )
    session.add(
        OntologyGraphFactProposal(
            tenant_id=project.tenant_id,
            project_id=project.id,
            proposal_key=f"knows:acme:globex:{run.id}",
            fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
            status=REVIEW_STATUS_PROPOSED,
            title="Acme knows Globex",
            proposed_payload={},
            current_payload={},
            projection_run_id=run.id,
            projector_id="inferred_relationship_proposer",
            write_scope="inferred_relationship_proposer:knows",
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="knows",
        )
    )
    session.commit()
    session.refresh(table)
    session.refresh(run)
    return table, run
