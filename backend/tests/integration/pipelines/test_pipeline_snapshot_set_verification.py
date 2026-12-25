"""Saved pipeline evidence is verified once per run read, with set admission of its sources."""

import uuid

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.operation_requirements import admitted_tuple_evidence
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_access_operation_requirements import _create
from backend.tests.integration.access.test_access_rules_engine import _run
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def _entities(owner_engine, f, count):
    with Session(owner_engine) as session:
        rows = [
            Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="person",
                canonical_name=f"Person {index}",
                properties={"public": "Open", "private": "Private"},
            )
            for index in range(count)
        ]
        session.add_all(rows)
        session.commit()
        return [row.id for row in rows]


def _set_evidence(session, f, targets, operation, properties=None):
    return frozenset(
        session.scalars(
            text(
                "SELECT lodge_private.admitted_tuple_evidence_set("
                ":p,'entity',CAST(:ids AS uuid[]),:op,CAST(:props AS text[]))"
            ),
            {"p": f.project, "ids": targets, "op": operation, "props": properties},
        )
    )


def test_set_admission_returns_the_union_of_each_assets_admission(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    targets = _entities(owner_engine, f, 3)
    with Session(owner_engine) as session:
        _create(session, f, properties=frozenset({"private"}))
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.marking],
        )
        session.commit()

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        each = frozenset().union(
            *(
                admitted_tuple_evidence(session, f.project, AssetKind.ENTITY, target, "export")
                for target in targets
            )
        )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        together = _set_evidence(session, f, targets, "export")

    assert together == each and len(together) == 1


def test_one_unavailable_asset_refuses_the_whole_set(owner_engine, access_fixture):
    f = access_fixture
    hidden, visible = _entities(owner_engine, f, 2)
    with Session(owner_engine) as session:
        requirement = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": requirement, "id": hidden},
        )
        session.commit()

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        assert _set_evidence(session, f, [visible], "read") == frozenset()
        for targets in ([hidden, visible], [visible, uuid.uuid4()]):
            with pytest.raises(DBAPIError, match="not available"), session.begin_nested():
                _set_evidence(session, f, targets, "read")


def test_set_admission_honours_the_selected_properties(owner_engine, access_fixture):
    f = access_fixture
    targets = _entities(owner_engine, f, 2)
    with Session(owner_engine) as session:
        _create(session, f, properties=frozenset({"private"}))
        session.commit()
    _run(owner_engine)

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        assert _set_evidence(session, f, targets, "export", ["public"]) == frozenset()
        with pytest.raises(DBAPIError, match="not available"), session.begin_nested():
            _set_evidence(session, f, targets, "export")


def test_run_read_verifies_every_saved_receipt_in_one_database_call(
    db_session, project, admin_client
):
    from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _prepared

    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        _source, current, _node, _nodes, _keys, _rule, _grant = _prepared(
            db_session, project, "export"
        )
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        response = admin_client.get(f"/api/admin/pipelines/runs/{current.run_id}")
    finally:
        event.remove(Engine, "before_cursor_execute", record)

    assert response.status_code == 200
    assert not response.json().get("content_withheld")
    assert any(node["output_assets"] for node in response.json()["nodes"])
    batched = [s for s in statements if "lodge_require_pipeline_snapshots(" in s]
    single = [s for s in statements if "lodge_require_pipeline_snapshot(" in s]
    assert len(batched) == 1 and not single
