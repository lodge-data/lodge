"""Coverage for the large-project ontology path audit."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.core.db.owner_operations import create_asset_table
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    tabular_relationship_projector_id,
)
from backend.tests.contracts.ontology.network_projection_helpers import (
    seed_fresh_network_projection,
)


def test_e2e_path_audit_reports_full_projection_resolution_relationship_path(
    db_session: Session,
    project: Project,
) -> None:
    revision = _active_revision(db_session, project, membership_count=3)
    table = _table(db_session, project)
    mapping = _mapping(
        db_session,
        project=project,
        table=table,
        entity_type="authorship",
        relationship_mappings=[
            {"relationship_type": "authorship_author"},
            {"relationship_type": "authorship_publication"},
        ],
    )
    _materialization_run(db_session, project=project, table=table, mapping=mapping)
    _contract(db_session, project, entity_type="authorship")
    fact = _entity(db_session, project, entity_type="authorship", name="Authorship row")
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    publication = _entity(db_session, project, entity_type="publication", name="Compiler Notes")
    _relationship_type(
        db_session,
        project,
        name="authorship_author",
        from_type="authorship",
        to_type="author",
    )
    _relationship_type(
        db_session,
        project,
        name="authorship_publication",
        from_type="authorship",
        to_type="publication",
    )
    first_edge = _relationship(
        db_session,
        project,
        from_entity=fact,
        to_entity=author,
        relationship_type="authorship_author",
        mapping=mapping,
    )
    second_edge = _relationship(
        db_session,
        project,
        from_entity=fact,
        to_entity=publication,
        relationship_type="authorship_publication",
        mapping=mapping,
    )
    _relationship_contribution(db_session, project, table, mapping, first_edge, index=1)
    _relationship_contribution(db_session, project, table, mapping, second_edge, index=2)
    db_session.commit()
    seed_fresh_network_projection(
        db_session,
        project,
        entities=[fact, author, publication],
        relationships=[first_edge, second_edge],
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["gate_status"] == "pass", {
        "findings": payload["findings"],
        "network_projection": payload["network_projection"],
    }
    assert payload["resolution"]["active_revision"]["id"] == str(revision.id)
    assert payload["resolution"]["active_revision_rows"]["active_rows"] == 1
    assert payload["resolution"]["active_revision_rows"]["active_revision_ids"] == [
        str(revision.id)
    ]
    assert payload["relationships"]["integrity"]["endpoint_type_mismatch_edges"] == 0
    assert payload["relationships"]["support_distribution"]["supported_edges"] == 2
    non_llm = payload["semantic_relationship_projection"]["non_llm_relationship_contributions"]
    assert non_llm[0]["projector_key"] == TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY
    opportunities = payload["semantic_relationship_projection"]["source_defined_lift_opportunities"]
    assert opportunities[0]["fact_entity_type"] == "authorship"
    assert any(item["code"] == "semantic_fact_lift_opportunities" for item in payload["findings"])


def test_e2e_path_audit_fails_relationship_type_mismatches(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    table = _table(db_session, project)
    mapping = _mapping(
        db_session,
        project=project,
        table=table,
        entity_type="authorship",
        relationship_mappings=[{"relationship_type": "authorship_author"}],
    )
    _materialization_run(db_session, project=project, table=table, mapping=mapping)
    fact = _entity(db_session, project, entity_type="authorship", name="Authorship row")
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    _relationship_type(
        db_session,
        project,
        name="authorship_author",
        from_type="author",
        to_type="publication",
    )
    edge = _relationship(
        db_session,
        project,
        from_entity=fact,
        to_entity=author,
        relationship_type="authorship_author",
        mapping=mapping,
    )
    _relationship_contribution(db_session, project, table, mapping, edge, index=1)
    db_session.commit()
    seed_fresh_network_projection(
        db_session,
        project,
        entities=[fact, author],
        relationships=[edge],
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["gate_status"] == "fail"
    assert {
        finding["code"] for finding in payload["findings"] if finding["severity"] == "error"
    } == {"endpoint_type_mismatch_edges"}


def test_e2e_path_audit_does_not_flag_proportionate_review_queue(
    db_session: Session,
    project: Project,
) -> None:
    # A large review queue (2,500) is healthy when it is a small fraction of all
    # scored pairs (100k = 2.5%). Review candidates are never capped, so this is
    # neither an error nor a calibration anomaly -- nothing about the review
    # queue should be flagged.
    _active_revision(db_session, project, membership_count=2)
    contract = _contract(db_session, project, entity_type="author", strategy="probabilistic_auto")
    db_session.add(
        EntityResolutionRun(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="author",
            status="completed",
            counts={
                "review": 2_500,
                "review_samples_stored": 2_500,
                "candidates_stored": 2_500,
                "candidate_pairs_considered": 100_000,
                "auto_merge": 0,
            },
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    codes = {finding["code"] for finding in payload["findings"]}
    assert "resolution_review_queue_exceeds_qa_sample" not in codes
    assert "resolution_review_samples_exceed_qa_sample_size" not in codes
    assert "resolution_review_band_anomalous" not in codes


def test_e2e_path_audit_flags_invalid_resolution_contracts(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=1)
    _contract(
        db_session,
        project,
        entity_type="clinical_trial_site",
        strategy="probabilistic_auto",
        hard_identifier_namespaces=["nct_id"],
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["gate_status"] == "fail"
    invalid_contracts = payload["resolution"]["invalid_contracts"]
    assert invalid_contracts["invalid_contracts"] == 1
    assert invalid_contracts["details"][0]["entity_type"] == "clinical_trial_site"
    assert any(item["code"] == "invalid_resolution_contracts" for item in payload["findings"])


def test_e2e_path_audit_flags_active_outputs_from_inactive_tabular_mappings(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=1)
    table = _table(db_session, project)
    mapping = _mapping(
        db_session,
        project=project,
        table=table,
        entity_type="lost_source",
        relationship_mappings=[],
    )
    mapping.status = "superseded"
    run = _materialization_run(db_session, project=project, table=table, mapping=mapping)
    entity = _entity(
        db_session,
        project,
        entity_type="lost_source",
        name="Still active after source deactivation",
    )
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key="row-1",
            source_columns={},
            identity_values={"external_id": "row-1"},
        )
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    assert payload["gate_status"] == "fail"
    assert (
        payload["materialization"]["inactive_mapping_outputs"][
            "active_entities_from_inactive_mappings"
        ]
        == 1
    )
    assert any(
        item["code"] == "active_entities_from_inactive_tabular_mappings"
        for item in payload["findings"]
    )


def _active_revision(
    session: Session,
    project: Project,
    *,
    membership_count: int,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={"membership_count": membership_count},
    )
    project.active_entity_graph_revision_id = revision.id
    session.add(project)
    session.add(revision)
    session.flush()
    return revision


def _table(session: Session, project: Project) -> DataTable:
    table_name = f"data_{project.id.hex[:8]}_authorships_{uuid.uuid4().hex[:8]}"
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Authorships",
        pg_table_name=table_name,
        columns=[{"name": "author_id"}, {"name": "publication_id"}],
        row_count=1,
        live_transaction_id=None,
        storage_format=STORAGE_FORMAT_ICEBERG,
    )
    session.add(table)
    session.flush()
    transaction = DataTableTransaction(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key=f"iceberg://{project.id}/{table.id}",
        row_count=1,
        committed_at=datetime.now(timezone.utc),
        schema_snapshot=table.columns,
        idempotency_key=f"ontology-e2e-path-{table.id}",
        iceberg_snapshot_id=1,
    )
    session.add(transaction)
    session.flush()
    table.live_transaction_id = transaction.id
    create_asset_table(session, table_name, [("author_id", "text"), ("publication_id", "text")])
    session.flush()
    return table


def _mapping(
    session: Session,
    *,
    project: Project,
    table: DataTable,
    entity_type: str,
    relationship_mappings: list[dict],
    semantic_fact_lifts: list[dict] | None = None,
) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        status="active",
        name=f"{entity_type} mapping",
        schema_fingerprint="fixture-schema",
        mapping_config={
            "entity_type": entity_type,
            "relationship_mappings": relationship_mappings,
            "semantic_fact_lifts": semantic_fact_lifts or [],
        },
    )
    session.add(mapping)
    session.flush()
    return mapping


def _materialization_run(
    session: Session,
    *,
    project: Project,
    table: DataTable,
    mapping: TabularOntologyMapping,
) -> TabularOntologyMaterializationRun:
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=table.live_transaction_id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        row_count=1,
        entity_count=1,
        relationship_count=2,
        failed_row_count=0,
    )
    session.add(run)
    session.flush()
    return run


def _contract(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    strategy: str = "disabled",
    hard_identifier_namespaces: list[str] | None = None,
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        strategy=strategy,
        hard_identifier_namespaces=hard_identifier_namespaces or [],
    )
    session.add(contract)
    session.flush()
    return contract


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _relationship_type(
    session: Session,
    project: Project,
    *,
    name: str,
    from_type: str,
    to_type: str,
) -> RelationshipTypeDefinition:
    relationship_type = RelationshipTypeDefinition(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        from_entity_type=from_type,
        to_entity_type=to_type,
        cardinality="many_to_many",
    )
    session.add(relationship_type)
    session.flush()
    return relationship_type


def _relationship(
    session: Session,
    project: Project,
    *,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
    mapping: TabularOntologyMapping | None = None,
) -> EntityRelationship:
    relationship = EntityRelationship(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type=relationship_type,
        projector_id=tabular_relationship_projector_id(mapping.id) if mapping else None,
    )
    session.add(relationship)
    session.flush()
    return relationship


def _relationship_contribution(
    session: Session,
    project: Project,
    table: DataTable,
    mapping: TabularOntologyMapping,
    relationship: EntityRelationship,
    *,
    index: int,
) -> OntologyRelationshipContribution:
    contribution = OntologyRelationshipContribution(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        source_locator={"row_key": "row-1"},
        contribution_key=f"relationship-{index}",
        relationship_type=relationship.relationship_type,
        evidence_locator={"row_key": "row-1"},
        from_entity_id=relationship.from_entity_id,
        to_entity_id=relationship.to_entity_id,
        relationship_id=relationship.id,
        projector_id=tabular_relationship_projector_id(mapping.id),
        write_scope=tabular_relationship_projector_id(mapping.id),
        status="active",
    )
    session.add(contribution)
    session.flush()
    return contribution
