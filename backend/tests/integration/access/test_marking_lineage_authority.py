"""Lineage edits cannot turn an ordinary editor or owner connection into REMOVE authority."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import delete_edge, update_edge
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access.grant_inputs import grant_input_writer
from backend.modules.permissions.data_access.marking_lineage import authorize_marking_lineage_inputs
from backend.tests.integration.access.test_canonical_marking_propagation import _edge
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup, settle_markings


def _prepare(engine, owner, f, *, remove=False):
    root = _setup(owner, f, flags=("assign", "remove") if remove else ("assign",))
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner) as session:
        children = [
            Entity(
                tenant_id=f.tenant, project_id=f.project, entity_type="record", canonical_name=name
            )
            for name in ("Derived record", "Replacement source")
        ]
        session.add_all(children)
        session.flush()
        child, replacement = [e.id for e in children]
        edge = _edge(session, f, root, child)
        session.commit()
        settle_markings(owner)
    with _as(engine, f) as session:
        assignment = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["agent"],
        )
        session.commit()
        settle_markings(owner)
    return edge, child, replacement, uuid.UUID(assignment["id"])


def _cleanup(engine, owner, f, assignment):
    with Session(owner) as session:
        session.execute(
            text("UPDATE users SET is_active=true WHERE id=:id"), {"id": f.principal.principal_id}
        )
        session.execute(
            text(
                "UPDATE access_key_authorities SET may_remove=true WHERE "
                "project_id=:p AND key_id=:key"
            ),
            {"p": f.project, "key": f.marking},
        )
        session.commit()
        settle_markings(owner)
    with _as(engine, f) as session:
        operator.remove_marking_assignment(
            session, f.project, assignment, uuid.UUID(f.principal.principal_id), key_id=f.marking
        )
        session.commit()
        settle_markings(owner)


@pytest.mark.parametrize("action", ["delete", "update"])
def test_actual_lineage_frontdoors_require_each_current_source_key(
    engine, owner_engine, access_fixture, action
):
    f = access_fixture
    edge_id, child, replacement, assignment = _prepare(engine, owner_engine, f)
    try:
        with _as(engine, f) as session, pytest.raises(DBAPIError, match="removal authority"):
            edge = session.get(AssetEdge, edge_id)
            assert edge is not None
            if action == "delete":
                delete_edge(session, edge)
            else:
                update_edge(session, edge, upstream_kind=AssetKind.ENTITY, upstream_id=replacement)
        with Session(owner_engine) as session:
            assert session.get(AssetEdge, edge_id) is not None
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.steward_markings WHERE "
                        "target_id=:id AND removed_at IS NULL"
                    ),
                    {"id": child},
                )
                == 1
            )
            session.execute(
                text(
                    "UPDATE access_key_authorities SET may_remove=true WHERE "
                    "project_id=:p AND key_id=:key"
                ),
                {"p": f.project, "key": f.marking},
            )
            session.commit()
            settle_markings(owner_engine)
        with _as(engine, f) as session:
            edge = session.get(AssetEdge, edge_id)
            if action == "delete":
                delete_edge(session, edge)
            else:
                update_edge(session, edge, upstream_kind=AssetKind.ENTITY, upstream_id=replacement)
            session.commit()
            settle_markings(owner_engine)
        with Session(owner_engine) as session:
            assert (
                session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.steward_markings WHERE "
                        "target_id=:id AND removed_at IS NULL"
                    ),
                    {"id": child},
                )
                == 0
            )
    finally:
        _cleanup(engine, owner_engine, f, assignment)


@pytest.mark.parametrize("withdrawal", ["authority", "active_user"])
def test_signed_identity_does_not_cache_permission_or_survive_transaction_replay(
    engine,
    owner_engine,
    access_fixture,
    withdrawal,
):
    f = access_fixture
    edge_id, _, _, assignment = _prepare(engine, owner_engine, f, remove=True)
    try:
        with _as(owner_engine, f) as session:
            authorize_marking_lineage_inputs(session)
            session.commit()
            settle_markings(owner_engine)
            with pytest.raises(DBAPIError, match="Verified initiator"):
                session.execute(text("DELETE FROM asset_edges WHERE id=:id"), {"id": edge_id})
            session.rollback()
            authorize_marking_lineage_inputs(session)
            with owner_engine.begin() as other:
                if withdrawal == "authority":
                    other.execute(
                        text(
                            "UPDATE access_key_authorities SET may_remove=false WHERE "
                            "project_id=:p AND key_id=:key"
                        ),
                        {"p": f.project, "key": f.marking},
                    )
                else:
                    other.execute(
                        text("UPDATE users SET is_active=false WHERE id=:id"),
                        {"id": f.principal.principal_id},
                    )
            with pytest.raises(DBAPIError, match="removal authority"):
                session.execute(text("DELETE FROM asset_edges WHERE id=:id"), {"id": edge_id})
    finally:
        _cleanup(engine, owner_engine, f, assignment)


@pytest.mark.parametrize("has_initiator", [False, True])
def test_owner_worker_must_restore_a_real_current_initiator(
    engine, owner_engine, access_fixture, has_initiator
):
    f = access_fixture
    edge_id, _, _, assignment = _prepare(engine, owner_engine, f, remove=True)
    try:
        with Session(owner_engine) as session:
            actor = uuid.UUID(f.principal.principal_id) if has_initiator else None
            if has_initiator:
                with grant_input_writer(session, f.project, actor, kind="entity"):
                    session.execute(text("DELETE FROM asset_edges WHERE id=:id"), {"id": edge_id})
                    session.commit()
                    settle_markings(owner_engine)
            else:
                with pytest.raises(DBAPIError, match="Verified initiator"):
                    with grant_input_writer(session, f.project, None, kind="entity"):
                        session.execute(
                            text("DELETE FROM asset_edges WHERE id=:id"), {"id": edge_id}
                        )
    finally:
        _cleanup(engine, owner_engine, f, assignment)
