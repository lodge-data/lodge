from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.sources.identity_repair import (
    repair_source_identity_definitions_for_project,
)
from backend.modules.ontology.tabular_mapping.sources.openalex import (
    openalex_source_identity_definition,
)

pytestmark = pytest.mark.unit


def test_openalex_source_identity_definition_requires_source_lineage() -> None:
    table = DataTable(
        tenant_id=None,
        project_id=uuid.uuid4(),
        display_name="OpenAlex Authors",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "author_id", "type": "TEXT"},
            {"name": "display_name", "type": "TEXT"},
        ],
        row_count=0,
        source_path="openalex://sync-1/authors",
    )

    definition = openalex_source_identity_definition(table)

    assert definition is not None
    assert definition["source_kind"] == "openalex"
    assert definition["table_key"] == "authors"
    assert definition["entity_type"] == "author"
    assert definition["identity_resolution"]["identifier_claims"] == [
        {
            "namespace": "openalex_author_id",
            "column": "author_id",
            "role": "entity_unique",
        }
    ]

    table.source_path = None
    assert openalex_source_identity_definition(table) is None


def test_repair_backfills_openalex_author_claims_from_source_definition(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _openalex_mapping(db_session, project)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Researcher",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table.id,
    )
    db_session.add(entity)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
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
            source_columns={"author_id": "https://openalex.org/A123"},
            identity_values={"author_id": "https://openalex.org/A123"},
            source_asset_kind="datatable",
            source_asset_id=table.id,
        )
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["author"],
        repair_source_identity_definitions=True,
        sync_source_defined_contracts=True,
        backfill_source_claims=True,
        sample_size=0,
    )

    db_session.refresh(mapping)
    identity_resolution = mapping.mapping_config["identity_resolution"]
    assert identity_resolution["identifier_claims"] == [
        {
            "namespace": "openalex_author_id",
            "column": "author_id",
            "role": "entity_unique",
        }
    ]
    assert payload["options"]["source_identity_definitions_repaired"] == 1
    assert payload["options"]["source_defined_contracts_synced"] == 1
    assert payload["options"]["source_defined_claims_inserted"] == 1

    row = payload["entity_types"][0]
    assert row["identifier_claim_coverage"]["openalex_author_id"]["coverage_ratio"] == 1.0
    assert row["contract"]["identifier_role_config"] == {
        "namespaces": [{"namespace": "openalex_author_id", "role": "entity_unique"}]
    }
    assert row["source_mappings"]["source_defined_mapping_count"] == 1
    assert {
        "reason": "source_mappings_missing_identity_resolution",
        "count": 1,
    } not in row["why_not_merged"]


def test_repair_rejects_incompatible_openalex_mapping(
    db_session: Session,
    project: Project,
) -> None:
    _table, mapping = _openalex_mapping(db_session, project, entity_type="person")

    result = repair_source_identity_definitions_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["person"],
    )

    db_session.refresh(mapping)
    assert result["mappings_repaired"] == 0
    assert result["mappings_incompatible"] == 1
    assert "identity_resolution" not in mapping.mapping_config


def test_repair_accepts_openalex_authorship_identity_subset(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _openalex_authorship_mapping(
        db_session,
        project,
        identity_columns=["work_id", "author_id"],
    )

    result = repair_source_identity_definitions_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["authorship"],
    )

    db_session.refresh(mapping)
    identity_resolution = mapping.mapping_config["identity_resolution"]
    assert result["mappings_repaired"] == 1
    assert result["mappings_incompatible"] == 0
    assert identity_resolution["identifier_claims"] == [
        {
            "namespace": "openalex_work_id",
            "column": "work_id",
            "role": "composite_component",
        },
        {
            "namespace": "openalex_author_id",
            "column": "author_id",
            "role": "composite_component",
        },
    ]
    assert identity_resolution["composite_from_identity_columns"] is True
    contract = ir.compile_tabular_source_identity_contract(
        mapping_config=mapping.mapping_config,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
    )
    assert contract is not None
    components = contract.composite_key_config["keys"][0]["components"]
    assert components == [
        {"kind": "source_asset_id"},
        {"kind": "identifier", "namespace": "openalex_work_id"},
        {"kind": "identifier", "namespace": "openalex_author_id"},
    ]


def test_repair_backfills_openalex_unresolved_target_policy(
    db_session: Session,
    project: Project,
) -> None:
    _table, mapping = _openalex_authorship_mapping(
        db_session,
        project,
        identity_columns=["work_id", "author_id"],
        relationship_mappings=[
            {
                "relationship_type": "authorship_author",
                "source_columns": ["author_id"],
                "target_datatable_id": str(uuid.uuid4()),
                "target_identity_columns": ["author_id"],
                "target_entity_type": "author",
            }
        ],
    )

    result = repair_source_identity_definitions_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["authorship"],
    )

    db_session.refresh(mapping)
    relationship = mapping.mapping_config["relationship_mappings"][0]
    assert result["mappings_repaired"] == 1
    assert relationship["unresolved_target_policy"] == {
        "mode": "scoped_entity",
        "key": "openalex_authorship_missing_author_id",
        "entity_type": "author",
        "identity_columns": ["work_id", "author_name", "author_position"],
        "name_column": "author_name",
        "property_mappings": [
            {
                "property": "author_position",
                "column": "author_position",
                "type": "string",
            },
            {
                "property": "source_work_id",
                "column": "work_id",
                "type": "string",
            },
        ],
    }
    assert result["repairs"][0]["relationship_policies"] == [
        {"relationship_type": "authorship_author", "policy": "unresolved_target_policy"}
    ]
    assert mapping.mapping_config["property_provenance_mode"] == "row"
    assert mapping.mapping_config["profile_consolidation_mode"] == "deferred"
    assert result["repairs"][0]["materialization_defaults"] == [
        "profile_consolidation_mode",
        "property_provenance_mode",
    ]


