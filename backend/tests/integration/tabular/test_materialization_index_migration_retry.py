"""Pending production index migrations recover real failed concurrent builds."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from backend.core.db.migration_timeouts import install_migration_timeouts


@pytest.mark.parametrize(
    ("module_name", "table_name", "index_name", "columns", "seed", "duplicate_column"),
    [
        (
            "0518_identifier_claim_mapping_cleanup_index",
            "entity_identifier_claims",
            "ix_id_claims_active_tabular_mapping_cleanup",
            "id uuid, project_id uuid, tenant_id uuid, project_branch_id uuid, "
            "entity_type_name text, metadata_json jsonb, revoked_at timestamptz",
            "INSERT INTO entity_identifier_claims (id, entity_type_name) "
            "SELECT gen_random_uuid(), 'person' FROM generate_series(1, 2)",
            "entity_type_name",
        ),
        (
            "0520_relationship_assertion_cleanup_index",
            "tabular_relationship_assertions",
            "ix_tabular_rel_assertion_branch_relationship",
            "id uuid, branch_scope_id uuid, relationship_id uuid, assertion_id uuid, "
            "entity_tabular_contribution_id uuid, project_branch_id uuid",
            "INSERT INTO tabular_relationship_assertions (id, branch_scope_id) "
            "SELECT gen_random_uuid(), '00000000-0000-4000-8000-000000000001'::uuid "
            "FROM generate_series(1, 2)",
            "branch_scope_id",
        ),
        (
            "0529_canonical_jsonb_fingerprint",
            "ontology_property_provenance",
            "uq_ontology_property_prov_tabular_entity_property",
            "id uuid, entity_tabular_contribution_id uuid, property_name text, "
            "target_kind varchar(64), created_at timestamptz, updated_at timestamptz",
            "INSERT INTO ontology_property_provenance "
            "SELECT gen_random_uuid(), '00000000-0000-4000-8000-000000000001'::uuid, "
            "'score', 'entity_property', now(), now() FROM generate_series(1, 2)",
            "property_name",
        ),
    ],
)
def test_failed_index_is_repaired_and_upgrade_is_retry_safe(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    module_name: str,
    table_name: str,
    index_name: str,
    columns: str,
    seed: str,
    duplicate_column: str,
) -> None:
    migration = importlib.import_module(f"backend.migrations.versions.{module_name}")
    # Use a distinct connection pool so timeout hooks cannot affect other tests.
    migration_engine = create_engine(engine.url)
    install_migration_timeouts(migration_engine)
    schema = f"migration_retry_{uuid.uuid4().hex}"
    observed_timeouts: list[tuple[str, str]] = []
    index_statements: list[str] = []

    @event.listens_for(migration_engine, "after_cursor_execute")
    def observe_ddl(connection, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        if "INDEX CONCURRENTLY" in statement.upper():
            index_statements.append(statement)
            cursor.execute("SHOW lock_timeout")
            lock_timeout = cursor.fetchone()[0]
            cursor.execute("SHOW statement_timeout")
            observed_timeouts.append((lock_timeout, cursor.fetchone()[0]))

    try:
        with migration_engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(text(f"CREATE TABLE {table_name} ({columns})"))
            connection.execute(text(seed))
            connection.commit()
            # PostgreSQL itself leaves this named, invalid index after failure.
            with connection.execution_options(isolation_level="AUTOCOMMIT"):
                with pytest.raises(IntegrityError):
                    connection.execute(
                        text(
                            f"CREATE UNIQUE INDEX CONCURRENTLY {index_name} "
                            f"ON {table_name} ({duplicate_column})"
                        )
                    )
        with migration_engine.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            assert (
                connection.execute(
                    text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:name)"),
                    {"name": index_name},
                ).scalar_one()
                is False
            )
            connection.commit()
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            with context.begin_transaction():
                migration.upgrade()
            state = connection.execute(
                text(
                    "SELECT indexrelid, indisvalid AND indisready FROM pg_index "
                    "WHERE indexrelid = to_regclass(:name)"
                ),
                {"name": index_name},
            ).one()
            assert state[1] is True
            definition = connection.execute(
                text(
                    "SELECT json_build_object('expr', pg_get_expr(indpred, indrelid), "
                    "'definition', pg_get_indexdef(indexrelid), "
                    "'unique', indisunique, 'table', indrelid::regclass::text, "
                    "'columns', (SELECT array_agg(a.attname::text ORDER BY p.ordinality) "
                    "FROM unnest(indkey) WITH ORDINALITY p(attnum, ordinality) "
                    "JOIN pg_attribute a ON a.attrelid = indrelid AND a.attnum = p.attnum)) "
                    "FROM pg_index "
                    "WHERE indexrelid = to_regclass(:name)"
                ),
                {"name": index_name},
            ).scalar_one()
            expected_columns = {
                "0518": ["project_id", "tenant_id", "project_branch_id", "entity_type_name", "id"],
                "0520": [
                    "branch_scope_id",
                    "relationship_id",
                    "assertion_id",
                    "entity_tabular_contribution_id",
                    "project_branch_id",
                ],
                "0529": ["entity_tabular_contribution_id", "property_name", "target_kind"],
            }
            # Expression keys have attnum=0 and are absent from pg_attribute.
            assert definition["columns"] == expected_columns[module_name[:4]]
            assert definition["unique"] is module_name.startswith("0529")
            if module_name.startswith("0518"):
                assert "(metadata_json ->> 'mapping_id'::text)" in definition["definition"]
                assert "revoked_at IS NULL" in definition["expr"]
                assert "tabular_mapping.identity_resolution.backfill" in definition["expr"]
            elif module_name.startswith("0520"):
                assert definition["expr"] is None
            connection.commit()
            with context.begin_transaction():
                migration.upgrade()
            assert (
                connection.execute(
                    text("SELECT to_regclass(:name)::oid"), {"name": index_name}
                ).scalar_one()
                == state[0]
            ), (definition, index_statements)
            assert observed_timeouts
            assert all(pair == ("5s", "30min") for pair in observed_timeouts)
            if module_name.startswith("0529"):
                assert (
                    connection.execute(
                        text("SELECT count(*) FROM ontology_property_provenance")
                    ).scalar_one()
                    == 1
                )
                assert (
                    connection.execute(
                        text("SELECT count(*) FROM ontology_property_provenance_dedup_archive")
                    ).scalar_one()
                    == 1
                )
    finally:
        with migration_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        migration_engine.dispose()


@pytest.mark.parametrize("concurrent_change", ["insert", "update"])
def test_provenance_dedupe_never_deletes_unarchived_concurrent_evidence(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, concurrent_change: str
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0529_canonical_jsonb_fingerprint"
    )
    migration_engine = create_engine(engine.url)
    install_migration_timeouts(migration_engine)
    schema = f"migration_race_{uuid.uuid4().hex}"
    first_id, second_id, new_id, contribution_id = sorted(uuid.uuid4() for _ in range(4))
    inserted = False

    @event.listens_for(migration_engine, "before_cursor_execute")
    def change_after_archive(connection, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        nonlocal inserted
        if inserted or "DELETE FROM ontology_property_provenance AS p" not in statement:
            return
        inserted = True
        with migration_engine.begin() as writer:
            writer.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            writer.execute(text("SET LOCAL statement_timeout = '5s'"))
            if concurrent_change == "insert":
                writer.execute(
                    text(
                        "INSERT INTO ontology_property_provenance "
                        "SELECT :id, entity_tabular_contribution_id, property_name, target_kind, "
                        "created_at, updated_at, evidence FROM ontology_property_provenance "
                        "WHERE id = :first_id"
                    ),
                    {"id": new_id, "first_id": first_id},
                )
            else:
                writer.execute(
                    text(
                        "UPDATE ontology_property_provenance SET evidence = "
                        "'{\"new_evidence\": true}'::jsonb WHERE id = :id"
                    ),
                    {"id": second_id},
                )

    try:
        with migration_engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    "CREATE TABLE ontology_property_provenance (id uuid PRIMARY KEY, "
                    "entity_tabular_contribution_id uuid, property_name text, "
                    "target_kind varchar(64), "
                    "created_at timestamptz, updated_at timestamptz, evidence jsonb)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO ontology_property_provenance VALUES "
                    "(:id, :contribution, 'score', 'entity_property', "
                    "'2026-01-01'::timestamptz, '2026-01-01'::timestamptz, '{}'::jsonb)"
                ),
                [
                    {"id": row_id, "contribution": contribution_id}
                    for row_id in (first_id, second_id)
                ],
            )
        with migration_engine.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            with pytest.raises(RuntimeError, match="duplicate cleanup did not converge"):
                with context.begin_transaction():
                    migration.upgrade()
            rows = connection.execute(
                text("SELECT id, evidence FROM ontology_property_provenance ORDER BY id")
            ).all()
            assert inserted
            assert len(rows) == (3 if concurrent_change == "insert" else 2)
            if concurrent_change == "update":
                assert dict(rows)[second_id] == {"new_evidence": True}
    finally:
        with migration_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        migration_engine.dispose()
