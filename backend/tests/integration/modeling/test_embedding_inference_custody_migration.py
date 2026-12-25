"""Nullable vector custody upgrades online, resumes safely, and reverses cleanly."""

import importlib
import threading
import time

import pytest
from alembic import command
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from backend.migrations.model_serving_schema_custody import serving_schema_definition
from backend.tests.support.historical_access import database_at_revision, migration_config

pytestmark = pytest.mark.integration
revision = importlib.import_module(
    "backend.migrations.versions.0754a_entity_embedding_inference_custody"
)
_TABLE = "public.entity_embeddings"
_INDEX = "public.ix_entity_embeddings_inference_request"


@pytest.fixture
def custody_database_url(database_url):
    """The schema this revision completed; later ones rewrite the functions it installs."""
    with database_at_revision(database_url, "0754b") as owner:
        yield owner.url.render_as_string(hide_password=False)


def _run(owner, monkeypatch, method="upgrade", backend=None, *, restore_active=False):
    with owner.connect() as connection:
        if backend is not None:
            backend.append(
                connection.execute(
                    text(
                        "SELECT pg_backend_pid(),backend_start FROM pg_stat_activity "
                        "WHERE pid=pg_backend_pid()"
                    )
                ).one()
            )
            connection.commit()
        context = MigrationContext.configure(connection)
        with context.begin_transaction():
            monkeypatch.setattr(revision, "op", Operations(context))
            getattr(revision, method)()
            if restore_active:
                activation = importlib.import_module(
                    "backend.migrations.versions.0754b_activate_entity_embedding_custody"
                )
                monkeypatch.setattr(activation, "op", Operations(context))
                activation.upgrade()


def _state(owner):
    with owner.connect() as connection:
        return (
            connection.execute(
                text(
                    "SELECT a.atttypid='uuid'::regtype AND NOT a.attnotnull AS nullable_uuid,"
                    "c.convalidated AND c.confdeltype='n' AS valid_set_null,"
                    "i.indisvalid AND i.indisready AND NOT i.indisunique AS valid_index,"
                    "pg_get_expr(i.indpred,i.indrelid) AS predicate "
                    "FROM pg_attribute a JOIN pg_constraint c "
                    "ON c.conrelid=a.attrelid AND c.conname=:constraint "
                    "JOIN pg_index i ON i.indexrelid=to_regclass(:index) "
                    "WHERE a.attrelid=CAST(:table AS regclass) "
                    "AND a.attname='inference_request_id' AND NOT a.attisdropped"
                ),
                {"table": _TABLE, "index": _INDEX, "constraint": revision._CONSTRAINT},
            )
            .mappings()
            .one()
        )


def _wait(predicate):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    pytest.fail("custody migration did not reach its inspected wait")


def _serving_catalog(owner):
    with owner.connect() as connection:
        return (
            connection.execute(
                text(
                    "SELECT oid,pg_get_functiondef(oid) AS definition,prosrc,proowner,proacl,"
                    "prosecdef,proconfig FROM pg_proc WHERE oid="
                    "'public.lodge_model_serving_intent(text,text,text)'::regprocedure"
                )
            )
            .mappings()
            .one()
        )


def test_nullable_custody_catalog_upgrade_is_retryable_and_downgrade_restores_schema(
    custody_database_url, monkeypatch
):
    owner = create_engine(custody_database_url, poolclass=NullPool)
    try:
        _run(owner, monkeypatch, "downgrade")
        with owner.connect() as connection:
            assert not connection.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM pg_attribute "
                    "WHERE attrelid=CAST(:table AS regclass) "
                    "AND attname='inference_request_id' AND NOT attisdropped)"
                ),
                {"table": _TABLE},
            )
        _run(owner, monkeypatch)
        state = _state(owner)
        assert state.nullable_uuid and state.valid_set_null and state.valid_index
        assert state.predicate == "(inference_request_id IS NOT NULL)"
        _run(owner, monkeypatch)
        assert _state(owner) == state
    finally:
        _run(owner, monkeypatch, restore_active=True)
        owner.dispose()


def test_interrupted_concurrent_custody_index_is_repaired_without_cancelling_readers(
    custody_database_url, monkeypatch
):
    owner = create_engine(custody_database_url, poolclass=NullPool)
    _run(owner, monkeypatch, "downgrade")
    reached_index, resume_index = threading.Event(), threading.Event()
    ensure_index = revision.ensure_index_concurrently

    def pause_before_index(*args, **kwargs):
        reached_index.set()
        assert resume_index.wait(10)
        return ensure_index(*args, **kwargs)

    monkeypatch.setattr(revision, "ensure_index_concurrently", pause_before_index)
    errors, backend = [], []

    def upgrade():
        try:
            _run(owner, monkeypatch, backend=backend)
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=upgrade)
    thread.start()
    writer = owner.connect()
    try:
        assert reached_index.wait(10)
        writer.execute(text(f"LOCK TABLE {_TABLE} IN ROW EXCLUSIVE MODE"))
        resume_index.set()

        def building():
            with owner.connect() as connection:
                return connection.scalar(
                    text(
                        "SELECT EXISTS(SELECT 1 FROM pg_stat_progress_create_index "
                        "WHERE relid=CAST(:table AS regclass))"
                    ),
                    {"table": _TABLE},
                )

        _wait(building)
        with owner.begin() as check:
            assert check.scalar(
                text(
                    "SELECT pg_cancel_backend(pid) FROM pg_stat_activity "
                    "WHERE pid=:pid AND backend_start=:start "
                    "AND query ILIKE :query"
                ),
                {
                    "pid": backend[0].pg_backend_pid,
                    "start": backend[0].backend_start,
                    "query": "%CREATE INDEX CONCURRENTLY%ix_entity_embeddings_inference_request%",
                },
            )
        thread.join(10)
        assert not thread.is_alive() and len(errors) == 1
        assert writer.scalar(text("SELECT 1")) == 1
        with owner.connect() as check:
            assert check.scalar(
                text("SELECT NOT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:i)"),
                {"i": _INDEX},
            )
    finally:
        writer.close()
        resume_index.set()
        thread.join(10)
        monkeypatch.setattr(revision, "ensure_index_concurrently", ensure_index)
        _run(owner, monkeypatch, restore_active=True)
        assert _state(owner).valid_set_null and _state(owner).valid_index
        owner.dispose()


