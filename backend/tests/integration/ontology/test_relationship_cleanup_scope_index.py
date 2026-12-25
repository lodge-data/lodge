"""Online scope-index replacement serves ordered cleanup pages."""

import importlib
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)


def test_cleanup_scope_index_upgrade_retry_and_downgrade(engine, monkeypatch):
    migration = importlib.import_module(
        "backend.migrations.versions.0535_relationship_cleanup_scope_cursor"
    )
    index = next(
        item
        for item in OntologyRelationshipContribution.__table__.indexes
        if item.name == migration._INDEX
    )
    assert [column.name for column in index.columns] == [
        "tenant_id",
        "projector_id",
        "write_scope",
        "id",
    ]
    isolated = create_engine(engine.url)
    schema = f"cleanup_scope_{uuid.uuid4().hex}"
    try:
        with isolated.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    "CREATE TABLE ontology_relationship_contributions "
                    "(id uuid PRIMARY KEY, tenant_id uuid, projector_id text, write_scope text)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO ontology_relationship_contributions "
                    "SELECT gen_random_uuid(), '00000000-0000-4000-8000-000000000001'::uuid, "
                    "'projector-' || (n % 100), 'scope' FROM generate_series(1, 20000) n"
                )
            )
            connection.execute(
                text(
                    f"CREATE INDEX {migration._INDEX} ON ontology_relationship_contributions "
                    "(tenant_id, projector_id, write_scope)"
                )
            )
            connection.commit()
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            with context.begin_transaction():
                migration.upgrade()
            with context.begin_transaction():
                migration.upgrade()
            connection.execute(text("ANALYZE ontology_relationship_contributions"))
            plan = connection.execute(
                text(
                    "EXPLAIN (FORMAT JSON) SELECT id FROM ontology_relationship_contributions "
                    "WHERE tenant_id='00000000-0000-4000-8000-000000000001' "
                    "AND projector_id='projector-1' AND write_scope='scope' "
                    "AND id > '00000000-0000-0000-0000-000000000000' ORDER BY id LIMIT 50"
                )
            ).scalar_one()[0]["Plan"]
            scan = plan["Plans"][0]
            assert scan["Index Name"] == migration._INDEX
            assert scan["Node Type"] in {"Index Scan", "Index Only Scan"}
            assert "id >" in scan["Index Cond"]
            connection.commit()
            with context.begin_transaction():
                migration.downgrade()
            definition = connection.execute(
                text("SELECT pg_get_indexdef(to_regclass(:name))"), {"name": migration._INDEX}
            ).scalar_one()
            assert "(tenant_id, projector_id, write_scope)" in definition
            assert (
                connection.execute(
                    text("SELECT count(*) FROM ontology_relationship_contributions")
                ).scalar_one()
                == 20000
            )
    finally:
        with isolated.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        isolated.dispose()
