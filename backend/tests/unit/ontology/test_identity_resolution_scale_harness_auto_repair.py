import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.scripts.ontology.ontology_resolution_scale_harness import collect_resolution_scale_harness


def test_scale_harness_auto_repairs_safe_source_composite_key(
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Derived Records",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "record_id", "type": "TEXT"},
            {"name": "evidence_value", "type": "TEXT"},
            {"name": "source_record_id", "type": "TEXT"},
        ],
        row_count=2,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Derived Records",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "derived_test_record",
            "identity_columns": ["record_id"],
            "property_mappings": [
                {"property": "evidence_value", "column": "evidence_value", "type": "string"},
                {"property": "source_record_id", "column": "source_record_id", "type": "string"},
            ],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": {"composite_from_identity_columns": True},
        },
    )
    db_session.add(mapping)
    db_session.flush()
    db_session.add_all(
        [
            _entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                suffix="left",
            ),
            _entity(
                project,
                table_id=table.id,
                mapping_id=mapping.id,
                suffix="right",
            ),
        ]
    )
    db_session.commit()

    payload = collect_resolution_scale_harness(
        db_session,
        project_id=project.id,
        entity_types=["derived_test_record"],
        auto_repair_source_composite_keys=True,
    )

    row = payload["entity_types"][0]
    assert payload["gate_status"] == "pass"
    assert row["source_composite_key_auto_repair"]["repairs"][0]["added_property_paths"] == [
        ["source_record_id"]
    ]
    assert row["source_composite_key_auto_repair"]["initial_activation_gate"]["blocked"] is True
    assert row["run"]["activation_gate"]["status"] == "pass"
    assert row["run"]["counts"]["candidate_pairs_considered"] == 0

    db_session.refresh(mapping)
    assert "composite_keys" not in mapping.mapping_config["identity_resolution"]


def _entity(
    project: Project,
    *,
    table_id: uuid.UUID,
    mapping_id: uuid.UUID,
    suffix: str,
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="derived_test_record",
        canonical_name=f"Record {suffix}",
        aliases=[],
        properties={
            "_tabular": {
                "mapping_id": str(mapping_id),
                "identity": {"record_id": "shared"},
            },
            "evidence_value": f"value-{suffix}",
            "source_record_id": f"record-{suffix}",
        },
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table_id,
    )
