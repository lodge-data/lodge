"""Property audit telemetry cannot lock out its own progress transaction."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.materialization import batching
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.integration.tabular.test_materialization_preparation_progress_lock import (
    committed_project as committed_project,
)
from backend.tests.unit.ontology.identity_resolution_source_contract_helpers import source_mapping


@pytest.mark.parametrize("rollback", [False, True])
def test_property_writes_leave_run_unlocked_until_checkpoint(
    engine, committed_project, monkeypatch, rollback,
):
    db_session, project = committed_project
    table, mapping = source_mapping(
        db_session, project, entity_type="publication", identity_columns=["doi"]
    )
    entity = Entity(
        tenant_id=project.tenant_id, project_id=project.id,
        entity_type="publication", canonical_name="Publication",
    )
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id, project_id=project.id, mapping_id=mapping.id,
        datatable_id=table.id, schema_fingerprint="test", status="running",
        lease_token=uuid.uuid4(), execution_options={"large_run_policy": {"telemetry": {}}},
    )
    projection = OntologyProjectionRun(
        tenant_id=project.tenant_id, project_id=project.id,
        source_asset_kind="datatable", source_asset_id=table.id,
        projector_id="test-property", write_scope="test-property",
    )
    db_session.add_all([entity, run, projection])
    db_session.flush()
    relation = EntityRelationship(
        tenant_id=project.tenant_id, project_id=project.id,
        from_entity_id=entity.id, to_entity_id=entity.id, relationship_type="references",
    )
    contribution = EntityTabularContribution(
        tenant_id=project.tenant_id, project_id=project.id, mapping_id=mapping.id,
        datatable_id=table.id, materialization_run_id=run.id,
        entity_id=entity.id, row_key="doi-1", source_columns={"doi": "doi-1"},
        identity_values={"doi": "doi-1"},
    )
    db_session.add_all([relation, contribution])
    db_session.commit()
    envelope = ProjectionEnvelope(
        run_id=projection.id, project_id=project.id, tenant_id=project.tenant_id,
        source=AssetSelection(asset_kind=AssetKind.DATATABLE, asset_id=table.id),
        projector_id=projection.projector_id, write_scope=projection.write_scope,
    )
    run_id, token = run.id, run.lease_token
    observed = []

    def report(stage, completed, total):
        if stage != "writing_property_provenance":
            return
        # Independent progress connection must be able to update this run even
        # after relationship provenance's real ORM profile UPDATE autoflushes.
        with Session(engine) as side:
            side.execute(text("SET LOCAL lock_timeout = '100ms'"))
            updated = side.execute(text(
                "UPDATE tabular_ontology_materialization_runs "
                "SET active_stage_heartbeat_at = clock_timestamp() "
                "WHERE id = :id AND lease_token = :token"
            ), {"id": run_id, "token": token})
            assert updated.rowcount == 1
            side.commit()
        observed.append(completed)

    def checkpoint():
        if rollback:
            raise RuntimeError("checkpoint failure")
        db_session.commit()

    monkeypatch.setattr(batching, "persist_materialized_row_inserts", lambda *a, **k: {})
    writer = batching.MaterializedRowBatchWriter(
        session=db_session, mapping=mapping, datatable=table, run=run,
        validation=SimpleNamespace(
            aggregation="row_per_entity", property_provenance_mode="property",
            identity_columns=["doi"], property_mappings=[], name_column=None,
            name_template=None, name_template_tokens=[],
        ),
        tenant_id=project.tenant_id, actor_id=None, projection_envelope=envelope,
        relationship_projection_envelope=envelope, property_provenance_emitter={},
        stage_timings_sec={}, rows_total=1, set_based_property_provenance=True,
        progress_callback=report, phase_checkpoint=checkpoint,
    )
    rows = MaterializedRows(
        row_count=1, pending_tabular_contribution_values=[{"id": contribution.id}],
        pending_relationship_property_provenance=[(
            contribution, relation, entity.id, "references", ["doi"], "doi-1", {"doi": "doi-1"},
        )],
    )
    if rollback:
        with pytest.raises(RuntimeError, match="checkpoint failure"):
            writer.drain(rows)
        db_session.rollback()
    else:
        writer.drain(rows)
    assert observed == [0, 1]
    db_session.expire_all()
    persisted = db_session.get(TabularOntologyMaterializationRun, run_id)
    counts = db_session.execute(text(
        "SELECT target_kind, count(*) FROM ontology_property_provenance "
        "WHERE materialization_run_id = :id GROUP BY target_kind"
    ), {"id": run_id}).all()
    if rollback:
        assert persisted.execution_options["large_run_policy"]["telemetry"] == {}
        assert counts == []
    else:
        assert dict(counts) == {"entity_property": 2, "relationship_property": 1}
        assert persisted.execution_options["large_run_policy"]["telemetry"] == {
            "property_provenance_rows": 2, "property_provenance_inserted": 2,
            "property_provenance_updated": 0, "property_provenance_reused": 0,
            "property_provenance_deleted": 0,
        }
