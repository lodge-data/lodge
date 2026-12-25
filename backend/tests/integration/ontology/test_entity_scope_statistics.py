"""Correlated project/tenant scopes must not be estimated as independent filters."""

import importlib

from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.tests.support.data_access import make_access_fixture


def test_scope_statistics_correct_correlated_filter_estimates(owner_engine):
    fixtures = [make_access_fixture(owner_engine, vocabulary=False) for _ in range(3)]
    try:
        with Session(owner_engine) as session:
            for fixture, count in zip(fixtures, (900, 50, 50), strict=True):
                session.add_all(
                    Entity(
                        project_id=fixture.project,
                        tenant_id=fixture.tenant,
                        entity_type="record",
                        canonical_name=f"Record {i}",
                    )
                    for i in range(count)
                )
            session.flush()
            session.execute(text("DROP STATISTICS public.st_entities_project_tenant"))
            session.execute(text("ANALYZE public.entities (project_id, tenant_id)"))
            query = "SELECT id FROM entities WHERE project_id=:p AND tenant_id=:t"
            params = {"p": fixtures[1].project, "t": fixtures[1].tenant}
            before = session.scalar(text("EXPLAIN (FORMAT JSON) " + query), params)
            expected = set(session.scalars(text(query), params))
            assert len(expected) == 50
            migration = importlib.import_module(
                "backend.migrations.versions.0875_entity_scope_statistics"
            )
            with Operations.context(MigrationContext.configure(session.connection())):
                migration.upgrade()
            after = session.scalar(text("EXPLAIN (FORMAT JSON) " + query), params)
            assert before[0]["Plan"]["Plan Rows"] < 25
            assert 40 <= after[0]["Plan"]["Plan Rows"] <= 60
            assert set(session.scalars(text(query), params)) == expected
            with Operations.context(MigrationContext.configure(session.connection())):
                migration.downgrade()
                assert (
                    session.scalar(
                        text(
                            "SELECT count(*) FROM pg_statistic_ext "
                            "WHERE stxname='st_entities_project_tenant'"
                        )
                    )
                    == 0
                )
                migration.upgrade()
                migration.upgrade()
            assert (
                session.scalar(text("EXPLAIN (FORMAT JSON) " + query), params)[0]["Plan"][
                    "Plan Rows"
                ]
                >= 40
            )
            session.rollback()
    finally:
        with owner_engine.begin() as connection:
            for fixture in fixtures:
                connection.execute(text("DELETE FROM projects WHERE id=:p"), {"p": fixture.project})
                connection.execute(
                    text("DELETE FROM users WHERE id=:u"), {"u": fixture.principal.principal_id}
                )
            connection.execute(text("ANALYZE public.entities (project_id, tenant_id)"))
