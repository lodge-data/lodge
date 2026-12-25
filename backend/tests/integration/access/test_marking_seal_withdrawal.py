"""Final sealed publication rechecks every source-owned destination."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.migrations.legacy_marking_models import AccessMarkingAuthority
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.sealed_removal import run_sealed_removal
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)
from backend.tests.support.legacy_markings import legacy_assignment, legacy_entity, legacy_marking
from backend.tests.support.marking_operators import _as, settle_markings


@at_access_revision("0703")
def test_final_seal_publication_requires_current_destination_authority(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        marking = legacy_marking(
            session,
            f,
            blocks_read=False,
            blocks_export=True,
            blocks_embed=False,
            blocks_agent=True,
            blocks_aggregate=False,
        )
        second = User(
            tenant_id=f.tenant,
            email=f"withdraw-review-{uuid.uuid4()}@example.test",
            display_name="Publication reviewer",
        )
        destination = Project(tenant_id=f.tenant, name="Derived destination", owner_id=actor)
        root = legacy_entity(session, f, "Sealed source")
        middle = legacy_entity(session, f, "Intermediate output")
        insert_at_revision(session, second)
        session.add(destination)
        session.flush()
        leaf = Entity(
            tenant_id=f.tenant,
            project_id=destination.id,
            entity_type="record",
            canonical_name="Further output",
        )
        insert_at_revision(session, leaf)
        saved = legacy_assignment(session, f, marking, root, sealed=True)
        for person in (actor, second.id):
            session.add(
                AccessMarkingAuthority(
                    tenant_id=f.tenant,
                    marking_id=marking.id,
                    user_id=person,
                    may_assign=False,
                    may_grant=False,
                    may_remove=True,
                )
            )
        for a, b in ((root.id, middle.id), (middle.id, leaf.id)):
            session.add(
                AssetEdge(
                    tenant_id=f.tenant,
                    upstream_kind="entity",
                    upstream_id=a,
                    downstream_kind="entity",
                    downstream_id=b,
                    edge_type="references",
                )
            )
        ids = {
            "root": root.id,
            "middle": middle.id,
            "leaf": leaf.id,
            "destination": destination.id,
            "source": saved.id,
            "marking": marking.id,
            "second": second.id,
        }
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    settle_markings(owner_engine)
    with Session(owner_engine) as session:
        f.marking = session.scalar(
            text(
                "SELECT sealed_key FROM lodge_private.legacy_marking_keys "
                "WHERE project_id=:project AND marking_id=:marking"
            ),
            {"project": f.project, **ids},
        )
        destination_key = session.scalar(
            text(
                "SELECT sealed_key FROM lodge_private.legacy_marking_keys "
                "WHERE project_id=:destination AND marking_id=:marking"
            ),
            ids,
        )
    with _as(engine, f) as session:
        operator.remove_marking_assignment(
            session, f.project, ids["source"], actor, key_id=f.marking
        )
        floor = next(
            row
            for row in operator.list_marking_sealed_requirements(
                session, f.project, f.marking, actor
            )["items"]
            if row["operation"] == "export"
        )
        session.commit()
        settle_markings(owner_engine)
    for person in (f.principal, AccessPrincipal("user", str(ids["second"]))):
        with _as(engine, f, person) as session:
            result = operator.approve_marking_sealed_removal(
                session,
                f.project,
                f.marking,
                uuid.UUID(person.principal_id),
                uuid.UUID(floor["id"]),
                floor["version"],
                floor["evidence_digest"],
                "Withdraw only this exact export decision",
            )
            session.commit()
    assert result["status"] == "queued"
    with Session(owner_engine) as session:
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
        session.execute(
            text(
                "DELETE FROM access_key_authorities WHERE project_id=:destination "
                "AND key_id=:key AND holder_kind='user' AND holder_id=:second"
            ),
            {**ids, "key": destination_key},
        )
        session.commit()
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError, match="Current marking removal authority"):
            run_sealed_removal(session, item, lambda: Session(owner_engine))
        session.rollback()
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT removed_at IS NULL FROM lodge_private.sealed_requirements WHERE id=:id"
                ),
                {"id": floor["id"]},
            )
            is True
        )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_remove) SELECT tenant_id,project_id,dimension_id,id,"
                "'user',:second,true FROM access_keys WHERE id=:key"
            ),
            {**ids, "key": destination_key},
        )
        session.commit()
    with Session(owner_engine) as session:
        run_sealed_removal(session, item, lambda: Session(owner_engine))
        session.commit()
        settle_markings(owner_engine)
    with _as(engine, f) as session:
        for project, records in (
            (f.project, [ids["root"], ids["middle"]]),
            (ids["destination"], [ids["leaf"]]),
        ):

            def denied(operation):
                return set(
                    session.scalars(
                        text(
                            "SELECT target_id FROM lodge_denied_access_operations("
                            ":project,'entity',CAST(:ids AS uuid[]),:operation)"
                        ),
                        {"project": project, "ids": records, "operation": operation},
                    )
                )

            assert denied("export") == set()
            assert denied("agent") == set(records)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT assigned_by FROM lodge_private.steward_markings WHERE id=:source"), ids
            )
            is None
        )
        assert (
            session.scalar(
                text(
                    "SELECT removed_at IS NOT NULL FROM lodge_private.sealed_requirements "
                    "WHERE id=:id"
                ),
                {"id": floor["id"]},
            )
            is True
        )
