"""Source propagation retains exactly the independently surviving decisions."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.marking_lineage import copy_marking_sources
from backend.modules.permissions.data_access.sealed_removal import run_sealed_removal
from backend.tests.integration.access.test_canonical_marking_propagation import _edge
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup, settle_markings


def _publish(engine, owner, f, floor, second_id):
    for person in (f.principal, AccessPrincipal("user", str(second_id))):
        with _as(engine, f, person) as session:
            result = operator.approve_marking_sealed_removal(
                session,
                f.project,
                f.marking,
                uuid.UUID(person.principal_id),
                uuid.UUID(floor["id"]),
                floor["version"],
                floor["evidence_digest"],
                "Remove only this reviewed operation",
            )
            session.commit()
    assert result["status"] == "queued"
    with Session(owner) as session:
        session.execute(
            text(
                "UPDATE access_work SET status='running',attempts=attempts+1,"
                "lease_until=now()+interval '5 minutes' WHERE id=:id"
            ),
            {"id": result["work_id"]},
        )
        item = work.WorkItem(
            *session.execute(
                text(f"SELECT {work._ITEM_COLUMNS} FROM access_work WHERE id=:id"),
                {"id": result["work_id"]},
            ).one()
        )
        session.commit()
    with Session(owner) as session:
        run_sealed_removal(session, item, lambda: Session(owner))
        session.commit()
        settle_markings(owner)


def _denied(session, f, ids, operation):
    return set(
        session.scalars(
            text(
                "SELECT target_id FROM lodge_denied_access_operations("
                ":p,'entity',CAST(:ids AS uuid[]),:op)"
            ),
            {"p": f.project, "ids": ids, "op": operation},
        )
    )


@pytest.mark.parametrize(
    "removed_operation,copy_first", [("read", False), ("export", False), ("export", True)]
)
def test_removing_one_surviving_seal_releases_only_its_derived_operation(
    engine, owner_engine, access_fixture, removed_operation, copy_first
):
    f = access_fixture
    root = _setup(owner_engine, f, sealed=True)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        second = User(
            tenant_id=f.tenant,
            email=f"review-{uuid.uuid4()}@example.test",
            display_name="Independent reviewer",
        )
        records = [
            Entity(
                tenant_id=f.tenant, project_id=f.project, entity_type="record", canonical_name=name
            )
            for name in ("Earlier output", "Later output", "Copied decision", "Copied output")
        ]
        session.add_all([second, *records])
        session.flush()
        second_id = second.id
        first, later, keeper, keeper_child = [row.id for row in records]
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_remove) SELECT tenant_id,project_id,dimension_id,id,"
                "'user',:actor,true FROM access_keys WHERE id=:key"
            ),
            {"actor": second_id, "key": f.marking},
        )
        _edge(session, f, root, first)
        if removed_operation == "export":
            _edge(session, f, keeper, keeper_child)
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["agent", removed_operation],
        )
        if removed_operation == "export":
            copy_marking_sources(
                session, project_id=f.project, kind="entity", source_id=root, target_id=keeper
            )
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
        )
        floors = operator.list_marking_sealed_requirements(session, f.project, f.marking, actor)[
            "items"
        ]
        assert {row["operation"] for row in floors} == {"agent", removed_operation}
        session.commit()
        settle_markings(owner_engine)
    try:
        if copy_first:
            copy_floor = next(
                row
                for row in floors
                if row["operation"] == "export" and row["target_id"] == str(keeper)
            )
            _publish(engine, owner_engine, f, copy_floor, second_id)
            with _as(engine, f) as session:
                assert not [
                    row
                    for row in operator.list_marking_sealed_requirements(
                        session, f.project, f.marking, actor
                    )["items"]
                    if row["operation"] == "export" and row["target_id"] == str(keeper)
                ]
                assert _denied(session, f, [keeper, keeper_child], "export") == {
                    keeper,
                    keeper_child,
                }
        _publish(
            engine,
            owner_engine,
            f,
            next(
                row
                for row in floors
                if row["operation"] == removed_operation and row["target_id"] == str(root)
            ),
            second_id,
        )
        if removed_operation == "export":
            with _as(engine, f) as session:
                assert _denied(session, f, [root, first], "export") == set()
                if copy_first:
                    assert _denied(session, f, [keeper, keeper_child], "export") == set()
                else:
                    assert _denied(session, f, [keeper, keeper_child], "export") == {
                        keeper,
                        keeper_child,
                    }
                    copy_floor = next(
                        row
                        for row in operator.list_marking_sealed_requirements(
                            session, f.project, f.marking, actor
                        )["items"]
                        if row["operation"] == "export" and row["target_id"] == str(keeper)
                    )
            if not copy_first:
                _publish(engine, owner_engine, f, copy_floor, second_id)
            with _as(engine, f) as session:
                copy_agent = next(
                    row
                    for row in operator.list_marking_sealed_requirements(
                        session, f.project, f.marking, actor
                    )["items"]
                    if row["operation"] == "agent" and row["target_id"] == str(keeper)
                )
            _publish(engine, owner_engine, f, copy_agent, second_id)
            with _as(engine, f) as session:
                assert not [
                    row
                    for row in operator.list_marking_sealed_requirements(
                        session, f.project, f.marking, actor
                    )["items"]
                    if row["target_id"] == str(keeper)
                ]
                assert _denied(session, f, [keeper, keeper_child], "agent") == {
                    keeper,
                    keeper_child,
                }
        with Session(owner_engine) as session:
            _edge(session, f, root, later)
            assert session.scalar(
                text("SELECT operations FROM lodge_private.steward_markings WHERE id=:id"),
                {"id": assigned["id"]},
            ) == sorted(["agent", removed_operation])
            if removed_operation == "export":
                assert session.scalar(
                    text(
                        "SELECT a.operations FROM lodge_private.steward_markings a "
                        "JOIN lodge_private.marking_source_transfers t ON t.copied_source_id=a.id "
                        "WHERE t.source_id=:id"
                    ),
                    {"id": assigned["id"]},
                ) == ["agent", "export"]
            session.commit()
            settle_markings(owner_engine)
        with _as(engine, f) as session:
            affected = [root, first, later] + (
                [keeper, keeper_child] if removed_operation == "export" else []
            )
            assert _denied(session, f, affected, removed_operation) == set()
            assert _denied(session, f, affected, "agent") == set(affected)
            assert all(session.get(Entity, identifier) is not None for identifier in affected)
            if removed_operation == "export":
                visible = operator.list_marking_assignments(session, f.project, f.marking, actor)[
                    "items"
                ]
                copied = next(row for row in visible if row["target_id"] == str(keeper))
                assert copied["operations"] == ["agent"]
                assert copied["original_operations"] == ["agent", "export"]
                assert copied["source_owned"] is True
    finally:
        with _as(engine, f) as session:
            remaining = operator.list_marking_sealed_requirements(
                session, f.project, f.marking, actor
            )["items"]
        for floor in sorted(remaining, key=lambda row: row["target_id"] != str(root)):
            _publish(engine, owner_engine, f, floor, second_id)


def test_manual_decision_on_transferred_keeper_is_an_independent_source(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    root = _setup(owner_engine, f)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        records = [
            Entity(
                tenant_id=f.tenant, project_id=f.project, entity_type="record", canonical_name=name
            )
            for name in ("Keeper", "Later output")
        ]
        session.add_all(records)
        session.flush()
        target, child = [row.id for row in records]
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        assigned = operator.assign_marking(
            session,
            f.project,
            f.marking,
            actor,
            target_kind="entity",
            target_id=root,
            operations=["agent"],
        )
        copy_marking_sources(
            session, project_id=f.project, kind="entity", source_id=root, target_id=target
        )
        session.commit()
        settle_markings(owner_engine)
    with Session(owner_engine) as session:
        copied_id = session.scalar(
            text(
                "SELECT copied_source_id FROM lodge_private.marking_source_transfers "
                "WHERE source_id=:id"
            ),
            {"id": assigned["id"]},
        )
    own = None
    try:
        with _as(engine, f) as session:
            expanded = operator.assign_marking(
                session,
                f.project,
                f.marking,
                actor,
                target_kind="entity",
                target_id=root,
                operations=["embed"],
            )
            assert expanded["id"] == assigned["id"]
            own = operator.assign_marking(
                session,
                f.project,
                f.marking,
                actor,
                target_kind="entity",
                target_id=target,
                operations=["export"],
            )
            assert uuid.UUID(own["id"]) != copied_id
            session.commit()
            settle_markings(owner_engine)
        with Session(owner_engine) as session:
            _edge(session, f, target, child)
            assert session.scalar(
                text("SELECT operations FROM lodge_private.steward_markings WHERE id=:id"),
                {"id": copied_id},
            ) == ["agent"]
            session.commit()
            settle_markings(owner_engine)
        with _as(engine, f) as session:
            assert _denied(session, f, [target, child], "embed") == {target, child}
            operator.remove_marking_assignment(
                session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
            )
            session.commit()
            settle_markings(owner_engine)
        with _as(engine, f) as session:
            assert _denied(session, f, [target, child], "agent") == set()
            assert _denied(session, f, [target, child], "embed") == set()
            assert _denied(session, f, [target, child], "export") == {target, child}
    finally:
        with _as(engine, f) as session:
            for identifier in [assigned["id"], own["id"] if own else None]:
                if identifier is not None:
                    operator.remove_marking_assignment(
                        session, f.project, uuid.UUID(identifier), actor, key_id=f.marking
                    )
            session.commit()
            settle_markings(owner_engine)
