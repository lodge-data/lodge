"""Online journal replacement is retryable and its bounded cutover is atomic."""

import importlib
import threading
import time
import uuid
from contextlib import contextmanager

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from backend.tests.support.historical_access import database_at_revision

pytestmark = pytest.mark.integration
revision = importlib.import_module(
    "backend.migrations.versions.0754_network_admission_transaction_clock"
)
_TABLE = "lodge_private.network_analysis_changes"
_INDEX = "lodge_private.ix_network_analysis_changes_project_clock"


@pytest.fixture
def admission_database_url(database_url):
    """The schema at this revision, whose steps would overwrite later functions."""
    with database_at_revision(database_url, "0754") as owner:
        yield owner.url.render_as_string(hide_password=False)


@contextmanager
def _migration_engine(database_url):
    engine = create_engine(database_url, poolclass=NullPool)
    try:
        yield engine
    finally:
        engine.dispose()


def _run(engine, monkeypatch, method="upgrade", backend=None):
    with engine.connect() as connection:
        if backend is not None:
            backend.append(
                connection.execute(
                    text(
                        "SELECT pg_backend_pid(),backend_start "
                        "FROM pg_stat_activity WHERE pid=pg_backend_pid()"
                    )
                ).one()
            )
            connection.commit()
        context = MigrationContext.configure(connection)
        with context.begin_transaction():
            monkeypatch.setattr(revision, "op", Operations(context))
            getattr(revision, method)()


def _assert_state(engine, *, append):
    with engine.connect() as connection:
        unique = connection.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM pg_constraint "
                f"WHERE conrelid='{_TABLE}'::regclass AND conname=:name)"
            ),
            {"name": revision._CONSTRAINT},
        )
        assert unique is not append
        for signature, prefix in (
            (
                "lodge_private.network_analysis_identity(uuid,text,text,text,boolean)",
                "viewer-analysis",
            ),
            ("public.lodge_network_binary_admission_identity(uuid)", "shared-open-binary"),
        ):
            definition = connection.scalar(
                text("SELECT pg_get_functiondef(CAST(:s AS regprocedure))"), {"s": signature}
            )
            assert f"{prefix}-v{2 if append else 1}" in definition
        trigger = connection.scalar(
            text(
                "SELECT pg_get_functiondef("
                "'lodge_private.network_analysis_changed()'::regprocedure)"
            )
        )
        assert ("ON CONFLICT(project_id,xact_id) DO NOTHING" not in trigger) is append
        if append:
            assert connection.scalar(
                text(
                    "SELECT indisvalid AND NOT indisunique FROM pg_index "
                    "WHERE indexrelid=to_regclass(:i)"
                ),
                {"i": _INDEX},
            )


