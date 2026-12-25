from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import (
    source_entity,
    source_mapping,
)


def test_source_defined_contract_keeps_grouping_identifier_siblings_apart(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="regulatory_submission",
        identity_columns=["application_number", "submission_number", "document_key"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "fda_application_number",
                    "column": "application_number",
                    "role": "grouping_key",
                }
            ],
            "composite_from_identity_columns": True,
            "activation_gates": {"max_duplicate_block_size": 3},
        },
    )
    first = source_entity(
        project,
        table_id=table.id,
        name="BLA125469 supplement 7",
        identity={
            "application_number": "BLA125469",
            "submission_number": "7",
            "document_key": "review",
        },
    )
    duplicate = source_entity(
        project,
        table_id=table.id,
        name="BLA 125469 SUPPL 7",
        identity={
            "application_number": "bla 125469",
            "submission_number": "7",
            "document_key": "review",
        },
    )
    sibling = source_entity(
        project,
        table_id=table.id,
        name="BLA125469 supplement 8",
        identity={
            "application_number": "BLA125469",
            "submission_number": "8",
            "document_key": "review",
        },
    )
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.add_all([first, duplicate, sibling])
    namespaces = ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
    namespace = {row.name: row for row in namespaces}["fda_application_number"]
    for entity in (first, duplicate, sibling):
        raw_value = entity.properties["_tabular"]["identity"]["application_number"]
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="regulatory_submission",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=raw_value,
                normalized_value=ir.normalize_identifier_value(namespace.name, raw_value),
                source_asset_kind="datatable",
                source_asset_id=table.id,
                validation_status="valid",
            )
        )
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["graph_changing_decisions"] == 1
    assert result.run.metadata_json["activation_gate"]["status"] == "pass"
    decision = db_session.exec(select(EntityResolutionDecision)).one()
    assert sibling.id not in {
        decision.source_entity_id,
        decision.candidate_entity_id,
    }


def test_activation_gate_blocks_oversized_source_defined_blocks(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="regulatory_submission",
        identity_columns=["application_number"],
        identity_resolution={
            "composite_from_identity_columns": True,
            "activation_gates": {"max_duplicate_block_size": 2},
        },
    )
    db_session.add_all(
        [
            source_entity(
                project,
                table_id=table.id,
                name=f"BLA125469 duplicate {index}",
                identity={"application_number": "BLA125469"},
            )
            for index in range(3)
        ]
    )
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    assert contract is not None

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["auto_merge"] == 2
    assert result.run.counts["candidate_pairs_considered"] == 2
    assert result.run.counts["candidates_stored"] == 0
    assert result.run.counts["decisions_written"] == 0
    assert result.run.counts["graph_changing_decisions"] == 0
    assert result.candidates == []
    assert result.graph_revision is None
    assert result.run.metadata_json["activation_preflight"] == {
        "evaluated": True,
        "blocked": True,
        "candidate_persistence_skipped": True,
    }
    gate = result.run.metadata_json["activation_gate"]
    assert gate["status"] == "fail"
    assert gate["blocked"] is True
    assert gate["metrics"]["largest_duplicate_block"] == 3
    assert "largest_duplicate_block exceeded max_duplicate_block_size=2" in gate["reasons"]
    persisted_candidates = db_session.exec(
        select(func.count(col(EntityResolutionCandidate.id))).where(
            col(EntityResolutionCandidate.run_id) == result.run.id
        )
    ).one()
    assert int(persisted_candidates or 0) == 0


def test_activation_gate_blocks_divergent_source_defined_payload_blocks(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = source_mapping(
        db_session,
        project,
        entity_type="regulatory_submission",
        identity_columns=["application_number"],
        identity_resolution={
            "composite_from_identity_columns": True,
            "activation_gates": {"max_duplicate_block_size": 10},
        },
    )
    db_session.add_all(
        [
            source_entity(
                project,
                table_id=table.id,
                name=f"BLA125469 payload variant {index}",
                identity={"application_number": "BLA125469"},
                properties={"semantic_payload": f"variant {index}"},
            )
            for index in range(3)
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

    gate = result.run.metadata_json["activation_gate"]
    composite_stats = result.run.metadata_json["candidate_summary"]["composite_key"][
        "composite_keys"
    ]
    assert gate["status"] == "fail"
    assert gate["blocked"] is True
    assert gate["metrics"]["divergent_composite_key_blocks"] == 1
    assert gate["metrics"]["largest_composite_payload_variants"] == 3
    assert (
        "divergent_composite_key_blocks exceeded max_divergent_composite_key_blocks=0"
        in gate["reasons"]
    )
    stats = composite_stats[next(iter(composite_stats))]
    assert stats["divergent_payload_blocks"] == 1
    assert stats["disambiguating_properties"][0] == {
        "property_path": ["semantic_payload"],
        "blocks_with_property": 1,
        "resolved_divergent_blocks": 1,
        "largest_payload_variants_after": 1,
        "largest_split_values": 3,
    }
    assert result.run.counts["candidates_stored"] == 0
    assert result.graph_revision is None
