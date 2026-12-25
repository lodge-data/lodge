from __future__ import annotations

import uuid

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_RUN_COMPLETED,
    EntityIdentifierClaim,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.auditing.accuracy_reasons import why_not_merged


def test_accuracy_audit_reports_claim_coverage_duplicates_and_review_debt(
    db_session: Session,
    project: Project,
) -> None:
    namespaces = ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    namespace = {row.name: row for row in namespaces}["openalex_author_id"]
    authors = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="author",
            canonical_name=name,
            aliases=[],
            properties={},
            mention_count=1,
        )
        for name in ("Jane Doe", "J. Doe", "John Smith")
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": "openalex_author_id", "role": "entity_unique"}],
        },
    )
    db_session.add_all([*authors, contract])
    db_session.flush()
    for entity in authors[:2]:
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="author",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="https://openalex.org/A123",
                normalized_value="A123",
                validation_status=IDENTIFIER_CLAIM_VALID,
            )
        )
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="author",
        status=RESOLUTION_RUN_COMPLETED,
        counts={"review_total": 1, "review": 1},
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="author",
            pair_key=ir.pair_key(authors[0].id, authors[2].id),
            source_entity_id=authors[0].id,
            candidate_entity_id=authors[2].id,
            source_kind="splink_review",
            score=0.91,
            action=RESOLUTION_CANDIDATE_REVIEW,
            explanation="Near-name match requires hard evidence.",
        )
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["author"],
    )

    row = payload["entity_types"][0]
    coverage = row["identifier_claim_coverage"]["openalex_author_id"]
    assert coverage["entities_with_claim"] == 2
    assert coverage["coverage_ratio"] == 0.666667
    assert row["duplicate_identifier_blocks"]["openalex_author_id"]["largest_block"] == 2
    assert {"reason": "missing_entity_unique_claims", "count": 1} in row["why_not_merged"]
    assert {"reason": "latest_run_review_candidates", "count": 1} in row["why_not_merged"]
    assert payload["gate_status"] == "fail"
    assert {
        "severity": "error",
        "code": "identity_resolution_review_candidates_unresolved",
        "message": "Latest resolution run left review candidates unresolved.",
        "entity_type": "author",
        "count": 1,
    } in payload["findings"]
    assert row["latest_run"]["candidate_action_counts"] == {"review": 1}


def test_accuracy_audit_defaults_to_project_tenant_for_contract_lookup(
    db_session: Session,
    project: Project,
) -> None:
    tenant_id = uuid.uuid4()
    project.tenant_id = tenant_id
    db_session.add(project)
    db_session.flush()
    entity = Entity(
        tenant_id=tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Jane Doe",
        aliases=[],
        properties={},
        mention_count=1,
    )
    contract = EntityResolutionContract(
        tenant_id=tenant_id,
        project_id=project.id,
        entity_type_name="author",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": "openalex_author_id", "role": "entity_unique"}],
        },
    )
    db_session.add_all([entity, contract])
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=None,
        project_id=project.id,
        entity_type_names=["author"],
    )

    assert payload["options"]["requested_tenant_id"] is None
    assert payload["options"]["effective_tenant_id"] == str(tenant_id)
    assert payload["entity_types"][0]["contract"]["id"] == str(contract.id)
    assert {"reason": "no_active_contract", "count": 1} not in payload["entity_types"][0][
        "why_not_merged"
    ]


