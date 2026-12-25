"""Migration refuses corrupt ownership and maps same-tenant sources per destination project."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.migrations.legacy_marking_models import AccessMarkingAuthority
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tenants.tenants import Tenant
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
)
from backend.tests.support.marking_operators import _as


@pytest.mark.parametrize("invalid", ["foreign_authority", "unknown_schema_marking"])
@at_access_revision("0703")
def test_invalid_legacy_ownership_rolls_back_the_entire_conversion(
    owner_engine, access_fixture, invalid
):
    f = access_fixture
    with Session(owner_engine) as session:
        marking = legacy_marking(session, f)
        if invalid == "foreign_authority":
            tenant = Tenant(name="Other organization", slug=f"other-{uuid.uuid4()}")
            insert_at_revision(session, tenant)
            stranger = User(
                tenant_id=tenant.id,
                email=f"other-{uuid.uuid4()}@example.test",
                display_name="Other operator",
            )
            insert_at_revision(session, stranger)
            session.add(
                AccessMarkingAuthority(
                    tenant_id=f.tenant, marking_id=marking.id, user_id=stranger.id, may_remove=True
                )
            )
        else:
            session.add(
                DataTable(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    display_name="Unresolved schema label",
                    pg_table_name=f"legacy_{uuid.uuid4().hex}",
                    columns=[{"name": "Secret", "access_markings": [str(uuid.uuid4())]}],
                )
            )
        session.flush()
        identifier = marking.id
        before = session.scalar(
            text("SELECT to_jsonb(m) FROM access_markings m WHERE id=:id"), {"id": identifier}
        )
        session.commit()
    with pytest.raises(DBAPIError, match="foreign ownership|same-project vocabulary"):
        command.upgrade(migration_config(owner_engine), "0704")
    with Session(owner_engine) as session:
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == "0703"
        # The empty tables are committed preparation; no decision was converted into them.
        for table in ("legacy_marking_keys", "marking_source_provenance", "steward_markings"):
            assert session.scalar(text(f"SELECT count(*) FROM lodge_private.{table}")) == 0
        assert (
            session.scalar(
                text("SELECT to_jsonb(m) FROM access_markings m WHERE id=:id"), {"id": identifier}
            )
            == before
        )


@at_access_revision("0703")
def test_same_tenant_cross_project_derivation_uses_destination_key_and_preserves_source_truth(
    engine,
    owner_engine,
    access_fixture,
):
    f = access_fixture
    with Session(owner_engine) as session:
        marking = legacy_marking(
            session,
            f,
            blocks_read=False,
            blocks_export=False,
            blocks_embed=False,
            blocks_agent=True,
            blocks_aggregate=False,
            sealed_by_default=True,
        )
        project = Project(
            tenant_id=f.tenant,
            owner_id=uuid.UUID(f.principal.principal_id),
            name="Destination project",
        )
        session.add(project)
        session.flush()
        root = legacy_entity(session, f)
        child = legacy_entity(session, f, project=project.id)
        source = legacy_assignment(session, f, marking, root, sealed=True)
        edge = AssetEdge(
            tenant_id=f.tenant,
            upstream_kind="entity",
            upstream_id=root.id,
            downstream_kind="entity",
            downstream_id=child.id,
            edge_type="derived_from",
        )
        session.add(edge)
        session.flush()
        robot = legacy_assignment(
            session,
            f,
            marking,
            child,
            sealed=True,
            origin="derived",
            parent_assignment_id=source.id,
            source_edge_id=edge.id,
        )
        values = {"child": child.id, "robot": robot.id, "destination": project.id}
        marking_id = marking.id
        session.commit()
    command.upgrade(migration_config(owner_engine), "0704")
    with Session(owner_engine) as session:
        origin = converted_keys(session, f, marking_id)["sealed_key"]
        destination = session.scalar(
            text(
                "SELECT sealed_key FROM lodge_private.legacy_marking_keys "
                "WHERE project_id=:destination AND marking_id=:marking"
            ),
            {**values, "marking": marking_id},
        )
        assert origin != destination
        actual = session.execute(
            text(
                "SELECT a.project_id,a.key_id,a.assigned_by,t.project_id,t."
                "markings FROM lodge_private.steward_markings a JOIN "
                "lodge_private.operation_rule_contributions c ON "
                "c.source_id=a.id JOIN access_tuples t ON t.id=c.tuple_id "
                "WHERE a.id=:robot"
            ),
            values,
        ).one()
        assert actual == (
            values["destination"],
            destination,
            None,
            values["destination"],
            [destination],
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.sealed_requirements WHERE target_id=:child"
                ),
                values,
            )
            == 0
        )
    with _as(engine, f) as session:
        assert session.execute(
            text(
                "SELECT target_id FROM "
                "lodge_denied_access_operations(:destination,'entity',ARRAY"
                "[CAST(:child AS uuid)],'agent')"
            ),
            values,
        ).scalars().all() == [values["child"]]
