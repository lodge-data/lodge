"""A daily pipeline survives the input changes its own steps and schedules cause.

A compaction lands seconds after every fragmenting sync, target mappings
materialize in earlier steps, and an upstream source adds a column. None of
these may fail the pipeline.
"""

from __future__ import annotations

import uuid

import pytest

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.managed_pipelines.ontology.readiness import (
    advance_mapping_request,
    mapping_request,
    prepare_table_requests,
)
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.tests.unit.tabular.test_materialization_relationship_semantics import _add_relationship
from backend.tests.unit.ontology.test_pipeline_ontology_readiness import (
    _pipeline,
    _ready_mapping,
    _source_mapping,
)


def _commit_on(session, project, table, *, parent_id, compaction=False):
    tx = DataTableTransaction(
        tenant_id=project.tenant_id,
        datatable_id=table.id,
        parent_transaction_id=parent_id,
        transaction_type="snapshot" if compaction else "append",
        parquet_object_key=f"readiness/{uuid.uuid4()}.parquet",
        idempotency_key=f"compact:{uuid.uuid4()}" if compaction else str(uuid.uuid4()),
        message="compaction" if compaction else "sync",
        committed_at=utcnow(),
    )
    session.add(tx)
    session.flush()
    table.live_transaction_id = tx.id
    session.add(table)
    session.flush()
    return tx


def _plan(session, project, table, mapping):
    run = _pipeline(session, project)
    planned = mapping_request(
        session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
    )
    return run, planned


def _complete(session, child_id, **values):
    child = session.get(TabularOntologyMaterializationRun, uuid.UUID(child_id))
    for key, value in {"status": "completed", "completed_at": utcnow(), **values}.items():
        setattr(child, key, value)
    session.add(child)
    session.flush()
    return child


def test_compaction_after_the_sync_keeps_the_waiting_request_alive(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    run, planned = _plan(db_session, project, table, mapping)
    pending = advance_mapping_request(db_session, run=run, evidence=planned)
    _commit_on(db_session, project, table, parent_id=table.live_transaction_id, compaction=True)

    waiting = advance_mapping_request(db_session, run=run, evidence=pending)
    _complete(db_session, pending["asset_id"])
    done = advance_mapping_request(db_session, run=run, evidence=waiting)

    assert waiting["status"] == "running" and waiting["asset_id"] == pending["asset_id"]
    assert done["status"] == "completed"


def test_a_later_sync_still_satisfies_the_request_with_newer_data(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    run, planned = _plan(db_session, project, table, mapping)
    compacted = _commit_on(
        db_session, project, table, parent_id=table.live_transaction_id, compaction=True
    )
    later = _commit_on(db_session, project, table, parent_id=compacted.id)

    pending = advance_mapping_request(db_session, run=run, evidence=planned)

    child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(pending["asset_id"]))
    assert pending["status"] == "running"
    assert child.source_transaction_id == later.id


def test_source_on_another_line_of_history_fails_the_frozen_request(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    run, planned = _plan(db_session, project, table, mapping)
    _commit_on(db_session, project, table, parent_id=None)

    result = advance_mapping_request(db_session, run=run, evidence=planned)

    assert result["status"] == "failed" and "changed" in result["reason"]


def test_child_of_an_older_commit_cannot_certify_the_request(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    older_commit = table.live_transaction_id
    older = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=older_commit,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        completed_at=utcnow(),
    )
    db_session.add(older)
    db_session.flush()
    _commit_on(db_session, project, table, parent_id=older_commit)
    run, planned = _plan(db_session, project, table, mapping)
    planned["asset_id"] = str(older.id)

    result = advance_mapping_request(db_session, run=run, evidence=planned)

    assert result["status"] == "running" and result["asset_id"] != str(older.id)


def test_target_materializing_mid_pipeline_rebases_instead_of_failing(db_session, project):
    table, mapping = _source_mapping(db_session, project)
    _add_relationship(db_session, project, mapping)
    run, planned = _plan(db_session, project, table, mapping)
    pending = advance_mapping_request(db_session, run=run, evidence=planned)
    target_id = uuid.UUID(mapping.mapping_config["relationship_mappings"][0]["target_mapping_id"])
    target_run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=db_session.get(
            TabularOntologyMaterializationRun,
            uuid.UUID(pending["asset_id"]),
        ).datatable_id,
        mapping_id=target_id,
        schema_fingerprint="fixture",
        status="running",
    )
    db_session.add(target_run)
    db_session.flush()
    current = relationship_dependency_fingerprint(db_session, mapping=mapping)

    rebased = advance_mapping_request(db_session, run=run, evidence=pending)
    child = _complete(
        db_session,
        pending["asset_id"],
        execution_options={
            **db_session.get(
                TabularOntologyMaterializationRun, uuid.UUID(pending["asset_id"])
            ).execution_options,
            "relationship_dependency_fingerprint": current,
        },
    )
    done = advance_mapping_request(db_session, run=run, evidence=rebased)

    assert rebased["status"] == "running"
    assert rebased["requested_options"]["relationship_dependency_fingerprint"] == current
    assert done["status"] == "completed" and done["asset_id"] == str(child.id)


def _drift_schema(session, project, table, mapping, columns):
    """Register the mapping's entity type, then change the table's columns."""
    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition

    mapping.mapping_config = {**mapping.mapping_config, "allow_no_property_mappings": True}
    session.add(mapping)
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="basketball_team",
            display_name="Basketball Team",
            properties=[],
        )
    )
    table.columns = columns
    session.add(table)
    session.flush()
    return schema_fingerprint(table)


def test_added_upstream_column_keeps_the_approved_mapping_valid(db_session, project):
    table, mapping = _ready_mapping(db_session, project)
    current = _drift_schema(
        db_session,
        project,
        table,
        mapping,
        [*table.columns, {"name": "startinglineups", "type": "DOUBLE PRECISION"}],
    )
    run = _pipeline(db_session, project)

    requests = prepare_table_requests(db_session, run=run, table=table, node_key="publish")

    assert mapping.schema_fingerprint == current
    assert mapping.mapping_config["schema_fingerprint"] == current
    assert requests[0]["schema_fingerprint"] == current
    assert requests[0]["schema_repin"]["mode"] == "compatible_columns"


def test_removed_mapped_column_still_blocks_for_a_person(db_session, project):
    from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

    table, mapping = _ready_mapping(db_session, project)
    pinned = mapping.schema_fingerprint
    _drift_schema(db_session, project, table, mapping, [{"name": "team_name", "type": "TEXT"}])
    run = _pipeline(db_session, project)

    with pytest.raises(ManagedPipelineValidationError, match="older table schema"):
        prepare_table_requests(db_session, run=run, table=table, node_key="publish")
    assert mapping.schema_fingerprint == pinned