def test_short_custody_ddl_defers_without_cancelling_a_blocking_reader(
    custody_database_url, monkeypatch
):
    owner = create_engine(custody_database_url, poolclass=NullPool)
    reader = owner.connect()
    try:
        reader.execute(text(f"SELECT count(*) FROM {_TABLE}"))
        started = time.monotonic()
        with pytest.raises(Exception, match="lock timeout"):
            _run(owner, monkeypatch)
        assert time.monotonic() - started < 10
        assert reader.scalar(text("SELECT 1")) == 1
    finally:
        reader.close()
        _run(owner, monkeypatch, restore_active=True)
        owner.dispose()


def test_partial_rerun_rejects_a_drifted_non_null_inference_default(
    custody_database_url, monkeypatch
):
    owner = create_engine(custody_database_url, poolclass=NullPool)
    try:
        _run(owner, monkeypatch)
        with owner.begin() as connection:
            connection.execute(
                text(
                    f"ALTER TABLE {_TABLE} ALTER COLUMN inference_request_id "
                    "SET DEFAULT gen_random_uuid()"
                )
            )
        with pytest.raises(Exception, match="Unexpected entity embedding inference custody column"):
            _run(owner, monkeypatch)
        with owner.connect() as connection:
            assert (
                connection.scalar(
                    text(
                        "SELECT pg_get_expr(d.adbin,d.adrelid) FROM pg_attrdef d "
                        "JOIN pg_attribute a ON a.attrelid=d.adrelid AND a.attnum=d.adnum "
                        "WHERE a.attrelid=CAST(:table AS regclass) "
                        "AND a.attname='inference_request_id'"
                    ),
                    {"table": _TABLE},
                )
                == "gen_random_uuid()"
            )
    finally:
        with owner.begin() as connection:
            connection.execute(
                text(f"ALTER TABLE {_TABLE} ALTER COLUMN inference_request_id DROP DEFAULT")
            )
        _run(owner, monkeypatch, restore_active=True)
        owner.dispose()


def test_serving_response_roundtrip_preserves_the_exact_function_boundary_and_acl(
    custody_database_url, monkeypatch
):
    owner = create_engine(custody_database_url, poolclass=NullPool)
    try:
        _run(owner, monkeypatch, "downgrade")
        original = _serving_catalog(owner)
        old_return = "    RETURN '{}'::jsonb;\nEND\n"
        assert original.definition.count(old_return) == 1
        _run(owner, monkeypatch)
        prepared = _serving_catalog(owner)
        assert prepared.prosrc == serving_schema_definition("prepared").split("$fn$")[1]
        for key in ("oid", "proowner", "proacl", "prosecdef", "proconfig"):
            assert prepared[key] == original[key]
        _run(owner, monkeypatch)
        assert _serving_catalog(owner) == prepared
        _run(owner, monkeypatch, "downgrade")
        assert _serving_catalog(owner) == original
    finally:
        _run(owner, monkeypatch, restore_active=True)
        owner.dispose()


def test_serving_schema_default_drift_refuses_preparation_without_rewriting_unknown_history(
    custody_database_url, monkeypatch
):
    owner = create_engine(custody_database_url, poolclass=NullPool)
    try:
        with owner.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE lodge_private.model_serving_intents "
                    "ALTER COLUMN schema_markings SET DEFAULT ARRAY[]::uuid[]"
                )
            )
        with pytest.raises(Exception, match="Unexpected serving schema custody column"):
            _run(owner, monkeypatch)
        with owner.connect() as connection:
            assert connection.scalar(
                text(
                    "SELECT atthasdef FROM pg_attribute WHERE "
                    "attrelid='lodge_private.model_serving_intents'::regclass "
                    "AND attname='schema_markings' AND NOT attisdropped"
                )
            )
    finally:
        with owner.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE lodge_private.model_serving_intents "
                    "ALTER COLUMN schema_markings DROP DEFAULT"
                )
            )
        _run(owner, monkeypatch, restore_active=True)
        owner.dispose()


def test_incompatible_preparation_cannot_advance_the_actual_activation_head(
    database_url, monkeypatch
):
    with database_at_revision(database_url, "0754a") as owner:
        config = migration_config(owner)
        with owner.begin() as connection:
            connection.execute(text("DROP INDEX public.ix_entity_embeddings_inference_request"))
        with pytest.raises(RuntimeError, match="custody preparation is incomplete"):
            command.upgrade(config, "0754b")
        with owner.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0754a"
        # Repair through the same idempotent online preparation, retaining its rows.
        _run(owner, monkeypatch)
        command.upgrade(config, "0754b")
        with owner.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0754b"
