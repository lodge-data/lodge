"""Invoice DDL survives a failed concurrent build without accepting schema drift."""

import importlib
import uuid
from collections.abc import Iterator
from types import ModuleType

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError


@pytest.fixture
def migration_db(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Connection, MigrationContext, ModuleType]]:
    engine = create_engine(database_url)
    schema = f"invoice_retry_{uuid.uuid4().hex}"
    migration = importlib.import_module("backend.migrations.versions.0583_tenant_invoices")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(text("CREATE TABLE tenants (id uuid PRIMARY KEY)"))
            connection.execute(
                text("CREATE TABLE usage_admissions (started_at timestamptz, actual bigint)")
            )
            connection.execute(
                text("INSERT INTO usage_admissions VALUES (now(), NULL), (now(), NULL)")
            )
            connection.commit()
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            yield connection, context, migration
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


def test_retry_preserves_committed_tables_and_repairs_failed_index(
    migration_db: tuple[Connection, MigrationContext, ModuleType],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection, context, migration = migration_db
    create_index = migration.op.create_index

    def fail_build(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        # Let PostgreSQL really fail a concurrent build after the table DDL
        # commits, leaving the same invalid-index state as an interrupted build.
        kwargs["unique"] = True
        return create_index(*args, **kwargs)

    monkeypatch.setattr(migration.op, "create_index", fail_build)
    with pytest.raises(IntegrityError):
        with context.begin_transaction():
            migration.upgrade()
    assert (
        connection.execute(
            text(
                "SELECT indisvalid FROM pg_index WHERE indexrelid = "
                "to_regclass('ix_usage_admission_unsettled')"
            )
        ).scalar_one()
        is False
    )
    table_oids = connection.execute(
        text("SELECT 'tenant_invoices'::regclass::oid, 'usage_allowance_alerts'::regclass::oid")
    ).one()
    connection.execute(text("INSERT INTO tenants VALUES ('00000000-0000-4000-8000-000000000001')"))
    connection.execute(
        text(
            "INSERT INTO tenant_invoices VALUES (gen_random_uuid(), "
            "'00000000-0000-4000-8000-000000000001', '2026-08-01', '2026-09-01', "
            "'finalized', 123, '[{\"evidence\":\"retained\"}]', '[]', now(), now(), 'operator')"
        )
    )
    connection.execute(
        text(
            "INSERT INTO usage_allowance_alerts VALUES "
            "('00000000-0000-4000-8000-000000000001', 'tokens', '2026-08-01', 80, now())"
        )
    )
    before = connection.execute(text("SELECT row_to_json(i) FROM tenant_invoices i")).scalar_one()
    alert = connection.execute(
        text("SELECT row_to_json(a) FROM usage_allowance_alerts a")
    ).scalar_one()
    connection.commit()
    monkeypatch.setattr(migration.op, "create_index", create_index)
    for _ in range(2):
        with context.begin_transaction():
            migration.upgrade()
        assert (
            connection.execute(
                text(
                    "SELECT indisvalid AND indisready AND NOT indisunique FROM pg_index "
                    "WHERE indexrelid = to_regclass('ix_usage_admission_unsettled')"
                )
            ).scalar_one()
            is True
        )
        assert (
            connection.execute(
                text(
                    "SELECT 'tenant_invoices'::regclass::oid, "
                    "'usage_allowance_alerts'::regclass::oid"
                )
            ).one()
            == table_oids
        )
        assert (
            connection.execute(text("SELECT row_to_json(i) FROM tenant_invoices i")).scalar_one()
            == before
        )
        assert (
            connection.execute(
                text("SELECT row_to_json(a) FROM usage_allowance_alerts a")
            ).scalar_one()
            == alert
        )
        connection.commit()


@pytest.mark.parametrize(
    "alteration",
    [
        "ALTER TABLE tenant_invoices ALTER COLUMN status TYPE varchar(32)",
        "ALTER TABLE tenant_invoices ALTER COLUMN total_microusd DROP NOT NULL",
        "ALTER TABLE tenant_invoices ALTER COLUMN status SET DEFAULT 'draft'",
        "ALTER TABLE tenant_invoices DROP CONSTRAINT tenant_invoices_pkey",
        "ALTER TABLE tenant_invoices DROP CONSTRAINT uq_tenant_invoice_period",
        "ALTER TABLE tenant_invoices DROP CONSTRAINT tenant_invoices_tenant_id_fkey",
        "ALTER TABLE tenant_invoices DROP CONSTRAINT ck_tenant_invoice_status",
        "ALTER TABLE tenant_invoices DROP CONSTRAINT ck_tenant_invoice_status; "
        "ALTER TABLE tenant_invoices ADD CONSTRAINT ck_tenant_invoice_status CHECK (true)",
        "ALTER TABLE usage_allowance_alerts DROP COLUMN sent_at",
    ],
)
def test_retry_rejects_schema_drift(
    migration_db: tuple[Connection, MigrationContext, ModuleType], alteration: str
) -> None:
    connection, context, migration = migration_db
    with context.begin_transaction():
        migration.upgrade()
    connection.execute(text(alteration))
    connection.commit()
    with pytest.raises(RuntimeError, match="migration 0583 cannot resume: incompatible"):
        with context.begin_transaction():
            migration.upgrade()


def test_fresh_upgrade_downgrade_and_upgrade(
    migration_db: tuple[Connection, MigrationContext, ModuleType],
) -> None:
    connection, context, migration = migration_db
    for action in (migration.upgrade, migration.downgrade, migration.upgrade):
        with context.begin_transaction():
            action()
    assert connection.execute(text("SELECT to_regclass('tenant_invoices')")).scalar_one()
