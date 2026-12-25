"""Human-decision lookups remain indexed without weakening tenant reads."""

import importlib

import pytest
from alembic import command
from sqlalchemy import text

from backend.models.knowledge.entity_resolution_decisions import human_decision_sql
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config

pytestmark = pytest.mark.integration


def test_human_decision_predicate_keeps_its_truth_table(owner_engine):
    migration = importlib.import_module("backend.migrations.versions.0826_human_pair_rls_index")
    query = text(
        "SELECT bool_and((" + migration._OLD_PREDICATE + ") IS NOT DISTINCT FROM ("
        + human_decision_sql() + ")) FROM "
        "(VALUES ('accepted'), ('rejected'), ('proposed'), ('superseded'), (NULL)) s(status) "
        "CROSS JOIN (VALUES (true), (false), (NULL)) p(protected) "
        "CROSS JOIN (VALUES ('auto_applied'), ('manual'), (NULL)) d(resolution_disposition)"
    )
    with owner_engine.connect() as connection:
        assert connection.scalar(query)


@at_access_revision("0825")
def test_upgrade_replaces_index_and_keeps_read_policy(engine, owner_engine, access_fixture):
    migration = importlib.import_module("backend.migrations.versions.0826_human_pair_rls_index")
    config = migration_config(owner_engine)
    # Simulate an existing installation whose index was built before 0826.
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text(f"DROP INDEX CONCURRENTLY {migration._INDEX}"))
        connection.execute(
            text(
                f"CREATE INDEX CONCURRENTLY {migration._INDEX} "
                "ON entity_resolution_decisions (project_id, pair_key) "
                f"WHERE {migration._OLD_PREDICATE}"
            )
        )
    command.upgrade(config, "0826")
    with owner_engine.connect() as connection:
        predicate, valid, row_security, read_policy = connection.execute(
            text(
                "SELECT pg_get_expr(i.indpred, i.indrelid), i.indisvalid, c.relrowsecurity, "
                "EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname='public' "
                "AND p.tablename=c.relname AND p.policyname='lodge_tenant_isolation') "
                "FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid "
                "WHERE i.indexrelid=to_regclass(:name)"
            ),
            {"name": migration._INDEX},
        ).one()
    assert valid and row_security and read_policy
    assert "ARRAY[" not in predicate
    with engine.begin() as connection:
        connection.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(
            connection.execute(
                text(
                    "EXPLAIN SELECT id FROM entity_resolution_decisions "
                    "WHERE project_id=:project AND pair_key='test' AND " + human_decision_sql()
                ),
                {"project": access_fixture.project},
            ).scalars()
        )
    assert migration._INDEX in plan
    command.downgrade(config, "0825")
    with owner_engine.connect() as connection:
        assert "ARRAY[" in connection.scalar(
            text("SELECT pg_get_expr(indpred, indrelid) FROM pg_index "
                 "WHERE indexrelid=to_regclass(:name)"),
            {"name": migration._INDEX},
        )
