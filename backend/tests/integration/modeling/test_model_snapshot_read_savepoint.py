"""Read fences release their own locks while preserving the caller's transaction."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.tables.data_tables import DataTable
from backend.modules.modeling import snapshot_access, snapshot_inputs
from backend.modules.modeling.snapshot_access import require_version
from backend.tests.integration.access.test_model_serving_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_serving_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_serving_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_serving_access import storage as storage
from backend.tests.integration.access.test_model_serving_access import world as world
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.entity_encoder_access import native_person
from backend.tests.support.model_serving_access import serving_case

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]

_LOCK = text(
    "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=pg_backend_pid() AND locktype='advisory' "
    "AND classid::bigint=((hashtextextended(:project,1963)>>32)&4294967295) "
    "AND objid::bigint=(hashtextextended(:project,1963)&4294967295) AND objsubid=1)"
)

_SETTINGS = text(
    "SELECT current_setting('lodge.principal_kind'),current_setting('lodge.principal_id'),"
    "current_setting('lodge.tenant_id')"
)


@pytest.mark.parametrize("flushed", [False, True])
def test_current_input_read_fence_releases_only_its_locks_and_preserves_parent_work(
    world, monkeypatch, flushed
):
    w = world
    with serving_case(w, monkeypatch, retain_training_source=True) as case:
        real_head = snapshot_inputs.selection_head
        observations = []

        def observed_head(session, *args, **kwargs):
            result = real_head(session, *args, **kwargs)
            observations.append(
                (
                    session.scalar(text("SELECT pg_backend_pid()")),
                    session.scalar(_LOCK, {"project": str(w.f.project)}),
                )
            )
            return result

        monkeypatch.setattr(snapshot_inputs, "selection_head", observed_head)
        with w.as_viewer() as reader:
            version = reader.session.get(ModelVersion, case.version)
            table = reader.session.get(DataTable, w.table_id)
            original = table.display_name
            table.display_name = "Parent's legitimate uncommitted label"
            if flushed:
                reader.session.flush()
            transaction = reader.session.get_transaction()
            # Probes never flush, so only the guarded read could flush the parent.
            with reader.session.no_autoflush:
                pid = reader.session.scalar(text("SELECT pg_backend_pid()"))
                settings = tuple(reader.session.execute(_SETTINGS).one())
                original_locks = reader.session.scalar(_LOCK, {"project": str(w.f.project)})
            require_version(reader.session, version)
            assert observations and all(
                actual_pid == pid and held for actual_pid, held in observations
            )
            assert reader.session.get_transaction() is transaction and transaction.is_active
            assert (table in reader.session.dirty) is (not flushed)
            with reader.session.no_autoflush:
                locks = reader.session.scalar(_LOCK, {"project": str(w.f.project)})
                assert locks == original_locks
                assert tuple(reader.session.execute(_SETTINGS).one()) == settings
            assert table.display_name == "Parent's legitimate uncommitted label"
            with reader.session.no_autoflush:
                stored = reader.session.scalar(
                    text("SELECT display_name FROM data_tables WHERE id=:id"), {"id": table.id}
                )
            assert stored == (table.display_name if flushed else original)
            with w.owner_engine.connect() as other:
                assert (
                    other.scalar(
                        text("SELECT display_name FROM data_tables WHERE id=:id"), {"id": table.id}
                    )
                    == original
                )
                acquired = other.scalar(
                    text("SELECT pg_try_advisory_xact_lock(hashtextextended(:project,1963))"),
                    {"project": str(w.f.project)},
                )
                assert acquired is (not original_locks)
        with Session(w.owner_engine) as owner:
            assert owner.get(DataTable, w.table_id).display_name == original


def test_read_fence_reads_each_table_head_once_and_the_next_fence_reads_again(world, monkeypatch):
    w = world
    with serving_case(w, monkeypatch, retain_training_source=True) as case:
        real_head = snapshot_inputs.selection_head
        heads: list[uuid.UUID] = []

        def observed_head(session, table, *args, **kwargs):
            result = real_head(session, table, *args, **kwargs)
            assert session.scalar(_LOCK, {"project": str(w.f.project)})
            heads.append(table.id)
            return result

        monkeypatch.setattr(snapshot_inputs, "selection_head", observed_head)
        with w.as_viewer() as reader:
            version = reader.session.get(ModelVersion, case.version)
            require_version(reader.session, version)
            first = len(heads)
            require_version(reader.session, version)
        assert first, "the retained input must be read under the fence"
        assert len(heads[:first]) == len(set(heads[:first]))
        assert heads[first:] == heads[:first]


def test_read_guard_exception_preserves_parent_transaction_and_db_context(world, monkeypatch):
    w = world
    with serving_case(w, monkeypatch, retain_training_source=True) as case:
        original_inputs = snapshot_access._current_inputs

        def refuse_after_real_read(*args, **kwargs):
            original_inputs(*args, **kwargs)
            raise HTTPException(403, "Current input deliberately unavailable")

        monkeypatch.setattr(snapshot_access, "_current_inputs", refuse_after_real_read)
        with w.as_viewer() as reader:
            version = reader.session.get(ModelVersion, case.version)
            table = reader.session.get(DataTable, w.table_id)
            original = table.display_name
            table.display_name = "Flushed parent label remains pending"
            reader.session.flush()
            transaction = reader.session.get_transaction()
            settings = tuple(reader.session.execute(_SETTINGS).one())
            locks = reader.session.scalar(_LOCK, {"project": str(w.f.project)})
            with pytest.raises(HTTPException) as denied:
                require_version(reader.session, version)
            assert denied.value.status_code == 403
            assert reader.session.get_transaction() is transaction and transaction.is_active
            assert reader.session.scalar(_LOCK, {"project": str(w.f.project)}) == locks
            assert tuple(reader.session.execute(_SETTINGS).one()) == settings
            assert (
                reader.session.scalar(
                    text("SELECT display_name FROM data_tables WHERE id=:id"), {"id": table.id}
                )
                == table.display_name
            )
            with w.owner_engine.connect() as other:
                assert (
                    other.scalar(
                        text("SELECT display_name FROM data_tables WHERE id=:id"), {"id": table.id}
                    )
                    == original
                )


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_cached_transaction_isolation_cannot_claim_current_model_authority(
    world, monkeypatch, isolation
):
    w = world
    with serving_case(w, monkeypatch, retain_training_source=True) as case:
        with (
            tenant_scope(w.f.tenant),
            principal_scope(w.f.principal),
            w.engine.connect().execution_options(isolation_level=isolation) as connection,
        ):
            with Session(connection) as reader:
                with pytest.raises(HTTPException) as denied:
                    require_version(reader, reader.get(ModelVersion, case.version))
                assert denied.value.status_code == 409
                assert denied.value.detail["code"] == "model_reader_isolation"


def test_unflushed_orm_forgery_cannot_replace_canonical_actor_or_original_model_inputs(
    encoder_access,
):
    f = encoder_access
    with Session(f.world.owner_engine) as owner:
        table = owner.get(DataTable, f.world.table_id)
        table.columns = [
            {**column, "access_markings": [str(f.world.f.marking)]}
            if column["name"] == "score"
            else column
            for column in table.columns
        ]
        owner.add(table)
        owner.commit()
    with native_person(f.requester, caller=f.caller), Session(f.world.engine) as reader:
        version = reader.get(ModelVersion, f.case.version)
        parent = reader.get(
            ModelVersion, uuid.UUID(version.training_summary["bundle"]["base_version_id"])
        )
        run = reader.get(ModelRun, parent.training_run_id)
        original_run = list(run.input_bindings)
        actor = reader.get(User, f.requester)
        assert actor.is_admin is False
        actor.is_admin = True
        run.input_bindings = []
        with pytest.raises(HTTPException) as denied:
            require_version(reader, version)
        assert denied.value.status_code == 403
        assert run.input_bindings == [] and actor.is_admin is True
        assert actor in reader.dirty and run in reader.dirty
        with Session(f.world.owner_engine) as owner:
            assert owner.get(User, f.requester).is_admin is False
            assert owner.get(ModelRun, run.id).input_bindings == original_run