def test_repair_accepts_openalex_authorship_metadata_disambiguator(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _openalex_authorship_mapping(
        db_session,
        project,
        identity_columns=["work_id", "author_id", "institution_id", "__row_id"],
    )

    result = repair_source_identity_definitions_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["authorship"],
    )

    db_session.refresh(mapping)
    assert result["mappings_repaired"] == 1
    contract = ir.compile_tabular_source_identity_contract(
        mapping_config=mapping.mapping_config,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
    )
    assert contract is not None
    components = contract.composite_key_config["keys"][0]["components"]
    assert components[-1] == {
        "kind": "property",
        "path": ["_tabular", "identity", "__row_id"],
    }


def test_repair_counts_generic_contract_mapping_as_source_defined(
    db_session: Session,
    project: Project,
) -> None:
    _table, mapping = _generic_mapping(
        db_session,
        project,
        entity_type="clinical_condition",
        identity_columns=["condition"],
    )

    result = repair_source_identity_definitions_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["clinical_condition"],
    )

    db_session.refresh(mapping)
    assert _repair_counts(result) == (0, 1, 0, 0)
    assert result["skips"] == []
    assert "identity_resolution" not in mapping.mapping_config


def test_repair_reports_invalid_generic_contract_mapping(
    db_session: Session,
    project: Project,
) -> None:
    _table, mapping = _generic_mapping(
        db_session,
        project,
        entity_type="coauthorship_edge",
        identity_columns=["source_author_id"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_author_id",
                    "column": "source_author_id",
                    "role": "entity_unique",
                }
            ]
        },
    )

    result = repair_source_identity_definitions_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["coauthorship_edge"],
    )

    db_session.refresh(mapping)
    assert _repair_counts(result) == (0, 0, 0, 1)
    assert result["skips"][0]["mapping_id"] == str(mapping.id)
    assert "row/fact entity type" in result["skips"][0]["reason"]


def _openalex_mapping(
    session: Session,
    project: Project,
    *,
    entity_type: str = "author",
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="OpenAlex Authors",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "author_id", "type": "TEXT"},
            {"name": "display_name", "type": "TEXT"},
        ],
        row_count=0,
        source_path=f"openalex://{uuid.uuid4()}/authors",
        source_filename="openalex_authors.csv",
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="OpenAlex Authors",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": entity_type,
            "identity_columns": ["author_id"],
            "name_column": "display_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
        },
    )
    session.add(mapping)
    session.commit()
    return table, mapping


def _generic_mapping(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    identity_columns: list[str],
    identity_resolution: dict | None = None,
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"{entity_type} generic table",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": column, "type": "TEXT"} for column in identity_columns],
        row_count=0,
        source_path=f"generic://{uuid.uuid4()}/{entity_type}",
        source_filename=f"{entity_type}.csv",
    )
    session.add(table)
    session.flush()
    mapping_config = {
        "entity_type": entity_type,
        "identity_columns": identity_columns,
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "aggregation": "row_per_entity",
    }
    if identity_resolution is not None:
        mapping_config["identity_resolution"] = identity_resolution
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{entity_type} generic mapping",
        schema_fingerprint="test-schema",
        mapping_config=mapping_config,
    )
    session.add(mapping)
    session.commit()
    return table, mapping


def _repair_counts(result: dict) -> tuple[int, int, int, int]:
    return (
        result["mappings_repaired"],
        result["mappings_already_source_defined"],
        result["mappings_without_source_definition"],
        result["mappings_invalid"],
    )


def _openalex_authorship_mapping(
    session: Session,
    project: Project,
    *,
    identity_columns: list[str],
    relationship_mappings: list[dict] | None = None,
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="OpenAlex Authorships",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "work_id", "type": "TEXT"},
            {"name": "author_id", "type": "TEXT"},
            {"name": "institution_id", "type": "TEXT"},
            {"name": "author_name", "type": "TEXT"},
            {"name": "author_position", "type": "TEXT"},
            {"name": "__row_id", "type": "TEXT"},
        ],
        row_count=0,
        source_path=f"openalex://{uuid.uuid4()}/authorships",
        source_filename="openalex_authorships.csv",
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="OpenAlex Authorships",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "authorship",
            "identity_columns": identity_columns,
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": relationship_mappings or [],
            "aggregation": "row_per_entity",
        },
    )
    session.add(mapping)
    session.commit()
    return table, mapping
