"""Concurrent history writes cannot miss a committed access requirement."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.modules.versions.core.service import create_version
from backend.tests.integration.access.test_history_data_access_inheritance import (
    _capture,
    _read,
)
from backend.tests.support.data_access import access_fixture as access_fixture


def _wait_for_lock(owner_engine, pid):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with owner_engine.connect() as connection:
            if connection.scalar(
                text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"),
                {"pid": pid},
            ):
                return
        time.sleep(0.01)
    pytest.fail("competing transaction did not reach the held history lock")


@pytest.mark.parametrize("change", ["root", "property", "second_version"])
def test_first_history_write_serializes_with_policy_and_other_writers(
    engine, owner_engine, access_fixture, change
):
    f = access_fixture
    source, _, _ = _capture(owner_engine, f, classified=False)
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM asset_versions WHERE asset_id=:id"), {"id": source})
        connection.execute(
            text("DELETE FROM lodge_private.history_access_sources WHERE asset_id=:id"),
            {"id": source},
        )
    if change == "property":
        with Session(owner_engine) as session:
            child = OntologyPropertyValue(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_id=source,
                target_kind="entity",
                property_name="detail",
                raw_text="Saved value",
                value_text="Saved value",
            )
            session.add(child)
            session.commit()
            child_id = child.id
    ready, proceed, competing = Event(), Event(), Event()
    competing_pid = []

    def capture():
        with Session(owner_engine) as session:
            session.execute(text("SET LOCAL lock_timeout='8s'"))
            version = create_version(session, "entity", source, {"text": "Historical payload"})
            ready.set()
            assert proceed.wait(10)
            version_id, number = version.id, version.version_number
            session.commit()
            return version_id, number

    def update():
        with Session(owner_engine) as session:
            session.execute(text("SET LOCAL lock_timeout='8s'"))
            competing_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
            competing.set()
            if change == "second_version":
                version = create_version(session, "entity", source, {"text": "Second payload"})
                result = version.version_number
            else:
                # The production classification path owns its transaction;
                # use the same connection here to expose its actual lock wait.
                from backend.modules.permissions.data_access.store import intern_requirements
                from backend.modules.permissions.data_access.tuples import (
                    AccessRequirements,
                    ScopeRequirement,
                )

                requirement = intern_requirements(
                    session,
                    f.project,
                    AccessRequirements(
                        frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})
                    ),
                )
                table, ident = (
                    ("entities", source)
                    if change == "root"
                    else ("ontology_property_values", child_id)
                )
                session.execute(
                    text(f"UPDATE {table} SET own_access_tuple_id=:requirement WHERE id=:id"),
                    {"requirement": requirement, "id": ident},
                )
                result = None
            session.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as executor:
        capture_future = executor.submit(capture)
        assert ready.wait(10)
        update_future = executor.submit(update)
        try:
            assert competing.wait(10)
            _wait_for_lock(owner_engine, competing_pid[0])
        finally:
            proceed.set()
        version_id, number = capture_future.result(timeout=15)
        result = update_future.result(timeout=15)
    assert number == 1
    if change == "second_version":
        assert result == 2
    else:
        assert _read(engine, f, source, version_id)[1] is None


@pytest.mark.parametrize("change", ["declassify", "delete"])
def test_automatic_snapshot_keeps_child_requirements_captured_before_the_first_version(
    engine, owner_engine, access_fixture, monkeypatch, change
):
    from backend.models.documents.documents import Document, DocumentChunk
    from backend.modules.versions.snapshots import document as recorder
    from backend.tests.integration.access.test_history_data_access_inheritance import _classify

    f = access_fixture
    with Session(owner_engine) as session:
        document = Document(
            project_id=f.project, tenant_id=f.tenant, title="Source", source_path="source.txt"
        )
        session.add(document)
        session.flush()
        child = DocumentChunk(
            document_id=document.id, tenant_id=f.tenant, chunk_index=0, content="Private detail"
        )
        session.add(child)
        session.commit()
        source, child_id = document.id, child.id
    _classify(owner_engine, f, child_id, restricted=True, table="document_chunks")
    ready, proceed, competing = Event(), Event(), Event()
    competing_pid = []
    build = recorder.build_document_snapshot

    def collect(*args, **kwargs):
        payload = build(*args, **kwargs)
        ready.set()
        assert proceed.wait(10)
        return payload

    monkeypatch.setattr(recorder, "build_document_snapshot", collect)

    def capture():
        with Session(owner_engine) as session:
            session.execute(text("SET LOCAL lock_timeout='8s'"))
            version = recorder.snapshot_document(session, source)
            session.commit()
            return version.id

    def update():
        with owner_engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout='8s'"))
            competing_pid.append(connection.scalar(text("SELECT pg_backend_pid()")))
            competing.set()
            sql = (
                "DELETE FROM document_chunks WHERE id=:id"
                if change == "delete"
                else "UPDATE document_chunks SET own_access_tuple_id=NULL WHERE id=:id"
            )
            connection.execute(text(sql), {"id": child_id})

    with ThreadPoolExecutor(max_workers=2) as executor:
        capturing = executor.submit(capture)
        assert ready.wait(10)
        updating = executor.submit(update)
        try:
            assert competing.wait(10)
            deadline = time.monotonic() + 5
            while not updating.done():
                with owner_engine.connect() as connection:
                    waiting = connection.scalar(
                        text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"),
                        {"pid": competing_pid[0]},
                    )
                if waiting:
                    break
                assert time.monotonic() < deadline
                time.sleep(0.01)
        finally:
            proceed.set()
        version_id = capturing.result(timeout=15)
        updating.result(timeout=15)
    assert _read(engine, f, source, version_id)[1] is None
    with owner_engine.connect() as connection:
        payload = connection.scalar(
            text("SELECT snapshot FROM asset_versions WHERE id=:id"), {"id": version_id}
        )
        assert payload["chunk_sample"][0]["content_excerpt"] == "Private detail"


def test_graph_snapshot_keeps_requirements_while_its_input_is_collected(
    engine, owner_engine, access_fixture
):
    import uuid

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.knowledge.entities import Entity
    from backend.models.knowledge.ontology_operations import (
        OntologyOperationRun,
        OntologyOperationTypeDefinition,
    )
    from backend.modules.ontology.operations.function_graph_snapshot import graph_snapshot_input
    from backend.modules.ontology.operations.input_snapshots import store_input_snapshot
    from backend.tests.integration.access.test_history_data_access_inheritance import _classify, _grant

    f = access_fixture
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Input",
            properties={"detail": "Private detail"},
        )
        operation = OntologyOperationTypeDefinition(
            project_id=f.project,
            tenant_id=f.tenant,
            name="capture_" + uuid.uuid4().hex,
            display_name="Capture",
            target_entity_type="record",
        )
        session.add_all([source, operation])
        session.flush()
        run = OntologyOperationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_type_id=operation.id,
            target_entity_id=source.id,
            executed_by=uuid.UUID(f.principal.principal_id),
        )
        session.add(run)
        session.commit()
        source_id, operation_id, run_id = source.id, operation.id, run.id
    _classify(owner_engine, f, source_id, restricted=True)
    grant = uuid.uuid4()
    _grant(owner_engine, f, grant, allowed=True)
    ready, proceed, competing = Event(), Event(), Event()
    pids = []

    def capture():
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            current = session.get(OntologyOperationRun, run_id)
            _snapshot, encoded, digest = graph_snapshot_input(
                session, run=current, target=session.get(Entity, source_id), config={}
            )
            ready.set()
            assert proceed.wait(10)
            store_input_snapshot(session, run=current, encoded=encoded, sha256=digest)
            session.commit()

    def declassify():
        with owner_engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout='8s'"))
            pids.append(connection.scalar(text("SELECT pg_backend_pid()")))
            competing.set()
            connection.execute(
                text("UPDATE entities SET own_access_tuple_id=NULL WHERE id=:id"), {"id": source_id}
            )

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            capturing = executor.submit(capture)
            if not ready.wait(10):
                capturing.result(timeout=1)
                pytest.fail("graph input did not reach collection")
            changing = executor.submit(declassify)
            try:
                assert competing.wait(10)
                deadline = time.monotonic() + 5
                while not changing.done():
                    with owner_engine.connect() as connection:
                        waiting = connection.scalar(
                            text(
                                "SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"
                            ),
                            {"pid": pids[0]},
                        )
                    if waiting:
                        break
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
            finally:
                proceed.set()
            capturing.result(timeout=15)
            changing.result(timeout=15)
        _grant(owner_engine, f, grant, allowed=False)
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert (
                session.scalar(
                    text(
                        "SELECT snapshot FROM ontology_operation_input_snapshots "
                        "WHERE operation_run_id=:id"
                    ),
                    {"id": run_id},
                )
                is None
            )
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM ontology_operation_runs WHERE id=:id"), {"id": run_id}
            )
            connection.execute(
                text("DELETE FROM ontology_operation_type_definitions WHERE id=:id"),
                {"id": operation_id},
            )
