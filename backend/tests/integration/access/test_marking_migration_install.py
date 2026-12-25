"""Real hot-table contention and failed conversion resume the prepared revision."""

import threading
import uuid

import pytest
from alembic import command
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlmodel import Session

from backend.migrations import marking_install
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config
from backend.tests.support.legacy_markings import legacy_assignment, legacy_entity, legacy_marking

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "revision,blocked,probe",
    [
        ("0703", "projects", "access_keys"),
        ("0703", "entity_relationships", "entities"),
        ("0704", "asset_edges", "access_keys"),
    ],
)
@at_access_revision("0702")
def test_hot_install_retries_without_retaining_earlier_locks(
    owner_engine, access_fixture, monkeypatch, revision, blocked, probe
):
    config = migration_config(owner_engine)
    predecessor = "0702"
    if revision == "0704":
        command.upgrade(config, "0703")
        predecessor = "0703"
    retry = marking_install.execute_with_lock_retries

    def two_attempts(operations, steps):
        return retry(operations, steps, attempts=2, pause_seconds=0.02)

    monkeypatch.setattr(marking_install, "execute_with_lock_retries", two_attempts)
    reached = threading.Event()
    errors = []
    attempted = []

    def before_execute(connection, cursor, statement, parameters, context, executemany):
        if (
            statement.lstrip().startswith("DO $foreign_key$")
            and f"REFERENCES public.{blocked}(" in statement
        ) or (
            statement.lstrip().startswith("CREATE OR REPLACE TRIGGER")
            and f"ON public.{blocked}\n" in statement
        ):
            attempted.append(statement)
            reached.set()

    def upgrade():
        try:
            command.upgrade(config, revision)
        except Exception as exc:
            errors.append(exc)

    event.listen(Engine, "before_cursor_execute", before_execute)
    writer = owner_engine.connect()
    writer.begin()
    writer.execute(text(f"LOCK TABLE public.{blocked} IN ROW EXCLUSIVE MODE"))
    worker = threading.Thread(target=upgrade)
    try:
        worker.start()
        assert reached.wait(10), f"migration did not reach its {blocked} install"
        assert worker.is_alive()
        with owner_engine.begin() as reader:
            # An earlier graph/parent table stays available while the later
            # install retries; the preceding step's lock has already ended.
            reader.execute(text(f"LOCK TABLE public.{probe} IN ACCESS EXCLUSIVE MODE NOWAIT"))
        worker.join(10)
        assert not worker.is_alive()
        assert len(errors) == 1 and isinstance(errors[0], OperationalError)
        assert errors[0].orig.pgcode == "55P03"
        assert len(attempted) == 2
    finally:
        writer.close()
        worker.join(10)
        event.remove(Engine, "before_cursor_execute", before_execute)
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == predecessor
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.marking_migration_preparations "
                    "WHERE revision=:r"
                ),
                {"r": revision},
            )
            == 1
        )
    # Tables and one-time function patches survived, but no final conversion
    # committed. Reentry must skip preparation and finish without duplication.
    command.upgrade(config, revision)
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == revision
        expected = 3 if revision == "0703" else 7
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid "
                    "JOIN pg_namespace n ON n.oid=t.relnamespace WHERE c.contype='f' "
                    "AND n.nspname='lodge_private' AND t.relname=ANY(:tables) "
                    "AND c.confrelid IN ('public.projects'::regclass,"
                    "'public.access_keys'::regclass,"
                    "'public.access_dimensions'::regclass,'public.users'::regclass)"
                ),
                {
                    "tables": ["steward_markings", "marking_operator_audit"]
                    if revision == "0703"
                    else [
                        "marking_retirement_evidence",
                        "legacy_marking_keys",
                        "marking_source_transfers",
                    ]
                },
            )
            == expected
        )


