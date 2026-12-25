"""Shared vocabulary must remain safe and inexpensive in summary access proofs."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_shared_tuple_from_another_project_keeps_summary_proof_closed(
    engine, owner_engine, access_fixture
):
    fixture = access_fixture
    with Session(owner_engine) as session:
        target = Project(
            name="Shared summary target",
            tenant_id=fixture.tenant,
            owner_id=uuid.UUID(fixture.principal.principal_id),
        )
        foreign_target = Project(
            name="Different tenant summary target",
            tenant_id=uuid.uuid4(),
            owner_id=uuid.UUID(fixture.principal.principal_id),
        )
        entity = Entity(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            entity_type="person",
            canonical_name="Protected",
        )
        session.add_all([target, foreign_target, entity])
        session.flush()
        requirement = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:entity"),
            {"tuple": requirement, "entity": entity.id},
        )
        target_id, foreign_id = target.id, foreign_target.id
        foreign_tenant = foreign_target.tenant_id
        session.commit()

    def open_for(project, tenant):
        with tenant_scope(tenant), principal_scope(fixture.principal), Session(engine) as session:
            return session.scalar(text("SELECT lodge_summary_inputs_open(:p)"), {"p": project})

    try:
        assert open_for(fixture.project, fixture.tenant) is False
        assert open_for(target_id, fixture.tenant) is True
        with Session(owner_engine) as session:
            session.execute(
                text(
                    "INSERT INTO lodge_private.access_shared_tuple_projects(project_id) "
                    "VALUES (:p), (:q)"
                ),
                {"p": target_id, "q": foreign_id},
            )
            session.commit()
        assert open_for(target_id, fixture.tenant) is False
        assert open_for(foreign_id, foreign_tenant) is True
        assert open_for(target_id, foreign_tenant) is False
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM projects WHERE id IN (:p, :q)"),
                {"p": target_id, "q": foreign_id},
            )


def test_shared_scope_proof_reuses_scope_checks(owner_engine, access_fixture):
    import importlib
    import time

    original = importlib.import_module("backend.migrations.versions.0832_summary_shared_scope")
    current = importlib.import_module("backend.migrations.versions.0870_governing_tuple_index")
    fixture = access_fixture
    with Session(owner_engine) as session:
        target = Project(
            name="Scope benchmark target",
            tenant_id=uuid.uuid4(),
            owner_id=uuid.UUID(fixture.principal.principal_id),
        )
        entity = Entity(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            entity_type="person",
            canonical_name="Scope benchmark",
        )
        session.add_all([target, entity])
        session.flush()
        session.execute(text("ALTER TABLE access_tuples DISABLE TRIGGER USER"))
        session.execute(text("ALTER TABLE ontology_property_values DISABLE TRIGGER USER"))
        session.execute(
            text(
                "INSERT INTO access_tuples(id, project_id, tenant_id, fingerprint, markings) "
                "SELECT md5(:prefix || n)::uuid, :project, :tenant, :prefix || n, "
                "ARRAY[md5(:prefix || n)::uuid] FROM generate_series(1, 4000) n"
            ),
            {"prefix": str(fixture.project), "project": fixture.project, "tenant": fixture.tenant},
        )
        session.execute(
            text(
                "INSERT INTO ontology_property_values(id, created_at, updated_at, tenant_id, "
                "project_id, target_kind, entity_id, property_name, raw_text, access_tuple_id) "
                "SELECT gen_random_uuid(), now(), now(), :tenant, :project, 'entity', :entity, "
                "'p' || n, '', md5(:prefix || (1 + n % 4000))::uuid "
                "FROM generate_series(1, 8000) n"
            ),
            {
                "prefix": str(fixture.project),
                "project": fixture.project,
                "tenant": fixture.tenant,
                "entity": entity.id,
            },
        )
        session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        session.execute(text("ALTER TABLE ontology_property_values ENABLE TRIGGER USER"))
        session.execute(text("ALTER TABLE access_tuples ENABLE TRIGGER USER"))
        session.execute(
            text("INSERT INTO lodge_private.access_shared_tuple_projects(project_id) VALUES (:p)"),
            {"p": target.id},
        )
        session.execute(text("ANALYZE access_tuples"))
        session.execute(text("ANALYZE ontology_property_values"))
        definition = session.scalar(
            text(
                "SELECT pg_get_functiondef('public.lodge_summary_inputs_open(uuid)'::regprocedure)"
            )
        )
        assert definition.count(current._SUMMARY[1]) == 1
        prior = definition.replace(
            "public.lodge_summary_inputs_open(p_project uuid)",
            "pg_temp.summary_inputs_prior(p_project uuid)",
        ).replace(current._SUMMARY[1], original._OLD)
        session.connection().exec_driver_sql(prior)
        timings = {"prior": [], "current": []}
        for kind in ("prior", "current", "current", "prior"):
            function = (
                "pg_temp.summary_inputs_prior" if kind == "prior" else "lodge_summary_inputs_open"
            )
            started = time.perf_counter()
            assert session.scalar(text(f"SELECT {function}(:p)"), {"p": target.id}) is True
            timings[kind].append(time.perf_counter() - started)
        assert min(timings["current"]) < min(timings["prior"]) * 0.6 + 0.01, timings
        session.rollback()


@pytest.mark.parametrize("access_fixture", ["legacy"], indirect=True)
def test_tenantless_project_still_rejects_protected_inputs(engine, owner_engine, access_fixture):
    fixture = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=fixture.project,
            tenant_id=None,
            entity_type="person",
            canonical_name="Protected legacy record",
        )
        session.add(entity)
        session.flush()
        requirement = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:entity"),
            {"tuple": requirement, "entity": entity.id},
        )
        session.commit()
    with tenant_scope(None), principal_scope(fixture.principal), Session(engine) as session:
        assert session.scalar(
            text("SELECT lodge_summary_inputs_open(:p)"), {"p": fixture.project}
        ) is False
