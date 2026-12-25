import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.tabular_mapping.identifiers.claims as tabular_claims
import backend.modules.ontology.tabular_mapping.identifiers.persistence as claim_persistence
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)


def test_source_defined_claim_backfill_uses_mapping_definition(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="regulatory_submission",
        identity_columns=["application_number", "document_key"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "fda_application_number",
                    "column": "application_number",
                    "role": "composite_component",
                }
            ],
            "composite_from_identity_columns": True,
        },
    )
    entity = source_entity(
        project,
        table_id=table.id,
        name="BLA supplement",
        identity={"application_number": "BLA 125469", "document_key": "review"},
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add_all([entity, run])
    db_session.flush()
    contribution = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=entity.id,
        row_key="row-1",
        source_columns={"application_number": "BLA 125469", "document_key": "review"},
        identity_values={"application_number": "BLA 125469", "document_key": "review"},
    )
    db_session.add(contribution)
    db_session.commit()

    inserted = ir.backfill_source_defined_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="regulatory_submission",
    )

    assert inserted == 1
    claim = db_session.exec(select(EntityIdentifierClaim)).one()
    assert claim.namespace_name == "fda_application_number"
    assert claim.normalized_value == "BLA125469"
    assert claim.entity_tabular_contribution_id == contribution.id
    assert claim.metadata_json["source"] == "tabular_mapping.identity_resolution.backfill"

    def fail_if_contributions_are_scanned(*args, **kwargs):
        raise AssertionError("completed source-defined claim backfill should skip row scan")

    monkeypatch.setattr(
        tabular_claims,
        "_tabular_entity_contributions",
        fail_if_contributions_are_scanned,
    )
    inserted_again = ir.backfill_source_defined_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="regulatory_submission",
    )

    assert inserted_again == 0


def test_source_defined_claim_backfill_uses_fact_type_identity_claims(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="coauthorship_edge",
        identity_columns=["source_author_id", "target_author_id", "work_id"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_work_id",
                    "column": "work_id",
                    "role": "composite_component",
                }
            ],
        },
    )
    entity = source_entity(
        project,
        table_id=table.id,
        name="Ada Lovelace coauthored with Grace Hopper",
        entity_type="coauthorship_edge",
        identity={
            "source_author_id": "https://openalex.org/A123",
            "target_author_id": "https://openalex.org/A456",
            "work_id": "https://openalex.org/W789",
        },
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add_all([entity, run])
    db_session.flush()
    contribution = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=entity.id,
        row_key="row-1",
        source_columns={
            "source_author_id": "https://openalex.org/A123",
            "target_author_id": "https://openalex.org/A456",
            "work_id": "https://openalex.org/W789",
        },
        identity_values={
            "source_author_id": "https://openalex.org/A123",
            "target_author_id": "https://openalex.org/A456",
            "work_id": "https://openalex.org/W789",
        },
    )
    db_session.add(contribution)
    db_session.commit()

    inserted = ir.backfill_source_defined_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="coauthorship_edge",
    )

    assert inserted == 1
    claims = db_session.exec(
        select(EntityIdentifierClaim).order_by(
            EntityIdentifierClaim.namespace_name,
            EntityIdentifierClaim.normalized_value,
        )
    ).all()
    assert [
        (
            claim.namespace_name,
            claim.normalized_value,
            claim.source_locator["row_key"],
            claim.metadata_json["source_column"],
        )
        for claim in claims
    ] == [
        ("openalex_work_id", "W789", "row-1", "work_id"),
    ]
    assert all(claim.entity_tabular_contribution_id == contribution.id for claim in claims)
    assert all(
        claim.metadata_json["source"] == "tabular_mapping.identity_resolution.backfill"
        for claim in claims
    )


def test_source_defined_claim_backfill_revokes_unlocated_shadow_claims(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="coauthorship_edge",
        identity_columns=["work_id"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_work_id",
                    "column": "work_id",
                    "role": "composite_component",
                }
            ],
        },
    )
    namespace = {
        row.name: row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    }["openalex_work_id"]
    entity = source_entity(
        project,
        table_id=table.id,
        name="Ada Lovelace coauthored with Grace Hopper",
        entity_type="coauthorship_edge",
        identity={"work_id": "https://openalex.org/W789"},
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add_all([entity, run])
    db_session.flush()
    contribution = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=entity.id,
        row_key="row-1",
        source_columns={"work_id": "https://openalex.org/W789"},
        identity_values={"work_id": "https://openalex.org/W789"},
    )
    db_session.add(contribution)
    db_session.commit()

    generic_claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        entity_type_name="coauthorship_edge",
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="https://openalex.org/W789",
        normalized_value="W789",
        validation_status="valid",
        metadata_json={"source": "ontology_entity_contribution.entity_properties"},
    )
    db_session.add(generic_claim)
    db_session.commit()
    assert generic_claim.source_locator is None
    assert generic_claim.entity_tabular_contribution_id is None

    inserted = ir.backfill_source_defined_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="coauthorship_edge",
    )

    assert inserted == 1
    db_session.expire_all()
    claims = db_session.exec(
        select(EntityIdentifierClaim).order_by(EntityIdentifierClaim.created_at)
    ).all()
    assert len(claims) == 2
    assert claims[0].revoked_at is not None
    assert (
        claims[0].metadata_json["revoked_reason"]
        == "superseded_by_source_defined_identifier_claim"
    )
    assert claims[1].revoked_at is None
    assert claims[1].entity_tabular_contribution_id == contribution.id
    assert claims[1].source_locator["row_key"] == "row-1"


