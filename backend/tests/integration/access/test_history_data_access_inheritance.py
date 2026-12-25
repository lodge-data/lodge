"""Stored history retains both current and captured record requirements."""

import hashlib
import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.security.sql_safety import build_data_table_name, quote_ident
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.assets.versions import AssetVersion
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.schema_snapshots import DataTableSchemaSnapshot
from backend.models.transforms import Transform
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.snapshots import WorkspaceSnapshot
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.provenance.mutation_gateway import create_provenance_operation
from backend.modules.versions.core.service import create_version
from backend.modules.versions.restore import (
    restore_datatable_metadata,
    restore_document_metadata,
    restore_document_workspace_content,
    restore_transform_content,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import insert_at_revision


def _classify(owner_engine, f, asset_id, *, restricted, table="entities"):
    with Session(owner_engine) as session:
        requirement = (
            intern_requirements(
                session,
                f.project,
                AccessRequirements(
                    frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})
                ),
            )
            if restricted
            else None
        )
        session.execute(
            text(f"UPDATE {table} SET own_access_tuple_id=:requirement WHERE id=:id"),
            {"requirement": requirement, "id": asset_id},
        )
        session.commit()


def _grant(owner_engine, f, grant_id, *, allowed):
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=grant_id,
            key_ids=(f.first,) if allowed else (),
        )
        session.commit()


def _capture(owner_engine, f, *, classified, historical=False):
    with Session(owner_engine) as session:
        source = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Historical source",
        )
        if historical:
            insert_at_revision(session, source)
        else:
            session.add(source)
        session.commit()
        source_id = source.id
    if classified:
        _classify(owner_engine, f, source_id, restricted=True)
    with Session(owner_engine) as session:
        if historical:
            # Current version creation loads today's entity columns, which do
            # not exist on this predecessor. Insert the historical row while
            # retaining that revision's database guards and triggers.
            version = AssetVersion(
                asset_kind="entity",
                asset_id=source_id,
                version_number=1,
                snapshot={"text": "Historical payload"},
                tenant_id=f.tenant,
            )
            insert_at_revision(session, version)
        else:
            version = create_version(
                session,
                "entity",
                source_id,
                {"text": "Historical payload"},
                tenant_id=f.tenant,
            )
        session.commit()
        return source_id, version.id, uuid.uuid4()


def _read(engine, f, source_id, version_id):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        source = session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": source_id})
        snapshot = session.scalar(
            text("SELECT snapshot FROM asset_versions WHERE id=:id"), {"id": version_id}
        )
        return source is not None, snapshot


def test_classifying_an_asset_hides_existing_history(engine, owner_engine, access_fixture):
    f = access_fixture
    source, version, grant = _capture(owner_engine, f, classified=False)
    assert _read(engine, f, source, version) == (True, {"text": "Historical payload"})
    _classify(owner_engine, f, source, restricted=True)
    assert _read(engine, f, source, version) == (False, None)
    _grant(owner_engine, f, grant, allowed=True)
    assert _read(engine, f, source, version) == (True, {"text": "Historical payload"})


def test_revoking_a_grant_hides_live_and_historical_records(engine, owner_engine, access_fixture):
    f = access_fixture
    source, version, grant = _capture(owner_engine, f, classified=True)
    _grant(owner_engine, f, grant, allowed=True)
    assert _read(engine, f, source, version) == (True, {"text": "Historical payload"})
    _grant(owner_engine, f, grant, allowed=False)
    assert _read(engine, f, source, version) == (False, None)


