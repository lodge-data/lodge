"""Inert sealed decisions retain dual control without acquiring content restrictions."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.migrations.legacy_marking_models import AccessMarkingAuthority
from backend.models.access.users import User
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.rule_store import RuleConflict
from backend.modules.permissions.data_access.sealed_removal import run_sealed_removal
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)
from backend.tests.support.legacy_markings import (
    converted_keys,
    legacy_assignment,
    legacy_entity,
    legacy_marking,
    readable,
)
from backend.tests.support.marking_operators import _as


@pytest.mark.parametrize("change", ["none", "source", "cancel"])
@pytest.mark.parametrize("origin", ["manual", "reconciled"])
@at_access_revision("0703")
def test_inert_sealed_assignment_uses_current_two_person_worker_without_content_floor(
    engine,
    owner_engine,
    access_fixture,
    change,
    origin,
):
    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        marking = legacy_marking(
            session,
            f,
            blocks_read=False,
            blocks_export=False,
            blocks_embed=False,
            blocks_agent=False,
            blocks_aggregate=False,
        )
        entity = legacy_entity(session, f, "Inert retained decision")
        independent = legacy_entity(session, f, "Independent content restriction")
        assignment = legacy_assignment(session, f, marking, entity, sealed=True, origin=origin)
        second = User(
            tenant_id=f.tenant,
            email=f"steward-{uuid.uuid4()}@example.test",
            display_name="Second reviewer",
        )
        insert_at_revision(session, second)
        for person in (actor, second.id):
            session.add(
                AccessMarkingAuthority(
                    tenant_id=f.tenant,
                    marking_id=marking.id,
                    user_id=person,
                    may_remove=True,
                    may_assign=True,
                )
            )
        session.flush()
        ids = {
            "assignment": assignment.id,
            "entity": entity.id,
            "independent": independent.id,
            "p": f.project,
        }
        old_marking, second_id = marking.id, second.id
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    with Session(owner_engine) as session:
        key = converted_keys(session, f, old_marking)["sealed_key"]
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM access_requirement_contributions "
                    "WHERE source_id=:assignment"
                ),
                ids,
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM "
                    "lodge_private.operation_rule_contributions WHERE "
                    "source_id=:assignment"
                ),
                ids,
            )
            == 0
        )
    with _as(engine, f) as session:
        assert readable(session, ids["entity"])
        metadata = operator.list_marking_assignments(session, f.project, key, actor)["items"][0]
        assert metadata["origin"] == origin and metadata["assigned_by"] is None
        result = operator.remove_marking_assignment(
            session, f.project, ids["assignment"], actor, key_id=key
        )
        assert result["removed"] is False and len(result["sealed_floor_ids"]) == 1
        floor = operator.list_marking_sealed_requirements(session, f.project, key, actor)["items"][
            0
        ]
        assert floor["control_only"] and floor["assignment_id"] == str(ids["assignment"])
        independent_source = operator.assign_marking(
            session,
            f.project,
            key,
            actor,
            target_kind="entity",
            target_id=ids["independent"],
            operations=["read"],
        )
        first = operator.approve_marking_sealed_removal(
            session,
            f.project,
            key,
            actor,
            uuid.UUID(floor["id"]),
            floor["version"],
            floor["evidence_digest"],
            "Reviewed original decision",
        )
        again = operator.approve_marking_sealed_removal(
            session,
            f.project,
            key,
            actor,
            uuid.UUID(floor["id"]),
            floor["version"],
            floor["evidence_digest"],
            "Same person again",
        )
        assert first["status"] == again["status"] == "pending" and again["approval_count"] == 1
        session.commit()
    second_principal = AccessPrincipal("user", str(second_id))
    with _as(engine, f, second_principal) as session:
        queued = operator.approve_marking_sealed_removal(
            session,
            f.project,
            key,
            second_id,
            uuid.UUID(floor["id"]),
            floor["version"],
            floor["evidence_digest"],
            "Independent review",
        )
        assert queued["status"] == "queued"
        session.commit()
    with Session(owner_engine) as session:
        if change == "source":
            session.execute(
                text(
                    "UPDATE lodge_private.steward_markings SET "
                    "created_at=created_at+interval '1 second' WHERE "
                    "id=:assignment"
                ),
                ids,
            )
        session.execute(
            text(
                "UPDATE access_work SET "
                "status='running',attempts=attempts+1,lease_until=now()+int"
                "erval '5 minutes' WHERE id=:id"
            ),
            {"id": queued["work_id"]},
        )
        item = work.WorkItem(
            *session.execute(
                text(f"SELECT {work._ITEM_COLUMNS} FROM access_work WHERE id=:id"),
                {"id": queued["work_id"]},
            ).one()
        )
        session.commit()
    if change == "cancel":
        with Session(owner_engine) as session:
            assert work.cancel(session, f.project, item.id)
            session.commit()
    with Session(owner_engine) as session:
        if change != "none":
            with pytest.raises((DBAPIError, RuleConflict), match="source changed|cancelled"):
                run_sealed_removal(session, item, lambda: Session(owner_engine))
            session.rollback()
        else:
            run_sealed_removal(session, item, lambda: Session(owner_engine))
            session.commit()
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT removed_at FROM lodge_private.steward_markings WHERE id=:assignment"),
                ids,
            )
            is not None
        ) == (change == "none")
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.sealed_requirements "
                    "WHERE target_id=:independent AND removed_at IS NULL AND "
                    "NOT control_only"
                ),
                ids,
            )
            == 1
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_requirement_contributions WHERE source_id=:id"),
                {"id": independent_source["id"]},
            )
            == 1
        )
    with _as(engine, f) as session:
        assert readable(session, ids["entity"])
        assert not readable(session, ids["independent"])
