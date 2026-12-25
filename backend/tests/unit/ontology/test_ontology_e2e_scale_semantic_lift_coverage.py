import uuid

from sqlmodel import Session

from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.e2e_scale.gates.semantic_lift_coverage import (
    semantic_fact_lift_output_coverage,
    semantic_fact_lift_output_failure_samples,
    semantic_fact_lift_output_failures,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    semantic_fact_lift_projector_id,
)


def test_semantic_lift_output_coverage_flags_configured_lift_without_outputs(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _mapping(db_session, project)
    db_session.add(_run(project, mapping, row_count=42))
    db_session.commit()

    coverage = semantic_fact_lift_output_coverage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    samples = semantic_fact_lift_output_failure_samples(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        limit=5,
    )

    assert coverage == {
        "configured_lifts": 1,
        "configured_lifts_with_materialized_rows": 1,
        "latest_materialized_rows": 42,
        "semantic_lift_contributions": 0,
        "semantic_lift_edges": 0,
        "configured_lifts_without_outputs": 1,
        "missing_output_latest_materialized_rows": 42,
        "by_lift": [
            {
                "mapping_id": str(mapping.id),
                "mapping_name": "authorship mapping",
                "fact_entity_type": "authorship",
                "semantic_lift_key": "authored_publication",
                "relationship_types": ["authored"],
                "latest_materialized_rows": 42,
                "semantic_lift_contributions": 0,
                "semantic_lift_edges": 0,
            }
        ],
    }
    assert samples == coverage["by_lift"]
    assert semantic_fact_lift_output_failures(coverage) == [
        "source-defined semantic fact lifts have "
        "1 configured lift(s) with materialized source rows and no outputs "
        "across 42 latest materialized row(s)"
    ]


def test_semantic_lift_output_coverage_accepts_active_outputs(
    db_session: Session,
    project: Project,
) -> None:
    mapping = _mapping(db_session, project)
    db_session.add(_run(project, mapping, row_count=42))
    db_session.flush()
    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=mapping.datatable_id,
            contribution_key="semantic-1",
            relationship_type="authored",
            source_locator={"row_key": "row-1"},
            evidence_locator={"row_key": "row-1"},
            status="active",
            projector_id=semantic_fact_lift_projector_id(
                mapping.id,
                "authored_publication",
            ),
            write_scope=semantic_fact_lift_projector_id(
                mapping.id,
                "authored_publication",
            ),
        )
    )
    db_session.commit()

    coverage = semantic_fact_lift_output_coverage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    assert coverage["configured_lifts"] == 1
    assert coverage["semantic_lift_contributions"] == 1
    assert coverage["configured_lifts_without_outputs"] == 0
    assert coverage["missing_output_latest_materialized_rows"] == 0
    assert semantic_fact_lift_output_failures(coverage) == []


def _mapping(session: Session, project: Project) -> TabularOntologyMapping:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="authorships",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=42,
        source_filename="authorships.csv",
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
            "identity_columns": ["work_id", "author_id"],
            "name_column": "author_name",
            "relationship_mappings": [],
            "semantic_fact_lifts": [
                {
                    "key": "authored_publication",
                    "endpoint_roles": {
                        "author": {"relationship_type": "authorship_author"},
                        "publication": {
                            "relationship_type": "authorship_publication"
                        },
                    },
                    "relationships": [
                        {
                            "relationship_type": "authored",
                            "from_role": "author",
                            "to_role": "publication",
                        }
                    ],
                }
            ],
        },
    )
    session.add_all([table, mapping])
    session.commit()
    return mapping


def _run(
    project: Project,
    mapping: TabularOntologyMapping,
    *,
    row_count: int,
) -> TabularOntologyMaterializationRun:
    return TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=mapping.datatable_id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
        row_count=row_count,
    )