def test_history_keeps_captured_requirements_after_live_declassification(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    source, version, grant = _capture(owner_engine, f, classified=True)
    _grant(owner_engine, f, grant, allowed=True)
    assert _read(engine, f, source, version) == (True, {"text": "Historical payload"})
    _classify(owner_engine, f, source, restricted=False)
    _grant(owner_engine, f, grant, allowed=False)
    assert _read(engine, f, source, version) == (True, None)


@pytest.mark.parametrize("older_writer", [False, True])
def test_new_version_number_includes_hidden_history(
    engine, owner_engine, access_fixture, older_writer
):
    f = access_fixture
    source, hidden_version, _ = _capture(owner_engine, f, classified=True)
    _classify(owner_engine, f, source, restricted=False)
    assert _read(engine, f, source, hidden_version) == (True, None)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        if older_writer:
            version = AssetVersion(
                asset_kind="entity",
                asset_id=source,
                version_number=1,
                snapshot={"text": "New public state"},
                tenant_id=f.tenant,
            )
            session.add(version)
            session.flush()
        else:
            version = create_version(session, "entity", source, {"text": "New public state"})
        session.commit()
        assert version.version_number == 2
        assert version.snapshot == {"text": "New public state"}


@pytest.mark.parametrize("family", ["collaboration", "workspace", "schema", "operation_input"])
def test_saved_payloads_retain_requirements_and_complete_values(
    engine, owner_engine, access_fixture, family
):
    f = access_fixture
    run_id = type_id = None
    with Session(owner_engine) as session:
        if family == "workspace":
            source = NetworkWorkspace(
                project_id=f.project, tenant_id=f.tenant, name="History map", source_type="entities"
            )
            session.add(source)
            session.flush()
            expected = {"state": {"description": "Complete saved state", "positions": [1, 2, 3]}}
            history = WorkspaceSnapshot(
                project_id=f.project,
                tenant_id=f.tenant,
                workspace_kind="network",
                workspace_id=source.id,
                state=expected,
            )
            table, column = "workspace_snapshots", "state"
        elif family == "schema":
            source = DataTable(
                project_id=f.project,
                tenant_id=f.tenant,
                display_name="History table",
                pg_table_name="history_" + uuid.uuid4().hex,
            )
            session.add(source)
            session.flush()
            expected = [{"name": "detail", "type": "text", "description": "Complete description"}]
            history = DataTableSchemaSnapshot(
                datatable_id=source.id,
                tenant_id=f.tenant,
                schema_snapshot=expected,
                captured_at=datetime.now(timezone.utc),
            )
            table, column = "datatable_schema_snapshots", "schema_snapshot"
        else:
            source = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="record",
                canonical_name="Saved input source",
            )
            session.add(source)
            session.flush()
            if family == "collaboration":
                expected = {"text": "Complete collaborative state"}
                history = CollabDocument(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    asset_kind="entity",
                    asset_id=source.id,
                    hocuspocus_name="history_" + uuid.uuid4().hex,
                    materialized_json=expected,
                    ydoc_state=b"\x00\x01untouched collaborative bytes\xff",
                )
                table, column = "collab_documents", "materialized_json"
            else:
                operation = OntologyOperationTypeDefinition(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    name="history_" + uuid.uuid4().hex,
                    display_name="History operation",
                    target_entity_type="record",
                )
                session.add(operation)
                session.flush()
                run = OntologyOperationRun(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    operation_type_id=operation.id,
                    target_entity_id=source.id,
                )
                session.add(run)
                session.flush()
                source = run
                run_id, type_id = run.id, operation.id
                expected = (
                    json.dumps(
                        {"text": "Exact graph input ☃", "padding": "value " * 1000}, indent=2
                    )
                    + "\n"
                )
                history = OntologyOperationInputSnapshot(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    operation_run_id=run.id,
                    snapshot=expected,
                    sha256=hashlib.sha256(expected.encode()).hexdigest(),
                )
                table, column = "ontology_operation_input_snapshots", "snapshot"
        session.add(history)
        session.commit()
        source_id, history_id, source_table = source.id, history.id, source.__tablename__
    grant = uuid.uuid4()

    def read():
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            return session.scalar(
                text(f"SELECT {column} FROM {table} WHERE id=:id"), {"id": history_id}
            )

    try:
        assert read() == expected
        _classify(owner_engine, f, source_id, restricted=True, table=source_table)
        assert read() is None
        _grant(owner_engine, f, grant, allowed=True)
        assert read() == expected
        _classify(owner_engine, f, source_id, restricted=False, table=source_table)
        _grant(owner_engine, f, grant, allowed=False)
        assert read() is None
        _grant(owner_engine, f, grant, allowed=True)
        assert read() == expected
        if family == "operation_input":
            assert (
                hashlib.sha256(read().encode()).hexdigest()
                == hashlib.sha256(expected.encode()).hexdigest()
            )
        if family == "collaboration":
            with owner_engine.connect() as connection:
                assert (
                    bytes(
                        connection.scalar(
                            text("SELECT ydoc_state FROM collab_documents WHERE id=:id"),
                            {"id": history_id},
                        )
                    )
                    == b"\x00\x01untouched collaborative bytes\xff"
                )
    finally:
        if run_id is not None:
            with owner_engine.begin() as connection:
                connection.execute(
                    text("DELETE FROM ontology_operation_runs WHERE id=:id"), {"id": run_id}
                )
                connection.execute(
                    text("DELETE FROM ontology_operation_type_definitions WHERE id=:id"),
                    {"id": type_id},
                )


