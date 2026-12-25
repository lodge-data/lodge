from __future__ import annotations

import uuid

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.auditing.relationship_identity_metrics as rel_metrics  # noqa: E501
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)


def test_accuracy_audit_reports_relationship_source_missing_target_ids(
    db_session: Session,
    project: Project,
) -> None:
    institution_table, institution_mapping = _mapping(
        db_session,
        project,
        entity_type="institution",
        identity_columns=["institution_id"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_institution_id",
                    "column": "institution_id",
                    "role": "entity_unique",
                }
            ],
        },
    )
    authorship_table, authorship_mapping = _mapping(
        db_session,
        project,
        entity_type="authorship",
        identity_columns=["work_id"],
        identity_resolution={},
        property_mappings=[{"column": "institution_name"}],
        relationship_mappings=[
            {
                "relationship_type": "authorship_institution",
                "source_columns": ["institution_id"],
                "target_mapping_id": str(institution_mapping.id),
                "target_entity_type": "institution",
                "target_identity_columns": ["institution_id"],
            }
        ],
    )
    institution = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Westlake University",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=institution_table.id,
    )
    authorship = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="authorship",
        canonical_name="W2",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=authorship_table.id,
    )
    db_session.add_all([institution, authorship])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=authorship.id,
        to_entity_id=institution.id,
        relationship_type="authorship_institution",
        properties={},
    )
    db_session.add(relationship)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=authorship_table.id,
        mapping_id=authorship_mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    db_session.add_all(
        [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=authorship_table.id,
                mapping_id=authorship_mapping.id,
                materialization_run_id=run.id,
                entity_id=authorship.id,
                row_key="row-1",
                identity_values={"work_id": "W1"},
                source_columns={"institution_name": "Westlake University"},
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=authorship_table.id,
                mapping_id=authorship_mapping.id,
                materialization_run_id=run.id,
                entity_id=authorship.id,
                row_key="row-2",
                identity_values={"work_id": "W2"},
                source_columns={"institution_name": "OpenAI University"},
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=authorship_table.id,
                mapping_id=authorship_mapping.id,
                materialization_run_id=run.id,
                relationship_id=relationship.id,
                row_key="row-2",
                relationship_key="rel-row-2",
                identity_values={"institution_id": "I123"},
                source_columns={"institution_id": "I123"},
            ),
        ]
    )
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=institution_mapping,
        tenant_id=project.tenant_id,
    )
    contract.enabled = True
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["institution"],
        sample_size=3,
    )

    row = payload["entity_types"][0]
    coverage = row["relationship_identifier_coverage"]
    assert coverage["rows_with_target_name"] == 2
    assert coverage["rows_missing_target_id_with_name"] == 1
    assert coverage["rows_with_target_id"] == 1
    assert coverage["rows_resolved_by_relationship_contribution"] == 1
    assert coverage["sources"][0]["rows_with_target_id"] == 1
    assert coverage["sources"][0]["rows_resolved_by_relationship_contribution"] == 1
    assert coverage["sources"][0]["target_namespace_name"] == "openalex_institution_id"
    assert coverage["sources"][0]["missing_identifier_samples"] == [
        {
            "row_key": "row-1",
            "target_name": "Westlake University",
            "identity_values": {"work_id": "W1"},
        }
    ]
    assert {
        "reason": "relationship_source_missing_target_identifiers",
        "count": 1,
        "unit": "source_rows",
    } in row["why_not_merged"]
    assert payload["summary"]["types_with_relationship_identifier_gaps"] == 1