def test_source_defined_claim_backfill_revokes_superseded_rerun_claims(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="coauthorship_edge",
        identity_columns=["work_id"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_work_id",
                    "column": "work_id",
                    "role": "composite_component",
                }
            ],
        },
    )
    namespace = {
        row.name: row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    }["openalex_work_id"]
    entity = source_entity(
        project,
        table_id=table.id,
        name="Ada Lovelace coauthored with Grace Hopper",
        entity_type="coauthorship_edge",
        identity={"work_id": "https://openalex.org/W789"},
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add_all([entity, run])
    db_session.flush()
    old_claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        entity_type_name="coauthorship_edge",
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="https://openalex.org/W789",
        normalized_value="W789",
        source_asset_kind="datatable",
        source_asset_id=table.id,
        source_locator={"row_key": "row-1", "transaction_id": "old"},
        validation_status="valid",
        metadata_json={
            "source": "tabular_mapping.identity_resolution",
            "mapping_id": str(mapping.id),
            "source_column": "work_id",
        },
    )
    contribution = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=entity.id,
        row_key="row-1",
        source_columns={"work_id": "https://openalex.org/W789"},
        identity_values={"work_id": "https://openalex.org/W789"},
        source_asset_kind="datatable",
        source_asset_id=table.id,
    )
    db_session.add_all([old_claim, contribution])
    db_session.commit()

    inserted = ir.backfill_source_defined_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="coauthorship_edge",
    )

    assert inserted == 1
    db_session.expire_all()
    claims = db_session.exec(
        select(EntityIdentifierClaim).order_by(EntityIdentifierClaim.created_at)
    ).all()
    assert len(claims) == 2
    assert claims[0].revoked_at is not None
    assert (
        claims[0].metadata_json["revoked_reason"]
        == "superseded_by_source_defined_identifier_claim_rerun"
    )
    assert claims[1].revoked_at is None
    assert claims[1].entity_tabular_contribution_id == contribution.id


def test_bulk_source_defined_claim_rerun_refreshes_active_claim_in_place(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="coauthorship_edge",
        identity_columns=["work_id"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_work_id",
                    "column": "work_id",
                    "role": "composite_component",
                }
            ],
        },
    )
    namespace = {
        row.name: row
        for row in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    }["openalex_work_id"]
    entity = source_entity(
        project,
        table_id=table.id,
        name="Ada Lovelace coauthored with Grace Hopper",
        entity_type="coauthorship_edge",
        identity={"work_id": "https://openalex.org/W789"},
    )
    db_session.add(entity)
    db_session.flush()
    old_claim = EntityIdentifierClaim(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        entity_type_name="coauthorship_edge",
        namespace_id=namespace.id,
        namespace_name=namespace.name,
        raw_value="https://openalex.org/W789",
        normalized_value="W789",
        source_asset_kind="datatable",
        source_asset_id=table.id,
        source_locator={"row_key": "row-1", "transaction_id": "old"},
        validation_status="valid",
        metadata_json={
            "source": "tabular_mapping.identity_resolution",
            "mapping_id": str(mapping.id),
            "source_column": "work_id",
        },
    )
    db_session.add(old_claim)
    db_session.commit()

    now = utcnow()
    new_claim_id = old_claim.id
    while new_claim_id == old_claim.id:
        new_claim_id = uuid.uuid4()
    rerun_value = {
        "id": new_claim_id,
        "created_at": now,
        "updated_at": now,
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "entity_id": entity.id,
        "entity_type_name": "coauthorship_edge",
        "namespace_id": namespace.id,
        "namespace_name": namespace.name,
        "raw_value": "https://openalex.org/W789",
        "normalized_value": "W789",
        "source_asset_kind": "datatable",
        "source_asset_id": table.id,
        "source_locator": {"row_key": "row-1", "transaction_id": "new"},
        "source_materialization_id": None,
        "entity_tabular_contribution_id": None,
        "projection_run_id": None,
        "confidence": 1.0,
        "validation_status": "valid",
        "metadata_json": {
            "source": "tabular_mapping.identity_resolution",
            "mapping_id": str(mapping.id),
            "source_column": "work_id",
        },
    }
    claim_persistence.persist_identifier_claim_values(db_session, [rerun_value])

    db_session.expire_all()
    claims = db_session.exec(
        select(EntityIdentifierClaim).order_by(EntityIdentifierClaim.created_at)
    ).all()
    assert len(claims) == 1
    assert claims[0].id == old_claim.id
    assert claims[0].source_locator["transaction_id"] == "new"
    assert claims[0].revoked_at is None
    stable_location = db_session.execute(
        text("SELECT ctid::text FROM entity_identifier_claims WHERE id = :id"),
        {"id": old_claim.id},
    ).scalar_one()
    stable_updated_at = claims[0].updated_at

    claim_persistence.persist_identifier_claim_values(
        db_session,
        [{**rerun_value, "id": uuid.uuid4(), "updated_at": utcnow()}],
    )
    db_session.flush()

    assert (
        db_session.execute(
            text("SELECT ctid::text FROM entity_identifier_claims WHERE id = :id"),
            {"id": old_claim.id},
        ).scalar_one()
        == stable_location
    )
    db_session.expire_all()
    unchanged = db_session.get(EntityIdentifierClaim, old_claim.id)
    assert unchanged is not None
    assert unchanged.updated_at == stable_updated_at
