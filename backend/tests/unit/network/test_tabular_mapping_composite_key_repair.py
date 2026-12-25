import uuid

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping


def _source_mapping(
    session: Session,
    project: Project,
    *,
    property_mappings: list[dict] | None = None,
) -> tuple[DataTable, TabularOntologyMapping]:
    property_mappings = list(property_mappings or [])
    property_columns = [
        str(item.get("column"))
        for item in property_mappings
        if isinstance(item, dict) and item.get("column")
    ]
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Regulatory source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": column, "type": "TEXT"} for column in ["application_number", *property_columns]
        ],
        row_count=0,
        source_filename="regulatory.csv",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Regulatory mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "regulatory_submission",
            "identity_columns": ["application_number"],
            "name_column": None,
            "property_mappings": property_mappings,
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": {"composite_from_identity_columns": True},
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
    mapping_id: uuid.UUID,
    name: str,
    properties: dict[str, str] | None = None,
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="regulatory_submission",
        canonical_name=name,
        aliases=[],
        properties={
            "_tabular": {
                "identity": {"application_number": "BLA125469"},
                "mapping_id": str(mapping_id),
            },
            **(properties or {}),
        },
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table_id,
    )


def test_source_defined_default_gate_allows_large_exact_duplicate_blocks(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _source_mapping(db_session, project)
    db_session.add_all(
        [
            _source_entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                name=f"BLA125469 exact duplicate {index}",
                properties={"semantic_payload": "same"},
            )
            for index in range(4)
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

    gate = result.run.metadata_json["activation_gate"]
    assert gate["status"] == "pass"
    assert gate["metrics"]["largest_exact_duplicate_block"] == 4
    assert gate["metrics"]["largest_divergent_duplicate_block"] == 0
    assert result.run.counts["auto_merge"] == 3
    assert result.graph_revision is not None


def test_source_defined_disambiguator_repair_splits_divergent_row_fact_blocks(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _source_mapping(
        db_session,
        project,
        property_mappings=[
            {"property": "document_key", "column": "document_key"},
            {"property": "semantic_payload", "column": "semantic_payload"},
        ],
    )
    db_session.add_all(
        [
            _source_entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                name="BLA125469 review duplicate A",
                properties={"document_key": "review", "semantic_payload": "same"},
            ),
            _source_entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                name="BLA125469 review duplicate B",
                properties={"document_key": "review", "semantic_payload": "same"},
            ),
            _source_entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                name="BLA125469 label",
                properties={"document_key": "label", "semantic_payload": "different"},
            ),
        ]
    )
    initial_contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    assert initial_contract is not None
    # An operator gate the source never states: the three rows share one key,
    # so a block of 3 trips it, and the repaired block of 2 does not.
    initial_contract.activation_gate_config = {
        **dict(initial_contract.activation_gate_config or {}),
        "max_duplicate_block_size": 2,
    }
    db_session.add(initial_contract)
    db_session.commit()

    blocked = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=initial_contract.id,
    )

    assert blocked.run.metadata_json["activation_gate"]["status"] == "fail"
    assert blocked.graph_revision is None

    repair = ir.apply_source_defined_composite_key_disambiguators(
        db_session,
        mapping_id=mapping.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        property_paths=["document_key"],
    )
    db_session.commit()
    db_session.refresh(initial_contract)

    assert repair["status"] == "repaired"
    assert repair["added_property_paths"] == [["document_key"]]
    assert initial_contract.enabled is False
    repaired_contract = db_session.get(
        EntityResolutionContract,
        uuid.UUID(repair["contract"]["id"]),
    )
    assert repaired_contract is not None
    assert repaired_contract.version == initial_contract.version + 1
    assert repaired_contract.composite_key_config["keys"][0]["components"][-1] == {
        "kind": "property",
        "path": ["document_key"],
    }
    # The repair is a source sync, and a source sync carries operator gates.
    assert repaired_contract.activation_gate_config["max_duplicate_block_size"] == 2

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=repaired_contract.id,
    )

    assert result.run.metadata_json["activation_gate"]["status"] == "pass"
    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["graph_changing_decisions"] == 1
    assert result.graph_revision is not None


def test_source_defined_disambiguator_repair_rejects_undeclared_properties(
    db_session: Session,
    project: Project,
) -> None:
    _table, mapping = _source_mapping(
        db_session,
        project,
        property_mappings=[{"property": "document_key", "column": "document_key"}],
    )

    with pytest.raises(ir.CompositeKeyRepairError, match="property_mappings"):
        ir.apply_source_defined_composite_key_disambiguators(
            db_session,
            mapping_id=mapping.id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            property_paths=["semantic_payload"],
        )
