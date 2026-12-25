"""Source evidence stays exact while its read index avoids payload fetches."""

import importlib
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from backend.core.ontology.logical_relationships import bundled_relationship_observations_sql
from backend.tests.integration.network.network_bundled_fixtures import _seed


def test_source_cover_migration_upgrade_retry_and_downgrade(owner_engine, monkeypatch):
    migration = importlib.import_module(
        "backend.migrations.versions.0557_source_contribution_read_cover"
    )
    schema = f"source_cover_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET search_path TO "{schema}"'))
        connection.execute(
            text("""CREATE TABLE entity_tabular_contributions (
            id uuid, tenant_id uuid, mapping_id uuid, row_key text, project_id uuid,
            project_branch_id uuid, entity_id uuid, relationship_id uuid)""")
        )
        connection.execute(
            text("""CREATE INDEX ix_entity_tabular_contrib_row
            ON entity_tabular_contributions (tenant_id,mapping_id,row_key,id)
            INCLUDE (project_id,project_branch_id)""")
        )
        connection.commit()
        context = MigrationContext.configure(connection)
        monkeypatch.setattr(migration, "op", Operations(context))
        try:
            with context.begin_transaction():
                migration.upgrade()

            def state():
                return connection.execute(
                    text("""SELECT indexrelid,
                    pg_get_indexdef(indexrelid), indisvalid FROM pg_index
                    WHERE indexrelid=to_regclass('ix_entity_tabular_contrib_row')""")
                ).one()

            upgraded = state()
            assert upgraded.indisvalid
            assert (
                "INCLUDE (project_id, project_branch_id, entity_id, relationship_id)" in upgraded[1]
            )
            with context.begin_transaction():
                migration.upgrade()
            assert state() == upgraded
            with context.begin_transaction():
                migration.downgrade()
            assert state().indisvalid
            assert "INCLUDE (project_id, project_branch_id)" in state()[1]
        finally:
            connection.rollback()
            connection.execute(text("RESET search_path"))
            connection.commit()
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            connection.commit()


def test_logical_bundle_reader_uses_index_and_source_cover_is_available(db_session, project):
    _seed(db_session, project, None)
    sql = bundled_relationship_observations_sql(
        project=":project",
        tenant=":tenant",
        branch="NULL::uuid",
        tenant_check=lambda alias: f"{alias}.tenant_id=CAST(:tenant AS uuid)",
    )
    params = {"project": project.id, "tenant": project.tenant_id}
    expected = db_session.execute(text("SELECT observation.id " + sql), params).all()
    assert expected
    # The reader can use either its entity probe or its row-covering probe;
    # both avoid a full scan. Check the covering path separately below.
    db_session.execute(text("SET LOCAL enable_seqscan=off"))
    db_session.execute(text("SET LOCAL enable_bitmapscan=off"))
    plan = db_session.execute(
        text("EXPLAIN (FORMAT JSON) SELECT observation.id " + sql), params
    ).scalar_one()

    def nodes(node):
        yield node
        for child in node.get("Plans", []):
            yield from nodes(child)

    sources = [node for node in nodes(plan[0]["Plan"]) if node.get("Alias") == "source_row"]
    assert len(sources) == 1
    assert sources[0]["Node Type"] in {"Index Scan", "Index Only Scan"}
    assert sources[0].get("Index Cond"), sources[0]

    source = db_session.execute(
        text(
            "SELECT mapping_id, row_key FROM entity_tabular_contributions "
            "WHERE entity_id IS NOT NULL LIMIT 1"
        )
    ).one()
    cover_plan = db_session.execute(
        text(
            "EXPLAIN (FORMAT JSON) SELECT project_id, project_branch_id, entity_id, "
            "relationship_id FROM entity_tabular_contributions "
            "WHERE tenant_id=:tenant AND mapping_id=:mapping AND row_key=:row_key"
        ),
        {"tenant": project.tenant_id, "mapping": source.mapping_id, "row_key": source.row_key},
    ).scalar_one()
    cover_scans = [
        node
        for node in nodes(cover_plan[0]["Plan"])
        if node.get("Relation Name") == "entity_tabular_contributions"
    ]
    assert len(cover_scans) == 1
    assert cover_scans[0]["Node Type"] in {"Index Scan", "Index Only Scan"}
    assert cover_scans[0].get("Index Cond"), cover_scans[0]
    cover_index = db_session.execute(
        text(
            "SELECT pg_get_indexdef(indexrelid), indisvalid FROM pg_index "
            "WHERE indexrelid=to_regclass('ix_entity_tabular_contrib_row')"
        )
    ).one()
    assert cover_index.indisvalid
    assert (
        "INCLUDE (project_id, project_branch_id, entity_id, relationship_id)"
        in cover_index[0]
    )
    assert sorted(db_session.execute(text("SELECT observation.id " + sql), params).all()) == sorted(
        expected
    )
