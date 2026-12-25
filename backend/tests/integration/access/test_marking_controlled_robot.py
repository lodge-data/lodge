"""Source withdrawal cannot consume a robot assignment's own removal control."""

import uuid

from alembic import command
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.modules.permissions.data_access import marking_operator as operator
from backend.tests.integration.access.test_marking_partial_seals import _publish
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)
from backend.tests.support.legacy_markings import legacy_entity
from backend.tests.support.marking_operators import _as, settle_markings


@at_access_revision("0703")
def test_edge_withdrawal_preserves_an_independent_robot_removal_control(
    engine, owner_engine, access_fixture
):
    from backend.modules.lineage.service.edges import delete_edge
    from backend.tests.integration.access.test_canonical_marking_propagation import _edge
    from backend.tests.integration.access.test_marking_partial_seals import _denied
    from backend.tests.support.legacy_markings import seed_tenant
    from backend.tests.support.marking_operators import _setup

    f = access_fixture
    root = _setup(owner_engine, f, sealed=True)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        seed_tenant(session, f)
        target = legacy_entity(session, f, "Derived source with its own removal review")
        second = User(
            tenant_id=f.tenant,
            email=f"robot-review-{uuid.uuid4()}@example.test",
            display_name="Independent reviewer",
        )
        insert_at_revision(session, second)
        second_id, target_id = second.id, target.id
        edge_id = _edge(session, f, root, target_id)
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_remove) SELECT tenant_id,project_id,dimension_id,id,"
                "'user',:actor,true FROM access_keys WHERE id=:key"
            ),
            {"actor": second_id, "key": f.marking},
        )
        session.commit()
    with _as(engine, f) as session:
        operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["agent"],
        )
        independent = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=target_id,
            operations=["export"],
        )
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        robot = session.scalar(
            text(
                "SELECT source_id FROM lodge_private.marking_source_provenance "
                "WHERE source_edge_id=:edge"
            ),
            {"edge": edge_id},
        )
        assert robot is not None
    with _as(engine, f) as session:
        result = operator.remove_marking_assignment(
            session, f.project, robot, actor, key_id=f.marking
        )
        assert result["removed"] is False
        control = next(
            row
            for row in operator.list_marking_sealed_requirements(
                session, f.project, f.marking, actor
            )["items"]
            if row["assignment_id"] == str(robot)
        )
        edge = session.get(AssetEdge, edge_id)
        assert edge is not None
        delete_edge(session, edge)
        session.commit()
        settle_markings(owner_engine)
        assert _denied(session, f, [target_id], "agent") == set()
        assert _denied(session, f, [target_id], "export") == {target_id}
        session.commit()
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT removed_at IS NULL FROM lodge_private.steward_markings WHERE id=:id"),
                {"id": robot},
            )
            is True
        )
        assert (
            session.scalar(
                text("SELECT lodge_private.sealed_requirement_digest(:id)"), {"id": control["id"]}
            )
            == control["evidence_digest"]
        )
    with _as(engine, f) as session:
        current = next(
            row
            for row in operator.list_marking_assignments(session, f.project, f.marking, actor)[
                "items"
            ]
            if row["id"] == str(robot)
        )
        assert current["operations"] == [] and current["original_operations"] == ["agent"]
    with Session(owner_engine) as session:
        session.execute(
            text("SELECT lodge_private.project_steward_marking(:id,true)"), {"id": robot}
        )
        session.commit()
    with _as(engine, f) as session:
        assert _denied(session, f, [target_id], "agent") == set()
    _publish(engine, owner_engine, f, control, second_id)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT removed_at IS NOT NULL FROM lodge_private.steward_markings WHERE id=:id"
                ),
                {"id": robot},
            )
            is True
        )
        assert (
            session.scalar(
                text("SELECT removed_at IS NULL FROM lodge_private.steward_markings WHERE id=:id"),
                {"id": independent["id"]},
            )
            is True
        )
    with _as(engine, f) as session:
        assert _denied(session, f, [target_id], "agent") == set()
        assert _denied(session, f, [target_id], "export") == {target_id}
