from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

import backend.modules.ontology.identity_resolution as ir
from backend.core.db.owner_operations import analyze_table
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.identifiers.superseded_claims import (
    revoke_source_defined_claims_from_superseded_mappings,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)


def test_successful_mapping_version_revokes_predecessor_identifier_claims(
    db_session: Session,
    project: Project,
) -> None:
    table, predecessor = source_mapping(
        db_session,
        project,
        entity_type="food_product",
        identity_columns=["recall_number"],
    )
    predecessor.status = "superseded"
    current = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=2,
        status="active",
        name="food product mapping v2",
        schema_fingerprint="test-schema",
        mapping_config=dict(predecessor.mapping_config),
    )
    namespace = {
        row.name: row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    }["fda_recall_number"]
    entity = source_entity(
        project,
        table_id=table.id,
        name="Recalled product F-0001-2026",
        entity_type="food_product",
        identity={"recall_number": "F-0001-2026"},
    )
    second_entity = source_entity(
        project,
        table_id=table.id,
        name="Recalled product F-0002-2026",
        entity_type="food_product",
        identity={"recall_number": "F-0002-2026"},
    )
    db_session.add_all([predecessor, current, entity, second_entity])
    db_session.flush()
    predecessor_claim = _claim(
        project=project,
        entity_id=entity.id,
        namespace_id=namespace.id,
        table_id=table.id,
        mapping_id=predecessor.id,
    )
    current_claim = _claim(
        project=project,
        entity_id=entity.id,
        namespace_id=namespace.id,
        table_id=table.id,
        mapping_id=current.id,
    )
    second_predecessor_claim = _claim(
        project=project,
        entity_id=second_entity.id,
        namespace_id=namespace.id,
        table_id=table.id,
        mapping_id=predecessor.id,
    )
    db_session.add_all([predecessor_claim, current_claim, second_predecessor_claim])
    db_session.commit()

    db_session.execute(
        text(
            """
            INSERT INTO entity_identifier_claims (
                id, created_at, updated_at, tenant_id, project_id,
                project_branch_id, entity_id, entity_type_name, namespace_id,
                namespace_name, raw_value, normalized_value, source_asset_kind,
                source_asset_id, source_locator, confidence, validation_status,
                metadata_json
            )
            SELECT gen_random_uuid(), now(), now(), source.tenant_id,
                   source.project_id, source.project_branch_id, source.entity_id,
                   source.entity_type_name, source.namespace_id,
                   source.namespace_name, source.raw_value || series::text,
                   source.normalized_value || series::text,
                   source.source_asset_kind, source.source_asset_id,
                   source.source_locator, source.confidence,
                   source.validation_status,
                   source.metadata_json || jsonb_build_object(
                       'mapping_id', gen_random_uuid()::text
                   )
            FROM entity_identifier_claims source
            CROSS JOIN generate_series(1, 20000) series
            WHERE source.id = :source_id
            """
        ),
        {"source_id": predecessor_claim.id},
    )
    analyze_table(db_session, "entity_identifier_claims")

    indexes = set(
        db_session.execute(
            text("SELECT indexname FROM pg_indexes WHERE tablename = 'entity_identifier_claims'")
        ).scalars()
    )
    assert "ix_id_claims_active_tabular_mapping_cleanup" in indexes
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = db_session.execute(
        text(
            """
            EXPLAIN (FORMAT TEXT)
            SELECT claim.id
            FROM entity_identifier_claims claim
            WHERE claim.project_id = :project_id
              AND claim.tenant_id = :tenant_id
              AND claim.project_branch_id IS NULL
              AND claim.entity_type_name = 'food_product'
              AND claim.revoked_at IS NULL
              AND claim.metadata_json->>'source' IN (
                  'tabular_mapping.identity_resolution',
                  'tabular_mapping.identity_resolution.backfill'
              )
              AND claim.metadata_json->>'mapping_id' = :mapping_id
            ORDER BY claim.id
            LIMIT 1
            """
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "mapping_id": str(predecessor.id),
        },
    ).scalars()
    assert "ix_id_claims_active_tabular_mapping_cleanup" in "\n".join(plan)

    with pytest.raises(RuntimeError, match="fenced checkpoint"):
        revoke_source_defined_claims_from_superseded_mappings(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            current_mapping_id=current.id,
            entity_type_name="food_product",
            page_size=1,
        )
    db_session.rollback()

    checkpoints: list[None] = []
    progress: list[int | None] = []
    revoked = revoke_source_defined_claims_from_superseded_mappings(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        current_mapping_id=current.id,
        entity_type_name="food_product",
        page_size=1,
        checkpoint=lambda: checkpoints.append(None),
        progress_callback=lambda stage, count, total: progress.append(count),
    )
    db_session.commit()

    assert revoked == 2
    assert len(checkpoints) == 2
    assert progress == [0, 1, 2]
    claims = db_session.exec(
        select(EntityIdentifierClaim).order_by(EntityIdentifierClaim.created_at)
    ).all()
    by_id = {claim.id: claim for claim in claims}
    assert by_id[predecessor_claim.id].revoked_at is not None
    assert (
        by_id[predecessor_claim.id].metadata_json["revoked_reason"]
        == "superseded_tabular_mapping_version"
    )
    assert by_id[current_claim.id].revoked_at is None
    assert by_id[second_predecessor_claim.id].revoked_at is not None


def _claim(
    *,
    project: Project,
    entity_id,
    namespace_id,
    table_id,
    mapping_id,
) -> EntityIdentifierClaim:
    return EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity_id,
        entity_type_name="food_product",
        namespace_id=namespace_id,
        namespace_name="fda_recall_number",
        raw_value="F-0001-2026",
        normalized_value="F-0001-2026",
        source_asset_kind="datatable",
        source_asset_id=table_id,
        source_locator={"row_key": "row-1"},
        validation_status="valid",
        metadata_json={
            "source": "tabular_mapping.identity_resolution",
            "mapping_id": str(mapping_id),
            "source_column": "recall_number",
        },
    )
