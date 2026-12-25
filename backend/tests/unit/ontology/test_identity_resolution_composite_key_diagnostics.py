import uuid

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_metrics import (
    composite_key_coverage_stats,
)


def test_multi_key_composite_preflight_reports_disambiguating_properties(
    db_session: Session,
    project: Project,
) -> None:
    source_asset_id = uuid.uuid4()
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Fact A",
                aliases=[],
                properties={
                    "source_key": "shared",
                    "secondary_key": "left",
                    "disambiguator": "left payload",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_asset_id,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Fact B",
                aliases=[],
                properties={
                    "source_key": "shared",
                    "secondary_key": "right",
                    "disambiguator": "right payload",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_asset_id,
            ),
        ]
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="source_fact",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        composite_key_config={
            "keys": [
                {
                    "name": "primary_source_key",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["source_key"]},
                    ],
                },
                {
                    "name": "secondary_source_key",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["secondary_key"]},
                    ],
                },
            ]
        },
        activation_gate_config={
            "enabled": True,
            "max_divergent_composite_key_blocks": 0,
        },
        candidate_storage_policy=dict(ir.DEFAULT_CANDIDATE_STORAGE_POLICY),
        qa_sample_size=0,
        metadata_json={"source_defined": True},
    )
    db_session.add(contract)
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    key_stats = result.run.metadata_json["candidate_summary"]["composite_key"]["composite_keys"][
        "primary_source_key"
    ]
    assert result.run.metadata_json["activation_gate"]["status"] == "fail"
    assert key_stats["divergent_payload_blocks"] == 1
    assert key_stats["disambiguating_properties"][0] == {
        "property_path": ["disambiguator"],
        "blocks_with_property": 1,
        "resolved_divergent_blocks": 1,
        "largest_payload_variants_after": 1,
        "largest_split_values": 2,
    }
    assert result.run.counts["candidates_stored"] == 0
    assert result.graph_revision is None


def test_source_defined_composite_keys_only_measure_their_source_asset(
    db_session: Session,
    project: Project,
) -> None:
    source_a_id = uuid.uuid4()
    source_b_id = uuid.uuid4()
    source_a_mapping_id = uuid.uuid4()
    source_b_mapping_id = uuid.uuid4()
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Source A Fact 1",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(source_a_mapping_id)},
                    "source_key": "shared",
                    "payload": "left",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_a_id,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Source A Fact 2",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(source_a_mapping_id)},
                    "source_key": "shared",
                    "payload": "right",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_a_id,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Source B Fact",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(source_b_mapping_id)},
                    "source_key": "unique",
                    "payload": "only",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_b_id,
            ),
        ]
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="source_fact",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        composite_key_config={
            "keys": [
                {
                    "name": "source_a_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["source_key"]},
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(source_a_mapping_id),
                        "datatable_id": str(source_a_id),
                    },
                },
                {
                    "name": "source_b_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["source_key"]},
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(source_b_mapping_id),
                        "datatable_id": str(source_b_id),
                    },
                },
            ]
        },
        activation_gate_config={
            "enabled": True,
            "max_divergent_composite_key_blocks": 0,
        },
        candidate_storage_policy=dict(ir.DEFAULT_CANDIDATE_STORAGE_POLICY),
        qa_sample_size=0,
        metadata_json={"source_defined": True},
    )
    db_session.add(contract)
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    key_stats = result.run.metadata_json["candidate_summary"]["composite_key"]["composite_keys"]
    assert result.run.metadata_json["activation_gate"]["status"] == "fail"
    assert key_stats["source_a_identity"]["divergent_payload_blocks"] == 1
    assert key_stats["source_a_identity"]["largest_divergent_duplicate_block"] == 2
    assert key_stats["source_b_identity"]["duplicate_blocks"] == 0
    assert key_stats["source_b_identity"]["divergent_payload_blocks"] == 0
    assert "disambiguating_properties" not in key_stats["source_b_identity"]
    assert result.graph_revision is None


def test_composite_key_coverage_stats_respect_source_scope(
    db_session: Session,
    project: Project,
) -> None:
    source_a_id = uuid.uuid4()
    source_b_id = uuid.uuid4()
    source_a_mapping_id = uuid.uuid4()
    source_b_mapping_id = uuid.uuid4()
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Source A Fact",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(source_a_mapping_id)},
                    "source_key": "shared",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_a_id,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Source B Fact",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(source_b_mapping_id)},
                    "source_key": "shared",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_b_id,
            ),
        ]
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="source_fact",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        composite_key_config={
            "keys": [
                {
                    "name": "source_a_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["source_key"]},
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(source_a_mapping_id),
                        "datatable_id": str(source_a_id),
                    },
                },
                {
                    "name": "source_b_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["source_key"]},
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(source_b_mapping_id),
                        "datatable_id": str(source_b_id),
                    },
                },
            ]
        },
    )
    db_session.add(contract)
    db_session.commit()

    stats = composite_key_coverage_stats(
        db_session,
        project=project,
        entity_type="source_fact",
        contract=contract,
        entity_count=2,
    )

    assert stats["source_a_identity"]["entities_in_scope"] == 1
    assert stats["source_a_identity"]["entities_with_complete_key"] == 1
    assert stats["source_a_identity"]["duplicate_blocks"] == 0
    assert stats["source_a_identity"]["coverage_ratio"] == 1.0
    assert stats["source_b_identity"]["entities_in_scope"] == 1
    assert stats["source_b_identity"]["duplicate_blocks"] == 0
    assert stats["source_b_identity"]["coverage_ratio"] == 1.0


def test_source_defined_composite_keys_only_measure_their_mapping_revision(
    db_session: Session,
    project: Project,
) -> None:
    source_asset_id = uuid.uuid4()
    active_mapping_id = uuid.uuid4()
    superseded_mapping_id = uuid.uuid4()
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Active Source Fact",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(active_mapping_id)},
                    "source_key": "unique",
                    "payload": "active",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_asset_id,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Superseded Source Fact 1",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(superseded_mapping_id)},
                    "source_key": "shared",
                    "payload": "old-left",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_asset_id,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="source_fact",
                canonical_name="Superseded Source Fact 2",
                aliases=[],
                properties={
                    "_tabular": {"mapping_id": str(superseded_mapping_id)},
                    "source_key": "shared",
                    "payload": "old-right",
                },
                mention_count=1,
                source_asset_kind="datatable",
                source_asset_id=source_asset_id,
            ),
        ]
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="source_fact",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        composite_key_config={
            "keys": [
                {
                    "name": "active_source_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "property", "path": ["source_key"]},
                    ],
                    "source": {
                        "kind": "tabular_mapping",
                        "mapping_id": str(active_mapping_id),
                        "datatable_id": str(source_asset_id),
                    },
                }
            ]
        },
        activation_gate_config={
            "enabled": True,
            "max_divergent_composite_key_blocks": 0,
        },
        candidate_storage_policy=dict(ir.DEFAULT_CANDIDATE_STORAGE_POLICY),
        qa_sample_size=0,
        metadata_json={"source_defined": True},
    )
    db_session.add(contract)
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    key_stats = result.run.metadata_json["candidate_summary"]["composite_key"]["composite_keys"]
    assert result.run.metadata_json["activation_gate"]["status"] == "pass"
    assert key_stats["active_source_identity"]["duplicate_blocks"] == 0
    assert key_stats["active_source_identity"]["divergent_payload_blocks"] == 0