def _restore_source(f, kind):
    common = {"project_id": f.project, "tenant_id": f.tenant}
    if kind == "document":
        source = Document(title="Restricted value", source_path="history-source.txt", **common)
        return source, {"title": source.title}, "title", restore_document_metadata
    if kind == "document_workspace":
        source = DocumentWorkspace(
            name="Saved note", materialized_text="Restricted value", content_format="html", **common
        )
        return (
            source,
            {
                "name": source.name,
                "materialized_text": source.materialized_text,
                "content_format": "html",
            },
            "materialized_text",
            restore_document_workspace_content,
        )
    if kind == "transform":
        source = Transform(
            display_name="Saved transform",
            kind="python",
            source_code="result = 'restricted value'",
            **common,
        )
        return source, {"source_code": source.source_code}, "source_code", restore_transform_content
    source = DataTable(
        display_name="Restricted value",
        pg_table_name=build_data_table_name(f.project, "restore_" + uuid.uuid4().hex[:10]),
        **common,
    )
    return source, {"display_name": source.display_name}, "display_name", restore_datatable_metadata


@pytest.mark.parametrize("kind", ["document", "document_workspace", "transform", "datatable"])
def test_restoring_history_cannot_publish_its_restricted_content(
    engine, owner_engine, access_fixture, kind
):
    f = access_fixture
    source, payload, column, restore = _restore_source(f, kind)
    model, table = type(source), source.__tablename__
    with Session(owner_engine) as session:
        if kind == "datatable":
            session.execute(text(f"CREATE TABLE {quote_ident(source.pg_table_name)} (id INTEGER)"))
        session.add(source)
        session.commit()
        source_id = source.id
    _classify(owner_engine, f, source_id, restricted=True, table=table)
    with Session(owner_engine) as session:
        version = create_version(session, kind, source_id, payload, tenant_id=f.tenant)
        session.commit()
        version_id = version.id
    _classify(owner_engine, f, source_id, restricted=False, table=table)
    with Session(owner_engine) as session:
        live = session.get(model, source_id)
        create_provenance_operation(
            session,
            target_kind=AssetKind(kind),
            target_id=source_id,
            project_id=f.project,
            tenant_id=f.tenant,
            operation_type="manual_edit",
            emitter=EmitterEnvelope(
                emitter_kind="user_direct", user_id=uuid.UUID(f.principal.principal_id)
            ),
            origin_class=ORIGIN_HUMAN_AUTHORED,
        )
        setattr(live, column, "result = 'public value'" if kind == "transform" else "Public value")
        session.add(live)
        session.commit()
    grant = uuid.uuid4()
    _grant(owner_engine, f, grant, allowed=True)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        if kind == "transform":
            create_provenance_operation(
                session,
                target_kind=AssetKind.TRANSFORM,
                target_id=source_id,
                project_id=f.project,
                tenant_id=f.tenant,
                operation_type="version_restore",
                emitter=EmitterEnvelope(
                    emitter_kind="user_direct", user_id=uuid.UUID(f.principal.principal_id)
                ),
                origin_class=ORIGIN_HUMAN_AUTHORED,
            )
        restored = restore(session, version_id, actor_id=uuid.UUID(f.principal.principal_id))
        assert getattr(restored, column) == payload[column]
        session.commit()
    _grant(owner_engine, f, grant, allowed=False)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(model, source_id) is None
