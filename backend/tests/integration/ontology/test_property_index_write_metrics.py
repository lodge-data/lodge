"""Real PostgreSQL write attribution without extra queries or value payloads."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

import backend.workers.runtime as runtime
import backend.workers.tabular_property_index as worker
from backend.core.runtime import Claimed, claim_run
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.property_values.bulk_writes import (
    _VALUE_COLUMNS,
    upsert_property_values,
)
from backend.modules.ontology.property_values.entity_bulk import (
    sync_existing_entity_property_values,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PROPERTY_INDEX_RUN_KIND,
    schedule_property_index_run,
)
from backend.modules.ontology.tabular_mapping.property_index_telemetry import PropertyIndexTelemetry
from backend.tests.unit.tabular.test_tabular_property_index_runs import (
    _PROPS,
    _definitions,
    _graph_run,
    _Lease,
)

pytestmark = pytest.mark.integration


def test_existing_write_noop_delete_and_committed_counts(
    db_session: Session, project: Project
) -> None:
    _definitions(db_session, project)
    _, entities = _graph_run(
        db_session, project, entity_count=1, existing_count=1, properties=_PROPS
    )
    entity = entities[0]
    telemetry = PropertyIndexTelemetry()
    try:

        def sync() -> int:
            with telemetry.property_writes.capture():
                changed = sync_existing_entity_property_values(
                    db_session,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    entity_ids=[entity.id],
                )
            db_session.commit()
            telemetry.property_writes.committed()
            return changed

        assert sync() == 3
        first = telemetry.payload()["property_operations"]
        assert (
            first["insert_parsed"]["statement_rows"]
            == first["insert_parsed"]["committed_rows"]
            == 3
        )
        assert first["insert_parsed"]["db_calls"] == 2  # SAVEPOINT plus COPY.
        assert first["insert_parsed"]["db_seconds"] > 0
        assert "upsert" not in first
        before = db_session.execute(
            text(
                "SELECT id,ctid::text FROM ontology_property_values WHERE entity_id=:id ORDER BY id"
            ),
            {"id": entity.id},
        ).all()
        assert sync() == 0
        assert telemetry.payload()["property_operations"]["insert_parsed"] == first["insert_parsed"]
        assert (
            db_session.execute(
                text(
                    "SELECT id,ctid::text FROM ontology_property_values "
                    "WHERE entity_id=:id ORDER BY id"
                ),
                {"id": entity.id},
            ).all()
            == before
        )
        entity.properties = {"label": "new private value", "score": "12.5"}
        db_session.add(entity)
        db_session.commit()
        assert sync() == 2
        operations = telemetry.payload()["property_operations"]
        assert operations["upsert"]["committed_rows"] == 1
        assert operations["delete"]["statement_rows"] == operations["delete"]["committed_rows"] == 1
        assert "private" not in json.dumps(operations)
        restored = PropertyIndexTelemetry()
        try:
            restored.load(telemetry.payload())
            restored.load(telemetry.payload())
            assert restored.payload()["property_operations"] == operations
        finally:
            restored.close()
    finally:
        telemetry.close()


def test_worker_persists_new_and_existing_statement_counts(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _definitions(db_session, project)
    graph, _ = _graph_run(db_session, project, entity_count=2, existing_count=1, properties=_PROPS)
    run = schedule_property_index_run(db_session, materialization_run=graph)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(worker, "progress_session", session_factory)
    worker.execute_property_index_run(run_id=run.id, lease=_Lease(), lease_token=claim.lease_token)  # type: ignore[arg-type]
    db_session.expire_all()
    completed = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert completed is not None and completed.status == "completed"
    ops = completed.telemetry["property_operations"]
    assert ops["insert_text"]["committed_rows"] == 1
    assert ops["insert_number"]["committed_rows"] == 1
    assert ops["insert_parsed"]["committed_rows"] == 4
    assert "upsert" not in ops
    assert all(value.get("failed_calls", 0) == 0 for value in ops.values())


def test_copy_failure_and_rollback_never_certify_committed_rows(
    db_session: Session, project: Project
) -> None:
    _, entities = _graph_run(db_session, project, entity_count=1)
    value = OntologyPropertyValue(
        tenant_id=project.tenant_id,
        project_id=project.id,
        target_kind="entity",
        entity_id=entities[0].id,
        property_name="score",
        value_type="number",
        raw_text="private",
        value_text="private",
        value_number=1.0,
        parse_status="parsed",
    )
    values: dict[str, Any] = {column: getattr(value, column) for column in _VALUE_COLUMNS}
    telemetry = PropertyIndexTelemetry()
    try:
        with pytest.raises(RuntimeError, match="rollback"):
            with telemetry.property_writes.capture():
                upsert_property_values(db_session, values=[values])
                raise RuntimeError("rollback requested after successful SQL")
        db_session.rollback()
        operations = telemetry.payload()["property_operations"]
        assert operations["upsert"]["statement_rows"] == 1
        assert operations["upsert"].get("committed_rows", 0) == 0
        values["value_number"] = "invalid-number"
        with pytest.raises(DBAPIError):
            with telemetry.property_writes.capture():
                upsert_property_values(db_session, values=[values])
        db_session.rollback()
        operations = telemetry.payload()["property_operations"]
        assert operations["stage_copy"]["failed_calls"] == 1
        assert operations["stage_copy"]["db_calls"] == 2
        assert operations["stage_drop"]["failed_calls"] == 1
        assert operations["upsert"].get("committed_rows", 0) == 0
        assert "invalid-number" not in json.dumps(operations)
    finally:
        telemetry.close()


def test_measurement_does_not_add_queries(db_session: Session, project: Project) -> None:
    _, entities = _graph_run(db_session, project, entity_count=1)
    value = OntologyPropertyValue(
        tenant_id=project.tenant_id,
        project_id=project.id,
        target_kind="entity",
        entity_id=entities[0].id,
        property_name="label",
        value_type="string",
        raw_text="private",
        value_text="private",
        parse_status="parsed",
    )
    values = {column: getattr(value, column) for column in _VALUE_COLUMNS}
    statements: list[str] = []
    engine = db_session.get_bind().engine

    def observed(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", observed)
    telemetry = PropertyIndexTelemetry()
    try:
        upsert_property_values(db_session, values=[values])
        baseline = list(statements)
        statements.clear()
        with telemetry.property_writes.capture():
            upsert_property_values(db_session, values=[values])
        assert statements == baseline
        assert telemetry.payload()["property_operations"]["upsert"]["statement_rows"] == 0
    finally:
        telemetry.close()
        event.remove(engine, "before_cursor_execute", observed)
        db_session.rollback()
