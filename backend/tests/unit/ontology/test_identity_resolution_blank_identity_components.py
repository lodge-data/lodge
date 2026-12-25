import uuid

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_metrics import (
    composite_key_coverage_stats,
)


def _authorship_mapping(
    session: Session,
    project: Project,
) -> tuple[DataTable, TabularOntologyMapping]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="authorship source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "work_id", "type": "TEXT"},
            {"name": "author_id", "type": "TEXT"},
            {"name": "institution_id", "type": "TEXT"},
        ],
        row_count=0,
        source_filename="authorship.csv",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="authorship mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "authorship",
            "identity_columns": ["work_id", "author_id", "institution_id"],
            "allow_blank_identity_values": True,
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": _authorship_identity_resolution(),
        },
    )
    session.add_all([table, mapping])
    session.commit()
    session.refresh(table)
    session.refresh(mapping)
    return table, mapping


def _authorship_identity_resolution() -> dict:
    return {
        "identifier_claims": [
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
            {
                "namespace": "openalex_institution_id",
                "column": "institution_id",
                "role": "composite_component",
            },
        ],
        "composite_from_identity_columns": True,
    }


def test_blank_tolerant_identity_uses_properties_for_composite_components() -> None:
    compiled = ir.compile_tabular_source_identity_contract(
        mapping_config={
            "entity_type": "authorship",
            "identity_columns": ["work_id", "author_id", "institution_id"],
            "allow_blank_identity_values": True,
            "property_mappings": [],
            "identity_resolution": _authorship_identity_resolution(),
        }
    )

    assert compiled is not None
    assert compiled.identifier_role_config == {
        "namespaces": [
            {"namespace": "openalex_author_id", "role": "composite_component"},
            {"namespace": "openalex_institution_id", "role": "composite_component"},
            {"namespace": "openalex_work_id", "role": "composite_component"},
        ]
    }
    assert compiled.composite_key_config["keys"][0]["components"] == [
        {"kind": "source_asset_id"},
        {"kind": "property", "path": ["_tabular", "identity", "work_id"], "allow_blank": True},
        {
            "kind": "property",
            "path": ["_tabular", "identity", "author_id"],
            "allow_blank": True,
        },
        {
            "kind": "property",
            "path": ["_tabular", "identity", "institution_id"],
            "allow_blank": True,
        },
    ]


def test_blank_tolerant_composite_key_counts_blank_values_as_complete(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _authorship_mapping(db_session, project)
    db_session.add_all(
        [
            _authorship_entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                name="blank author first",
                identity={"work_id": "W1", "author_id": "", "institution_id": "I1"},
            ),
            _authorship_entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                name="blank institution second",
                identity={"work_id": "W2", "author_id": "A2", "institution_id": ""},
            ),
            _authorship_entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                name="null institution third",
                identity={"work_id": "W3", "author_id": "A3", "institution_id": None},
            ),
        ]
    )
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    assert contract is not None
    stats = composite_key_coverage_stats(
        db_session,
        project=project,
        entity_type="authorship",
        contract=contract,
        entity_count=3,
    )
    key_stats = next(iter(stats.values()))
    assert key_stats["entities_in_scope"] == 3
    assert key_stats["entities_with_complete_key"] == 3
    assert key_stats["duplicate_blocks"] == 0


def _authorship_entity(
    project: Project,
    *,
    table_id: uuid.UUID,
    mapping_id: uuid.UUID,
    name: str,
    identity: dict[str, str | None],
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="authorship",
        canonical_name=name,
        aliases=[],
        properties={"_tabular": {"mapping_id": str(mapping_id), "identity": identity}},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table_id,
    )
