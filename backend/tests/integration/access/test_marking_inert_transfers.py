"""An inert sealed copy owns a separate authenticated removal control."""

import uuid

from alembic import command
from sqlalchemy import text
from sqlmodel import Session

from backend.migrations.legacy_marking_models import AccessMarkingAuthority
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.modules.permissions.data_access import marking_operator as operator
from backend.modules.permissions.data_access.marking_lineage import copy_marking_sources
from backend.tests.integration.access.test_marking_partial_seals import _publish
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import (
    at_access_revision,
    insert_at_revision,
    migration_config,
)
from backend.tests.support.legacy_markings import (
    legacy_assignment,
    legacy_entity,
    legacy_marking,
    readable,
)
from backend.tests.support.marking_operators import _as, settle_markings


@at_access_revision("0703")
def test_inert_sealed_copy_retains_its_own_control_after_upstream_removal(
    engine, owner_engine, access_fixture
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
        root = legacy_entity(session, f, "Inert original decision")
        target = legacy_entity(session, f, "Independent inert copy")
        saved = legacy_assignment(session, f, marking, root, sealed=True)
        output = legacy_entity(session, f, "Inert derived metadata")
        session.add(
            AssetEdge(
                tenant_id=f.tenant,
                upstream_kind="entity",
                upstream_id=root.id,
                downstream_kind="entity",
                downstream_id=output.id,
                edge_type="references",
            )
        )
        second = User(
            tenant_id=f.tenant,
            email=f"inert-review-{uuid.uuid4()}@example.test",
            display_name="Independent reviewer",
        )
        insert_at_revision(session, second)
        second_id = second.id
        for person in (actor, second_id):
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
        ids = {
            "root": root.id,
            "target": target.id,
            "source": saved.id,
            "marking": marking.id,
            "output": output.id,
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
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings "
                    "WHERE target_id=:output AND removed_at IS NULL"
                ),
                ids,
            )
            == 1
        )
    with _as(engine, f) as session:
        copy_marking_sources(
            session,
            project_id=f.project,
            kind="entity",
            source_id=ids["root"],
            target_id=ids["target"],
        )
        assert all(readable(session, identifier) for identifier in (ids["root"], ids["target"]))
        floors = operator.list_marking_sealed_requirements(session, f.project, f.marking, actor)[
            "items"
        ]
        assert len(floors) == 2 and all(row["control_only"] for row in floors)
        root_floor = next(row for row in floors if row["target_id"] == str(ids["root"]))
        copy_floor = next(row for row in floors if row["target_id"] == str(ids["target"]))
        session.commit()
        settle_markings(owner_engine)
    _publish(engine, owner_engine, f, root_floor, second_id)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.steward_markings "
                    "WHERE target_id=:output AND removed_at IS NULL"
                ),
                ids,
            )
            == 0
        )
        assert (
            session.scalar(
                text(
                    "SELECT removed_at IS NULL FROM lodge_private.steward_markings WHERE id=:source"
                ),
                {"source": copy_floor["assignment_id"]},
            )
            is True
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM access_requirement_contributions "
                    "WHERE project_id=:project "
                    "AND target_id IN(:root,:target)"
                ),
                {"project": f.project, **ids},
            )
            == 0
        )
    with _as(engine, f) as session:
        remaining = operator.list_marking_sealed_requirements(session, f.project, f.marking, actor)[
            "items"
        ]
        assert len(remaining) == 1 and remaining[0]["id"] == copy_floor["id"]
        assert remaining[0]["version"] == copy_floor["version"]
        assert remaining[0]["evidence_digest"] == copy_floor["evidence_digest"]
        assert all(readable(session, identifier) for identifier in (ids["root"], ids["target"]))
    _publish(engine, owner_engine, f, copy_floor, second_id)
    with _as(engine, f) as session:
        assert (
            operator.list_marking_sealed_requirements(session, f.project, f.marking, actor)["items"]
            == []
        )
        assert all(readable(session, identifier) for identifier in (ids["root"], ids["target"]))
    with Session(owner_engine) as session:
        result = session.execute(
            text(
                "SELECT removed_by,assigned_by FROM lodge_private.steward_markings WHERE id=:source"
            ),
            {"source": copy_floor["assignment_id"]},
        ).one()
        assert result.removed_by == second_id and result.assigned_by is None