def _wait_until(predicate, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    pytest.fail("migration did not reach its inspected wait")


def test_cancelled_concurrent_index_keeps_old_clock_and_retry_repairs_it(
    admission_database_url, monkeypatch
):
    with _migration_engine(admission_database_url) as owner:
        _run(owner, monkeypatch, "downgrade")
        writer = owner.connect()
        writer.execute(text(f"INSERT INTO {_TABLE}(project_id) VALUES(:p)"), {"p": uuid.uuid4()})
        errors, backend = [], []

        def upgrade():
            try:
                _run(owner, monkeypatch, backend=backend)
            except Exception as error:
                errors.append(error)

        thread = threading.Thread(target=upgrade)
        thread.start()
        try:

            def building():
                with owner.connect() as check:
                    return check.scalar(
                        text(
                            "SELECT EXISTS(SELECT 1 FROM pg_stat_progress_create_index "
                            "WHERE relid=CAST(:t AS regclass))"
                        ),
                        {"t": _TABLE},
                    )

            _wait_until(building)
            with owner.begin() as check:
                check.execute(text("SET LOCAL statement_timeout='500ms'"))
                check.execute(text("SELECT count(*) FROM public.entities"))
                check.execute(text("SELECT count(*) FROM public.projects"))
                assert check.scalar(
                    text(
                        "SELECT pg_cancel_backend(pid) FROM pg_stat_activity "
                        "WHERE pid=:pid AND backend_start=:started AND query ILIKE :query"
                    ),
                    {
                        "pid": backend[0].pg_backend_pid,
                        "started": backend[0].backend_start,
                        "query": (
                            "%CREATE INDEX CONCURRENTLY%ix_network_analysis_changes_project_clock%"
                        ),
                    },
                )
            thread.join(10)
            assert not thread.is_alive() and len(errors) == 1
            _assert_state(owner, append=False)
            with owner.connect() as check:
                assert check.scalar(
                    text("SELECT NOT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:i)"),
                    {"i": _INDEX},
                )
        finally:
            writer.close()
            thread.join(10)
            _run(owner, monkeypatch)
        _assert_state(owner, append=True)


def test_bounded_cutover_and_downgrade_never_cancel_an_existing_reader(
    admission_database_url, monkeypatch
):
    with _migration_engine(admission_database_url) as owner:
        for method, append in (("downgrade", True), ("upgrade", False)):
            if method == "upgrade":
                with owner.begin() as setup:
                    setup.execute(
                        text(f"CREATE INDEX {_INDEX.split('.')[-1]} ON {_TABLE}(project_id,id)")
                    )
            reader = owner.connect()
            reader.execute(text(f"SELECT count(*) FROM {_TABLE}"))
            try:
                started = time.monotonic()
                with pytest.raises(Exception, match="lock timeout"):
                    _run(owner, monkeypatch, method)
                assert time.monotonic() - started < 2
                assert reader.scalar(text("SELECT 1")) == 1
                _assert_state(owner, append=append)
            finally:
                reader.close()
            _run(owner, monkeypatch, method)
        _assert_state(owner, append=True)


def test_downgrade_retains_latest_transaction_event_and_restores_acl_and_functions(
    admission_database_url, monkeypatch
):
    project = uuid.uuid4()
    with _migration_engine(admission_database_url) as owner:
        try:
            with owner.begin() as writer:
                writer.execute(
                    text(
                        f"INSERT INTO {_TABLE}(project_id) SELECT :p FROM generate_series(1,3000)"
                    ),
                    {"p": project},
                )
                latest = writer.scalar(
                    text(f"SELECT max(id) FROM {_TABLE} WHERE project_id=:p"), {"p": project}
                )
            _run(owner, monkeypatch, "downgrade")
            _assert_state(owner, append=False)
            with owner.connect() as check:
                assert check.execute(
                    text(f"SELECT max(id),count(*) FROM {_TABLE} WHERE project_id=:p"),
                    {"p": project},
                ).one() == (latest, 1)
                assert not check.scalar(
                    text(
                        "SELECT has_function_privilege('lodge_app',"
                        "'lodge_private.network_analysis_changed()','EXECUTE')"
                    )
                )
            _run(owner, monkeypatch)
            _run(owner, monkeypatch)  # Partial deployment reentry is harmless.
            _assert_state(owner, append=True)
        finally:
            _run(owner, monkeypatch)
            with owner.begin() as cleanup:
                cleanup.execute(text(f"DELETE FROM {_TABLE} WHERE project_id=:p"), {"p": project})


@pytest.mark.parametrize("method", ["upgrade", "downgrade"])
def test_cancel_after_clock_metadata_changes_rolls_back_the_entire_transition(
    admission_database_url, monkeypatch, method
):
    with _migration_engine(admission_database_url) as owner:
        if method == "upgrade":
            _run(owner, monkeypatch, "downgrade")
        original = revision.execute_with_lock_retries
        errors, backend = [], []

        def paused(operations, steps, **kwargs):
            # Real metadata statements execute before this cancellable wait.
            original(
                operations,
                [
                    step.replace("END $clock$;", "PERFORM pg_sleep(4); END $clock$;")
                    for step in steps
                ],
                **kwargs,
            )

        with monkeypatch.context() as patch:
            patch.setattr(revision, "execute_with_lock_retries", paused)

            def transition():
                try:
                    _run(owner, patch, method, backend)
                except Exception as error:
                    errors.append(error)

            thread = threading.Thread(target=transition)
            thread.start()
            try:

                def changed_and_waiting():
                    if not backend:
                        return False
                    with owner.connect() as check:
                        return check.scalar(
                            text(
                                "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                                "WHERE pid=:pid AND backend_start=:started "
                                "AND wait_event='PgSleep')"
                            ),
                            {"pid": backend[0].pg_backend_pid, "started": backend[0].backend_start},
                        )

                _wait_until(changed_and_waiting)
                with owner.begin() as check:
                    assert check.scalar(
                        text(
                            "SELECT pg_cancel_backend(pid) FROM pg_stat_activity "
                            "WHERE pid=:pid AND backend_start=:started AND wait_event='PgSleep'"
                        ),
                        {"pid": backend[0].pg_backend_pid, "started": backend[0].backend_start},
                    )
                thread.join(10)
                assert not thread.is_alive() and len(errors) == 1
                assert "canceling statement due to user request" in str(errors[0])
                _assert_state(owner, append=method == "downgrade")
            finally:
                thread.join(10)
        _run(owner, monkeypatch)
        _assert_state(owner, append=True)
