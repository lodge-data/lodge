"""Withdrawing an assignment cannot launder its surviving human seal downstream."""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.sealed_removal import run_sealed_removal
from backend.tests.integration.access.test_canonical_marking_propagation import _edge
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.marking_operators import _as, _setup, settle_markings


def test_surviving_human_seal_retains_existing_and_new_robot_sources_until_publication(
    engine,
    owner_engine,
    access_fixture,
):
    f = access_fixture
    root = _setup(owner_engine, f, sealed=True)
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        second = User(
            tenant_id=f.tenant,
            email=f"seal-reviewer-{uuid.uuid4()}@example.test",
            display_name="Independent reviewer",
        )
        children = [
            Entity(
                tenant_id=f.tenant, project_id=f.project, entity_type="record", canonical_name=name
            )
            for name in ("Existing derivation", "Later derivation")
        ]
        session.add_all([second, *children])
        session.flush()
        first, later = [e.id for e in children]
        second_id = second.id
        session.execute(
            text(
                "INSERT INTO "
                "access_key_authorities(tenant_id,project_id,dimension_id,k"
                "ey_id,holder_kind,holder_id,may_remove) SELECT "
                "tenant_id,project_id,dimension_id,id,'user',:actor,true "
                "FROM access_keys WHERE id=:key"
            ),
            {"actor": second_id, "key": f.marking},
        )
        _edge(session, f, root, first)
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
            operations=["read"],
        )
        operator.remove_marking_assignment(
            session, f.project, uuid.UUID(assigned["id"]), actor, key_id=f.marking
        )
        floor = operator.list_marking_sealed_requirements(session, f.project, f.marking, actor)[
            "items"
        ][0]
        session.commit()
        settle_markings(owner_engine)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings WHERE "
                    "target_id=:child AND removed_at IS NULL"
                ),
                {"child": first},
            )
            == 1
        )
        _edge(session, f, root, later)
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        assert session.get(Entity, first) is None and session.get(Entity, later) is None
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
                "Reviewed surviving original human seal",
            )
            session.commit()
    assert result["status"] == "queued"
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_work SET "
                "status='running',attempts=attempts+1,lease_until=now()+int"
                "erval '5 minutes' WHERE id=:id"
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
    with Session(owner_engine) as session:
        run_sealed_removal(session, item, lambda: Session(owner_engine))
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        assert session.get(Entity, first) is not None and session.get(Entity, later) is not None
