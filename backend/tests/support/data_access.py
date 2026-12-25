"""Project fixtures shared by data access integration probes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import insert, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.projects.projects import Project


@dataclass
class AccessFixture:
    tenant: uuid.UUID | None
    project: uuid.UUID
    dimension: uuid.UUID
    first: uuid.UUID
    second: uuid.UUID
    marking: uuid.UUID
    principal: AccessPrincipal


def make_access_fixture(
    owner_engine: Engine, *, legacy: bool = False, vocabulary: bool = True
) -> AccessFixture:
    tenant, dimension, marking_dimension, first, second, marking = (uuid.uuid4() for _ in range(6))
    if legacy:
        tenant = None
    with Session(owner_engine) as session:
        if tenant is not None:
            session.execute(
                text(
                    "INSERT INTO tenants (id,name,slug,status,settings_json,created_at,updated_at) "
                    "VALUES (:id,:slug,:slug,'active','{}',now(),now())"
                ),
                {"id": tenant, "slug": f"access-{tenant.hex}"},
            )
        user_id = uuid.uuid4()
        # Core INSERT omits unset nullable fields added after the historical
        # revision under test, while retaining the model's required defaults.
        session.execute(
            insert(User.__table__).values(
                id=user_id,
                tenant_id=tenant,
                email=f"access-{uuid.uuid4().hex}@example.test",
                display_name="Access reader",
            )
        )
        project = Project(name="Access isolation probe", owner_id=user_id, tenant_id=tenant)
        session.add(project)
        session.flush()
        fixture = AccessFixture(
            tenant,
            project.id,
            dimension,
            first,
            second,
            marking,
            AccessPrincipal("user", str(user_id)),
        )
        if not vocabulary:
            session.commit()
            return fixture
        for ident, kind, key in (
            (dimension, "scope", "athlete"),
            (marking_dimension, "marking", "sensitivity"),
        ):
            session.execute(
                text(
                    "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                    "VALUES (:id, :tenant, :project, :kind, :key, :key)"
                ),
                {"id": ident, "tenant": tenant, "project": project.id, "kind": kind, "key": key},
            )
        for ident, dim, value in (
            (first, dimension, "first"),
            (second, dimension, "second"),
            (marking, marking_dimension, "private"),
        ):
            session.execute(
                text(
                    "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
                    "VALUES (:id, :tenant, :project, :dimension, :value, :value)"
                ),
                {
                    "id": ident,
                    "tenant": tenant,
                    "project": project.id,
                    "dimension": dim,
                    "value": value,
                },
            )
        session.commit()
    return fixture


@pytest.fixture
def access_fixture(owner_engine: Engine, request):
    fixture = make_access_fixture(owner_engine, legacy=getattr(request, "param", None) == "legacy")
    try:
        yield fixture
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_rules WHERE project_id=:p"), {"p": fixture.project}
            )
            connection.execute(
                text(
                    "DELETE FROM asset_edges WHERE upstream_id IN ("
                    "SELECT id FROM entities WHERE project_id = :p) OR downstream_id IN ("
                    "SELECT id FROM entities WHERE project_id = :p)"
                ),
                {"p": fixture.project},
            )
            for collection in connection.execute(
                text("SELECT table_name FROM vector_access_collections")
            ).scalars():
                quoted = connection.dialect.identifier_preparer.quote(collection)
                connection.execute(
                    text(f"DELETE FROM {quoted} WHERE project_id = :p"),
                    {"p": fixture.project},
                )
            connection.execute(
                text("DELETE FROM documents WHERE project_id = :p"), {"p": fixture.project}
            )
            connection.execute(
                text("DELETE FROM entity_relationships WHERE project_id = :p"),
                {"p": fixture.project},
            )
            connection.execute(
                text("DELETE FROM entities WHERE project_id = :p"), {"p": fixture.project}
            )
            connection.execute(
                text("DELETE FROM principal_visible_tuples WHERE project_id = :p"),
                {"p": fixture.project},
            )
            connection.execute(
                text("DELETE FROM access_principal_grants WHERE project_id = :p"),
                {"p": fixture.project},
            )
            for table in (
                "lodge_private.pipeline_snapshot_evidence",
                "lodge_private.steward_markings",
                "lodge_private.marking_operator_audit",
                "lodge_private.sealed_requirements",
                "lodge_private.operation_rule_contributions",
                "lodge_private.history_operation_requirements",
                "lodge_private.classification_instance_effects",
                "lodge_private.property_rule_contributions",
                "lodge_private.access_record_holds",
                "access_column_requirements",
                "access_work",
                "access_rules",
                "access_key_authorities",
                "access_principal_links",
                "access_requirement_contributions",
            ):
                # Newer tables are absent while a test has migrated the schema back.
                if connection.scalar(text("SELECT to_regclass(:name)"), {"name": table}):
                    connection.execute(
                        text(f"DELETE FROM {table} WHERE project_id = :p"), {"p": fixture.project}
                    )
            connection.execute(
                text("DELETE FROM access_tuples WHERE project_id = :p"), {"p": fixture.project}
            )
            connection.execute(
                text("DELETE FROM access_keys WHERE project_id = :p"), {"p": fixture.project}
            )
            connection.execute(
                text("DELETE FROM access_dimensions WHERE project_id = :p"), {"p": fixture.project}
            )
            connection.execute(text("DELETE FROM projects WHERE id = :p"), {"p": fixture.project})
            connection.execute(
                text("DELETE FROM domain_events WHERE actor_id=:u"),
                {"u": fixture.principal.principal_id},
            )
            connection.execute(
                text("DELETE FROM users WHERE id = :u"), {"u": fixture.principal.principal_id}
            )
            if fixture.tenant is not None:
                connection.execute(text("DELETE FROM tenants WHERE id=:t"), {"t": fixture.tenant})


def hold_table(
    owner_engine: Engine, project: uuid.UUID, table_id: uuid.UUID, *, held: bool
) -> None:
    """Hold or release a table as the access worker does while it classifies a fresh write."""
    hold_record(owner_engine, project, "datatable", table_id, held=held)


def hold_record(
    owner_engine: Engine, project: uuid.UUID, kind: str, record_id: uuid.UUID, *, held: bool
) -> None:
    """Hold or release any governed record, as ``hold_table`` does a table."""
    with Session(owner_engine) as session:
        if held:
            session.execute(
                text(
                    "INSERT INTO lodge_private.access_record_holds(project_id,target_kind,"
                    "target_id,source_kind,operations) VALUES(:p,:kind,:t,'maintenance',"
                    "ARRAY['read','write','export','embed','agent','aggregate'])"
                ),
                {"p": project, "kind": kind, "t": record_id},
            )
        else:
            session.execute(
                text(
                    "DELETE FROM lodge_private.access_record_holds "
                    "WHERE project_id=:p AND target_kind=:kind AND target_id=:t"
                ),
                {"p": project, "kind": kind, "t": record_id},
            )
        session.commit()