def test_accuracy_audit_credits_scoped_unresolved_relationship_targets(
    db_session: Session,
    project: Project,
) -> None:
    author_table, author_mapping = _mapping(
        db_session,
        project,
        entity_type="author",
        identity_columns=["author_id"],
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_author_id",
                    "column": "author_id",
                    "role": "entity_unique",
                }
            ],
        },
    )
    authorship_table, authorship_mapping = _mapping(
        db_session,
        project,
        entity_type="authorship",
        identity_columns=["work_id"],
        identity_resolution={},
        property_mappings=[{"column": "author_name"}],
        relationship_mappings=[
            {
                "relationship_type": "authorship_author",
                "source_columns": ["author_id"],
                "target_mapping_id": str(author_mapping.id),
                "target_entity_type": "author",
                "target_identity_columns": ["author_id"],
            }
        ],
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={"_tabular": {"unresolved_target": True}},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=author_table.id,
    )
    authorship = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="authorship",
        canonical_name="W1",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=authorship_table.id,
    )
    db_session.add_all([author, authorship])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=authorship.id,
        to_entity_id=author.id,
        relationship_type="authorship_author",
        properties={},
    )
    db_session.add(relationship)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=authorship_table.id,
        mapping_id=authorship_mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
    db_session.add(run)
    db_session.flush()
    db_session.add_all(
        [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=authorship_table.id,
                mapping_id=authorship_mapping.id,
                materialization_run_id=run.id,
                entity_id=authorship.id,
                row_key="row-1",
                identity_values={"work_id": "W1"},
                source_columns={"author_name": "Ada Lovelace"},
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=authorship_table.id,
                mapping_id=authorship_mapping.id,
                materialization_run_id=run.id,
                entity_id=author.id,
                row_key="fallback-row-1",
                identity_values={
                    "work_id": "W1",
                    "author_name": "Ada Lovelace",
                    "author_position": "first",
                },
                source_columns={"author_name": "Ada Lovelace"},
            ),
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=authorship_table.id,
                mapping_id=authorship_mapping.id,
                materialization_run_id=run.id,
                relationship_id=relationship.id,
                row_key="row-1",
                relationship_key="rel-row-1",
                identity_values={"author_id": ""},
                source_columns={"author_id": ""},
            ),
        ]
    )
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=author_mapping,
        tenant_id=project.tenant_id,
    )
    contract.enabled = True
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["author"],
        sample_size=3,
    )

    row = payload["entity_types"][0]
    coverage = row["relationship_identifier_coverage"]
    assert coverage["rows_with_target_name"] == 1
    assert coverage["rows_missing_target_id_with_name"] == 0
    assert coverage["rows_with_target_id"] == 0
    assert coverage["rows_resolved_by_relationship_contribution"] == 1
    assert coverage["rows_resolved_by_scoped_unresolved_target"] == 1
    assert coverage["sources"][0]["missing_identifier_samples"] == []
    assert payload["summary"]["types_with_relationship_identifier_gaps"] == 0


def test_relationship_identifier_coverage_skips_samples_when_summary_is_clean() -> None:
    class FakeSummaryResult:
        def one(self) -> object:
            class Row:
                total_rows = 2
                rows_with_target_id = 2
                rows_resolved_by_relationship_contribution = 2
                rows_resolved_by_scoped_unresolved_target = 0
                rows_with_target_name = 2
                rows_missing_target_id_with_name = 0

            return Row()

    class FakeSession:
        def __init__(self) -> None:
            self.execute_calls = 0
            self.statements: list[str] = []

        def execute(self, statement: object, params: object | None = None) -> object:
            self.execute_calls += 1
            self.statements.append(str(statement))
            if self.execute_calls > 1:
                raise AssertionError("clean coverage should not fetch sample rows")
            return FakeSummaryResult()

    session = FakeSession()
    spec = rel_metrics.RelationshipIdentifierSpec(
        mapping_id=uuid.uuid4(),
        datatable_id=uuid.uuid4(),
        datatable_name="authorship source",
        source_entity_type="authorship",
        relationship_type="authorship_author",
        target_entity_type="author",
        target_namespace_name="openalex_author_id",
        target_id_column="author_id",
        target_name_column="author_name",
    )

    payload = rel_metrics._source_coverage(  # type: ignore[arg-type]
        session,
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        spec=spec,
        sample_size=5,
    )

    assert session.execute_calls == 1
    assert "LEFT JOIN identity_relationship_rows_stage" in session.statements[0]
    assert payload["rows_missing_target_id_with_name"] == 0
    assert payload["missing_identifier_samples"] == []


def _mapping(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    identity_columns: list[str],
    identity_resolution: dict,
    property_mappings: list[dict] | None = None,
    relationship_mappings: list[dict] | None = None,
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
            "property_mappings": property_mappings or [],
            "relationship_mappings": relationship_mappings or [],
            "aggregation": "row_per_entity",
            "identity_resolution": identity_resolution,
        },
    )
    session.add_all([table, mapping])
    session.commit()
    session.refresh(table)
    session.refresh(mapping)
    return table, mapping
