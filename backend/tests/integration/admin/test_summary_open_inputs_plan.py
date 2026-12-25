"""The open-input proof avoids enumerating unrelated access tuples."""

from __future__ import annotations

import time

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_open_proof_avoids_materializing_unreferenced_tuples(owner_engine, access_fixture):
    project, tenant = access_fixture.project, access_fixture.tenant
    with Session(owner_engine) as session:
        # These synthetic tuples have no record inputs. The proof must still
        # check all protected tables, but it need not enumerate every tuple first.
        session.execute(text("ALTER TABLE access_tuples DISABLE TRIGGER USER"))
        try:
            session.execute(
                text(
                    "INSERT INTO access_tuples (project_id, tenant_id, fingerprint, markings) "
                    "SELECT :project, :tenant, :prefix || n, ARRAY[md5(:prefix || n)::uuid] "
                    "FROM generate_series(1, 10000) n"
                ),
                {"project": project, "tenant": tenant, "prefix": f"plan-{project}-"},
            )
        finally:
            session.execute(text("ALTER TABLE access_tuples ENABLE TRIGGER USER"))
        session.execute(text("ANALYZE access_tuples"))
        definition = session.execute(
            text(
                "SELECT pg_get_functiondef('public.lodge_summary_inputs_open(uuid)'::regprocedure)"
            )
        ).scalar_one()
        assert definition.count("WITH tuples AS NOT MATERIALIZED") == 1
        baseline = definition.replace(
            "public.lodge_summary_inputs_open(p_project uuid)",
            "pg_temp.lodge_summary_inputs_materialized(p_project uuid)",
        ).replace("WITH tuples AS NOT MATERIALIZED", "WITH tuples AS MATERIALIZED")
        assert baseline != definition
        session.connection().exec_driver_sql(baseline)
        session.execute(text("SET LOCAL statement_timeout = '5s'"))
        timings = {"materialized": [], "optimized": []}
        for kind in ("materialized", "optimized", "optimized", "materialized"):
            function = (
                "pg_temp.lodge_summary_inputs_materialized"
                if kind == "materialized"
                else "public.lodge_summary_inputs_open"
            )
            started = time.perf_counter()
            assert session.execute(
                text(f"SELECT {function}(:project)"), {"project": project}
            ).scalar_one()
            timings[kind].append(time.perf_counter() - started)
        assert min(timings["optimized"]) < min(timings["materialized"]) * 0.5 + 0.01, timings


def test_optimized_proof_still_rejects_restricted_relationships(
    engine, owner_engine, access_fixture
):
    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.knowledge.entities import Entity, EntityRelationship
    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

    fixture = access_fixture
    with Session(owner_engine) as session:
        source = Entity(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            entity_type="person",
            canonical_name="Source",
        )
        target = Entity(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            entity_type="team",
            canonical_name="Target",
        )
        session.add_all([source, target])
        session.flush()
        edge = EntityRelationship(
            project_id=fixture.project,
            tenant_id=fixture.tenant,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="member_of",
            review_status="accepted",
        )
        session.add(edge)
        session.flush()
        edge_id = edge.id
        requirement = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.commit()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert session.execute(
            text("SELECT lodge_summary_inputs_open(:p)"), {"p": fixture.project}
        ).scalar_one()
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE entity_relationships SET own_access_tuple_id=:t WHERE id=:id"),
            {"t": requirement, "id": edge_id},
        )
        session.commit()
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert not session.execute(
            text("SELECT lodge_summary_inputs_open(:p)"), {"p": fixture.project}
        ).scalar_one()
