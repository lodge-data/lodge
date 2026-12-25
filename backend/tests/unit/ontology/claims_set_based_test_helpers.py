from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.claims import claims as claim_service


def bump_claim_coverage_generation(session: Session, *, project_id: uuid.UUID) -> None:
    """Emulate migration triggers only for unit databases created from ORM metadata."""

    has_trigger = session.exec(
        text(
            "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE "
            "tgrelid = 'entity_identifier_claims'::regclass AND "
            "tgname = 'trg_entity_identifier_claims_claim_coverage_update')"
        )
    ).one()[0]
    if has_trigger:
        return

    session.exec(
        text(
            """
            INSERT INTO entity_resolution_claim_coverage_generations (
              project_id, generation, updated_at
            )
            SELECT :project_id, COALESCE(MAX(generation), 0) + 1, now()
            FROM entity_resolution_claim_coverage_generations
            WHERE project_id = :project_id
            """
        ).bindparams(project_id=project_id)
    )
    session.commit()


def seed_stale_projection_with_legacy_claim(
    session: Session,
    *,
    project: Project,
) -> tuple[Entity, EntityIdentifierClaim]:
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Warm game source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "gameid", "type": "TEXT"}],
        storage_format="postgres",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name="Warm game mapping",
        schema_fingerprint=uuid.uuid4().hex,
        mapping_config={
            "entity_type": "warm_game",
            "identity_columns": ["gameid"],
            "property_mappings": [{"property": "gameid", "column": "gameid", "type": "string"}],
        },
    )
    projection = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=datatable.id,
        projector_id=f"test-{mapping.id}",
        write_scope=f"test-{mapping.id}",
        status="failed",
        completed_at=utcnow() - timedelta(hours=2),
        metadata_json={
            "mapping_id": str(mapping.id),
            "schema_fingerprint": mapping.schema_fingerprint,
        },
    )
    materialized_at = utcnow() - timedelta(hours=1)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="warm_game",
        canonical_name="Warm game",
        properties={
            "gameid": "WARM-42",
            "_tabular": {
                "identity": {"gameid": "WARM-42"},
                "mapping_id": str(mapping.id),
            },
        },
        source_mapping_id=mapping.id,
        source_identity_key="warm-42",
        projection_run_id=projection.id,
        created_at=materialized_at - timedelta(days=1),
        updated_at=materialized_at,
    )
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="gameid",
        display_name="Game ID",
    )
    session.add_all([datatable, mapping, projection, namespace])
    session.flush()
    session.add(entity)
    session.commit()
    assert (
        claim_service.backfill_identifier_claims_for_project(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="warm_game",
            configured_namespaces=("gameid",),
        )
        == 1
    )
    session.commit()
    claim = session.exec(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.entity_id) == entity.id)
    ).one()
    return entity, claim


__all__ = ["bump_claim_coverage_generation", "seed_stale_projection_with_legacy_claim"]