def test_activation_gate_blocks_low_composite_key_coverage(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _source_mapping(
        db_session,
        project,
        entity_type="regulatory_submission",
        identity_columns=["application_number", "submission_number"],
        identity_resolution={
            "composite_from_identity_columns": True,
            "activation_gates": {"min_composite_key_coverage": 1.0},
        },
    )
    db_session.add_all(
        [
            _source_entity(
                project,
                table_id=table.id,
                name="BLA125469 supplement 7",
                identity={"application_number": "BLA125469", "submission_number": "7"},
            ),
            _source_entity(
                project,
                table_id=table.id,
                name="BLA 125469 supplement 7",
                identity={"application_number": "BLA125469", "submission_number": "7"},
            ),
            _source_entity(
                project,
                table_id=table.id,
                name="Incomplete row",
                identity={"application_number": "BLA125469", "submission_number": ""},
            ),
        ]
    )
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["graph_changing_decisions"] == 0
    assert result.graph_revision is None
    gate = result.run.metadata_json["activation_gate"]
    assert gate["status"] == "fail"
    assert gate["metrics"]["composite_key_coverage_ratio"] == 0.666667
    assert "composite_key_coverage_ratio below min_composite_key_coverage=1" in gate["reasons"]


def test_accuracy_audit_rolls_up_source_scoped_composite_coverage() -> None:
    row = {
        "active_entities": 7,
        "contract": {
            "strategy": "deterministic_only",
        },
        "source_mappings": {},
        "latest_run": {},
    }

    reasons = why_not_merged(
        row,
        {
            "composite_keys": {
                "source_a_identity": {
                    "entities_in_scope": 3,
                    "entities_with_complete_key": 3,
                },
                "source_b_identity": {
                    "entities_in_scope": 4,
                    "entities_with_complete_key": 4,
                },
            }
        },
    )

    assert {
        item["reason"] for item in reasons if item["reason"] == "missing_complete_source_key"
    } == set()


def test_accuracy_audit_reports_source_scoped_composite_gaps() -> None:
    row = {
        "active_entities": 7,
        "contract": {
            "strategy": "deterministic_only",
        },
        "source_mappings": {},
        "latest_run": {},
    }

    reasons = why_not_merged(
        row,
        {
            "composite_keys": {
                "source_a_identity": {
                    "entities_in_scope": 3,
                    "entities_with_complete_key": 3,
                },
                "source_b_identity": {
                    "entities_in_scope": 4,
                    "entities_with_complete_key": 2,
                },
            }
        },
    )

    assert {"reason": "missing_complete_source_key", "count": 2} in reasons


def test_accuracy_audit_does_not_require_source_key_outside_its_scope() -> None:
    row = {
        "active_entities": 65,
        "contract": {
            "strategy": "deterministic_only",
        },
        "source_mappings": {},
        "latest_run": {},
    }

    reasons = why_not_merged(
        row,
        {
            "entity_unique_claim_namespaces": ["url"],
            "entity_unique_claim_covered_entities": 63,
            "source_identity_covered_entities": 65,
            "composite_keys": {
                "rss_identity": {
                    "entities_in_scope": 2,
                    "entities_with_complete_key": 2,
                },
            },
        },
    )

    assert {"reason": "missing_entity_unique_claims", "count": 2} not in reasons
    assert {"reason": "missing_complete_source_key", "count": 63} not in reasons


def test_accuracy_audit_backfills_source_defined_claims(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _source_mapping(
        db_session,
        project,
        entity_type="publication",
        identity_columns=["doi"],
        identity_resolution={
            "identifier_claims": [
                {"namespace": "doi", "column": "doi", "role": "entity_unique"}
            ],
        },
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="Example paper",
        aliases=[],
        properties={"_tabular": {"identity": {"doi": "10.1000/EXAMPLE"}}},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table.id,
    )
    db_session.add(entity)
    db_session.flush()
    from backend.models.tables.tabular_ontology import (
        EntityTabularContribution,
        TabularOntologyMaterializationRun,
    )

    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key="row-1",
            source_columns={"doi": "https://doi.org/10.1000/EXAMPLE"},
            identity_values={"doi": "https://doi.org/10.1000/EXAMPLE"},
        )
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["publication"],
        sync_source_defined_contracts=True,
        backfill_source_claims=True,
    )

    assert payload["options"]["source_defined_contracts_synced"] == 1
    assert payload["options"]["source_defined_claims_inserted"] == 1
    assert payload["gate_status"] == "pass"
    assert payload["findings"] == []
    row = payload["entity_types"][0]
    assert row["identifier_claim_coverage"]["doi"]["coverage_ratio"] == 1.0
    assert row["source_mappings"]["expected_identifier_namespaces"] == ["doi"]


def test_accuracy_audit_reports_active_source_mapping_type_mismatches(
    db_session: Session,
    project: Project,
) -> None:
    table, _mapping = _source_mapping(
        db_session,
        project,
        entity_type="wikidata_entity",
        identity_columns=["item"],
        identity_resolution={
            "identifier_claims": [
                {"namespace": "wikidata_qid", "column": "item", "role": "entity_unique"}
            ],
        },
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="semaglutide",
        aliases=[],
        properties={"type": "chemical entity"},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        source_locator={"identity": {"item": "http://www.wikidata.org/entity/Q27261089"}},
    )
    scoped_target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="publication",
        canonical_name="scoped target",
        aliases=[],
        properties={"_tabular": {"unresolved_target": True}},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table.id,
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": "doi", "role": "entity_unique"}],
        },
    )
    db_session.add_all([entity, scoped_target, contract])
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["publication"],
        sample_size=3,
    )

    row = payload["entity_types"][0]
    assert payload["summary"]["types_with_source_projection_type_mismatches"] == 1
    assert row["source_projection_type_mismatches"]["count"] == 1
    assert row["source_projection_type_mismatches"]["sources"] == [
        {
            "source_asset_id": str(table.id),
            "source_name": table.display_name,
            "active_mapping_entity_types": ["wikidata_entity"],
            "entity_count": 1,
        }
    ]
    assert row["source_projection_type_mismatches"]["samples"][0]["canonical_name"] == (
        "semaglutide"
    )
    assert {"reason": "source_projection_type_mismatch", "count": 1} in row["why_not_merged"]
    assert payload["gate_status"] == "fail"
    assert {
        "severity": "error",
        "code": "identity_source_projection_type_mismatch",
        "message": "Active source projected entities into a type its mapping does not own.",
        "entity_type": "publication",
        "count": 1,
    } in payload["findings"]


def _source_mapping(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    identity_columns: list[str],
    identity_resolution: dict,
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"{entity_type} source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": column, "type": "TEXT"} for column in identity_columns],
        row_count=0,
        source_filename=f"{entity_type}.csv",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{entity_type} mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": entity_type,
            "identity_columns": identity_columns,
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": identity_resolution,
        },
    )
    session.add_all([table, mapping])
    session.commit()
    session.refresh(table)
    session.refresh(mapping)
    return table, mapping


def _source_entity(
    project: Project,
    *,
    table_id: uuid.UUID,
    name: str,
    identity: dict[str, str],
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="regulatory_submission",
        canonical_name=name,
        aliases=[],
        properties={"_tabular": {"identity": identity}},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table_id,
    )