@at_access_revision("0703")
def test_failed_conversion_rolls_back_with_revision_and_retries(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        marking = legacy_marking(session, f)
        entity = legacy_entity(session, f)
        assignment = legacy_assignment(session, f, marking, entity)
        missing = uuid.uuid4()
        session.execute(
            text("UPDATE access_marking_assignments SET target_id=:missing WHERE id=:id"),
            {"missing": missing, "id": assignment.id},
        )
        ids = {"mark": marking.id, "target": entity.id, "source": assignment.id}
        session.commit()
    config = migration_config(owner_engine)
    with pytest.raises(DBAPIError, match="no unique source project"):
        command.upgrade(config, "0704")
    with owner_engine.begin() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0703"
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.marking_migration_preparations "
                    "WHERE revision='0704'"
                )
            )
            == 1
        )
        for table in (
            "legacy_marking_keys",
            "marking_retirement_evidence",
            "marking_source_provenance",
        ):
            assert check.scalar(text(f"SELECT count(*) FROM lodge_private.{table}")) == 0
        assert check.scalar(text("SELECT count(*) FROM lodge_private.steward_markings")) == 0
        assert (
            check.scalar(
                text("SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'lodge_marking_edge_%'")
            )
            == 3
        )
        check.execute(
            text("UPDATE access_marking_assignments SET target_id=:target WHERE id=:source"), ids
        )
    command.upgrade(config, "0704")
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0704"
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.legacy_marking_keys WHERE marking_id=:mark"
                ),
                ids,
            )
            == 1
        )
        assert (
            check.scalar(
                text("SELECT count(*) FROM lodge_private.steward_markings WHERE id=:source"), ids
            )
            == 1
        )
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.marking_retirement_evidence "
                    "WHERE source_kind='assignment' AND source_id=:source"
                ),
                ids,
            )
            == 1
        )
        assert (
            check.scalar(text("SELECT count(*) FROM access_work WHERE kind='source_propagate'"))
            == 1
        )


@at_access_revision("0702")
def test_incomplete_preparation_rolls_back_before_marker(owner_engine, access_fixture):
    config = migration_config(owner_engine)

    def interrupt_preparation(connection, cursor, statement, parameters, context, executemany):
        if "CREATE FUNCTION lodge_private.marking_operator_key" in statement:
            raise RuntimeError("interrupted preparation")

    event.listen(Engine, "before_cursor_execute", interrupt_preparation)
    try:
        with pytest.raises(RuntimeError, match="interrupted preparation"):
            command.upgrade(config, "0703")
    finally:
        event.remove(Engine, "before_cursor_execute", interrupt_preparation)
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0702"
        assert not check.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.marking_migration_preparations "
                "WHERE revision='0703')"
            )
        )
        assert check.scalar(text("SELECT to_regclass('lodge_private.steward_markings')")) is None
        assert (
            check.scalar(text("SELECT to_regclass('lodge_private.access_field_sources')")) is None
        )
        # The preceding public-column DDL is durable and must be safe to repeat.
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name='access_keys' AND column_name='default_operations'"
                )
            )
            == 1
        )
    command.upgrade(config, "0703")
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0703"


@at_access_revision("0702")
def test_field_backfill_preserves_existing_seal_and_value(owner_engine, access_fixture):
    f = access_fixture
    rule = uuid.uuid4()
    with Session(owner_engine) as session:
        entity = legacy_entity(session, f)
        sealed = uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name,sealed) "
                "SELECT :sealed,tenant_id,project_id,dimension_id,'sealed','Sealed',true "
                "FROM access_keys WHERE id=:key"
            ),
            {"sealed": sealed, "key": f.marking},
        )
        required = session.scalar(
            text("SELECT lodge_intern_access_tuple(:p,'[]',ARRAY[CAST(:key AS uuid)])"),
            {"p": f.project, "key": sealed},
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.property_rule_contributions"
                "(project_id,target_kind,target_id,property_name,rule_id,tuple_id) "
                "VALUES(:p,'entity',:id,'secret',:rule,:required)"
            ),
            {"p": f.project, "id": entity.id, "rule": rule, "required": required},
        )
        floor = session.scalar(
            text("SELECT id FROM lodge_private.sealed_requirements WHERE target_id=:id"),
            {"id": entity.id},
        )
        assert floor is not None
        target = entity.id
        session.commit()
    command.upgrade(migration_config(owner_engine), "0703")
    with owner_engine.connect() as check:
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.property_rule_contributions "
                    "WHERE rule_id=:floor"
                ),
                {"floor": floor},
            )
            == 0
        )
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM access_requirement_contributions "
                    "WHERE source_id=:floor AND property_name='secret'"
                ),
                {"floor": floor},
            )
            == 1
        )
        assert (
            check.scalar(
                text(
                    "SELECT value FROM entity_restricted_properties "
                    "WHERE entity_id=:id AND property_name='secret'"
                ),
                {"id": target},
            )
            == "Complete original value"
        )
        assert check.scalar(
            text(
                "SELECT removed_at IS NULL FROM lodge_private.sealed_requirements WHERE id=:floor"
            ),
            {"floor": floor},
        )
        with pytest.raises(DBAPIError, match="Two current authenticated approvals"):
            check.execute(
                text("DELETE FROM access_requirement_contributions WHERE source_id=:floor"),
                {"floor": floor},
            )
