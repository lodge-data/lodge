"""Historical conversion evidence gates destructive legacy-access retirement."""

import threading
import uuid
from datetime import datetime

import pytest
from alembic import command
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import DBAPIError, OperationalError

from backend.migrations import lock_retry
from backend.migrations.release import preparation_target
from backend.tests.support import legacy_subject_scopes as legacy
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config
from backend.tests.support.marking_operators import settle_markings

pytestmark = pytest.mark.integration

SUBJECTS = (
    "subject_scope_policies",
    "subject_identity_rules",
    "subject_assignments",
    "principal_subject_bindings",
    "subject_reconciliation_runs",
)
MARKINGS = {
    "access_markings": "vocabulary",
    "access_marking_authorities": "authority",
    "access_marking_eligibilities": "clearance",
    "access_marking_assignments": "assignment",
}
AUDIENCES = {
    "asset_audience_policies": "audience_policy",
    "asset_audience_grants": "audience_grant",
}
OLD_TABLES = (*SUBJECTS, *MARKINGS, *AUDIENCES)
OLD_INDEXES = (
    "ix_entities_policy_carrying",
    "ix_entities_policy_carrier_project",
    "ix_entities_policy_key_stats",
)


def _seed_and_convert(owner_engine, f):
    """Convert and prepare one complete legacy source in every retired table."""
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        database = c.scalar(text("SELECT current_database()"))
        quoted = c.dialect.identifier_preparer.quote(database)
        c.execute(text(f"ALTER DATABASE {quoted} SET timezone='America/Chicago'"))
    owner = uuid.UUID(f.principal.principal_id)
    with owner_engine.begin() as c:
        namespace = (
            legacy.insert(
                c,
                "identity_namespaces",
                tenant_id=f.tenant,
                name="retirement_identity",
                display_name="Retirement identity",
                value_kind="string",
                active=True,
            ),
            "retirement_identity",
        )
        role = legacy.role(c, f.tenant, f.project, "retirement_reader", ["project.read"])
        entity = legacy.entity(
            c,
            f.project,
            f.tenant,
            "retirement_record",
            "Saved evidence",
            {"subject": "original", "long_value": "complete" * 1000},
        )
        legacy.policy(
            c,
            f.project,
            f.tenant,
            role,
            "retirement_record",
            namespace,
            ["read"],
            owner,
            active=False,
        )
        legacy.insert(
            c,
            "subject_identity_rules",
            tenant_id=f.tenant,
            project_id=f.project,
            entity_type="retirement_record",
            source_kind="property",
            property_name="subject",
            namespace_id=namespace[0],
            namespace_name=namespace[1],
            active=False,
            created_by=owner,
        )
        legacy.assignment(c, f.project, f.tenant, entity, namespace, "original", "import")
        legacy.binding(c, f.tenant, owner, namespace, "original", owner)
        legacy.insert(
            c,
            "subject_reconciliation_runs",
            tenant_id=f.tenant,
            project_id=f.project,
            status="succeeded",
            progress_phase="done",
            progress_completed=1,
            assignments_created=1,
            assignments_removed=0,
            requested_by=owner,
        )
        marking = legacy.insert(
            c,
            "access_markings",
            tenant_id=f.tenant,
            code="RETAINED",
            display_name="Complete marking evidence",
            kind="confidential",
            description="Complete retained description " * 40,
            created_by=owner,
        )
        legacy.insert(
            c,
            "access_marking_authorities",
            tenant_id=f.tenant,
            marking_id=marking,
            user_id=owner,
            may_grant=True,
            may_assign=True,
            may_remove=True,
            granted_by=owner,
        )
        legacy.insert(
            c,
            "access_marking_eligibilities",
            tenant_id=f.tenant,
            marking_id=marking,
            user_id=owner,
            approved_by=owner,
            justification="Original clearance",
        )
        legacy.insert(
            c,
            "access_marking_assignments",
            tenant_id=f.tenant,
            marking_id=marking,
            target_kind="entity",
            target_id=entity,
            origin="manual",
            sealed=False,
            assigned_by=owner,
        )
        # Audience conversion supports entity targets; the independent marking
        # and subject source remain on that same persisted record.
        audience = legacy.insert(
            c,
            "asset_audience_policies",
            tenant_id=f.tenant,
            project_id=f.project,
            asset_kind="entity",
            asset_id=entity,
            created_by=owner,
            updated_by=None,
        )
        legacy.insert(
            c,
            "asset_audience_grants",
            tenant_id=f.tenant,
            policy_id=audience,
            principal_kind="user",
            principal_id=owner,
            added_by=owner,
        )
        originals = {
            table: {
                row.id: row.body
                for row in c.execute(text(f"SELECT id,to_jsonb(s) body FROM {table} s"))
            }
            for table in OLD_TABLES
        }
    command.upgrade(migration_config(owner_engine), "0708")
    settle_markings(owner_engine)
    with owner_engine.connect() as c:
        assert c.scalar(text("SELECT version_num FROM alembic_version")) == "0708"
        _assert_snapshots(c, originals)
    config = migration_config(owner_engine)
    command.upgrade(config, preparation_target(config))
    return originals


def _saved(c, table):
    if table in SUBJECTS:
        return dict(
            c.execute(
                text(
                    "SELECT source_id,source_snapshot FROM lodge_private.legacy_access_sources "
                    "WHERE source_table=:table AND revision='0705'"
                ),
                {"table": table},
            ).all()
        )
    if table in MARKINGS:
        return dict(
            c.execute(
                text(
                    "SELECT source_id,source_snapshot "
                    "FROM lodge_private.marking_retirement_evidence "
                    "WHERE source_kind=:kind AND (:kind='assignment' OR project_id IS NULL)"
                ),
                {"kind": MARKINGS[table]},
            ).all()
        )
    return dict(
        c.execute(
            text(
                "SELECT source_id,source_snapshot FROM lodge_private.access_retirement_sources "
                "WHERE source_kind=:kind"
            ),
            {"kind": AUDIENCES[table]},
        ).all()
    )


def _assert_snapshots(c, originals):
    def values(body):
        # Row timestamp spellings follow the capturing connection's timezone;
        # the complete keyset and all actual values must remain identical.
        return {
            key: datetime.fromisoformat(value)
            if key.endswith("_at") and isinstance(value, str)
            else value
            for key, value in body.items()
        }

    for table, expected in originals.items():
        assert expected, f"scenario omitted {table}"
        saved = _saved(c, table)
        assert {key: values(body) for key, body in saved.items()} == {
            key: values(body) for key, body in expected.items()
        }, table


def _assert_retired(c, originals):
    assert c.scalar(text("SELECT version_num FROM alembic_version")) == "0709"
    for table in OLD_TABLES:
        assert c.scalar(text("SELECT to_regclass(:table)"), {"table": "public." + table}) is None
    for index in OLD_INDEXES:
        assert c.scalar(text("SELECT to_regclass(:name)"), {"name": "public." + index}) is None
    _assert_snapshots(c, originals)
    for table in (
        "access_rules",
        "access_keys",
        "access_tuples",
        "entity_restricted_properties",
        "asset_permissions",
        "project_members",
        "identity_namespaces",
    ):
        assert c.scalar(text("SELECT to_regclass(:table)"), {"table": "public." + table}), table
    assert (
        c.scalar(
            text("SELECT to_regprocedure('lodge_private.assert_legacy_marking_sources_ready()')")
        )
        is None
    )
    assert (
        c.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name='entity_relationships' "
                "AND column_name='has_policy_carrier'"
            )
        )
        == 0
    )


@at_access_revision("0699")
def test_0709_preserves_every_original_and_only_retires_old_storage(owner_engine, access_fixture):
    originals = _seed_and_convert(owner_engine, access_fixture)
    with owner_engine.connect() as c:
        for index in OLD_INDEXES:
            assert c.scalar(text("SELECT to_regclass(:name)"), {"name": "public." + index})
    command.upgrade(migration_config(owner_engine), "0709")
    with owner_engine.connect() as c:
        _assert_retired(c, originals)
        assert c.scalar(text("SELECT count(*) FROM access_rules")) > 0
        assert c.scalar(text("SELECT count(*) FROM lodge_private.steward_markings")) == 1
        assert c.scalar(text("SELECT count(*) FROM lodge_private.marking_source_provenance")) == 1


@pytest.mark.parametrize(
    "table", ["subject_assignments", "access_marking_authorities", "asset_audience_policies"]
)
@pytest.mark.parametrize(
    "fault", ["missing_snapshot", "changed_source", "missing_null_key", "extra_key"]
)
@at_access_revision("0699")
def test_0709_refuses_missing_or_changed_source(owner_engine, access_fixture, table, fault):
    originals = _seed_and_convert(owner_engine, access_fixture)
    identifier = next(iter(originals[table]))
    with owner_engine.begin() as c:
        if fault == "changed_source":
            c.execute(
                text(f"UPDATE {table} SET updated_at=updated_at+interval '1 second' WHERE id=:id"),
                {"id": identifier},
            )
        else:
            if table in SUBJECTS:
                ledger = "legacy_access_sources"
                where = "source_table=:kind AND source_id=:id"
                kind = table
                # Owner-only fault injection models an incomplete restore.
                # Runtime cannot alter this immutable private ledger.
                c.execute(
                    text(
                        "ALTER TABLE lodge_private.legacy_access_sources "
                        "DISABLE TRIGGER lodge_legacy_access_sources_immutable"
                    )
                )
            elif table in MARKINGS:
                ledger = "marking_retirement_evidence"
                where = "source_kind=:kind AND source_id=:id AND project_id IS NULL"
                kind = MARKINGS[table]
            else:
                ledger = "access_retirement_sources"
                where = "source_kind=:kind AND source_id=:id"
                kind = AUDIENCES[table]
            params = {"kind": kind, "id": identifier}
            if fault == "missing_snapshot":
                sql = f"DELETE FROM lodge_private.{ledger} WHERE {where}"
            else:
                if fault == "missing_null_key":
                    key = {
                        "subject_assignments": "parent_assignment_id",
                        "access_marking_authorities": "group_id",
                        "asset_audience_policies": "updated_by",
                    }[table]
                    assert key in originals[table][identifier]
                    assert originals[table][identifier][key] is None
                    params["key"] = key
                    change = "source_snapshot-CAST(:key AS text)"
                else:
                    change = "source_snapshot||jsonb_build_object('retirement_extra',true)"
                sql = f"UPDATE lodge_private.{ledger} SET source_snapshot={change} WHERE {where}"
            c.execute(text(sql), params)
            if table in SUBJECTS:
                c.execute(
                    text(
                        "ALTER TABLE lodge_private.legacy_access_sources "
                        "ENABLE TRIGGER lodge_legacy_access_sources_immutable"
                    )
                )
    with pytest.raises(DBAPIError) as denied:
        command.upgrade(migration_config(owner_engine), "0709")
    assert denied.value.orig.pgcode == "23514"
    with owner_engine.connect() as c:
        assert c.scalar(text("SELECT version_num FROM alembic_version")) == preparation_target(
            migration_config(owner_engine)
        )
        assert all(
            c.scalar(text("SELECT to_regclass(:table)"), {"table": "public." + name})
            for name in OLD_TABLES
        ), "a refused preflight must drop nothing"


@at_access_revision("0699")
def test_0709_resumes_after_real_hot_table_timeout(owner_engine, access_fixture, monkeypatch):
    originals = _seed_and_convert(owner_engine, access_fixture)
    execute = lock_retry.execute_with_lock_retries

    def bounded(operations, steps, **kwargs):
        return execute(operations, steps, attempts=2, pause_seconds=0.02)

    monkeypatch.setattr(lock_retry, "execute_with_lock_retries", bounded)
    reached = threading.Event()
    failures = []

    def before(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("DROP TRIGGER IF EXISTS stamp_relationship_policy_flag"):
            reached.set()

    def upgrade():
        try:
            command.upgrade(migration_config(owner_engine), "0709")
        except Exception as exc:
            failures.append(exc)

    writer = owner_engine.connect()
    writer.begin()
    writer.execute(text("LOCK TABLE entity_relationships IN ROW EXCLUSIVE MODE"))
    event.listen(Engine, "before_cursor_execute", before)
    thread = threading.Thread(target=upgrade)
    try:
        thread.start()
        assert reached.wait(15)
        thread.join(10)
        assert not thread.is_alive()
        assert len(failures) == 1 and isinstance(failures[0], OperationalError)
        assert failures[0].orig.pgcode == "55P03"
        with owner_engine.connect() as c:
            assert c.scalar(text("SELECT version_num FROM alembic_version")) == preparation_target(
                migration_config(owner_engine)
            )
            assert all(
                c.scalar(text("SELECT to_regclass(:t)"), {"t": "public." + table}) is None
                for table in OLD_TABLES
            )
            _assert_snapshots(c, originals)
    finally:
        writer.close()
        thread.join(10)
        event.remove(Engine, "before_cursor_execute", before)
    command.upgrade(migration_config(owner_engine), "0709")
    with owner_engine.connect() as c:
        _assert_retired(c, originals)


@at_access_revision("0699")
def test_0709_partial_ddl_still_checks_surviving_sources(owner_engine, access_fixture, monkeypatch):
    originals = _seed_and_convert(owner_engine, access_fixture)
    execute = lock_retry.execute_with_lock_retries

    def interrupted(operations, steps, **kwargs):
        stop = next(
            i
            for i, step in enumerate(steps)
            if step.startswith("DROP TABLE IF EXISTS public.access_marking_authorities")
        )
        execute(operations, steps[:stop])
        raise RuntimeError("interrupted retirement DDL")

    with monkeypatch.context() as patch:
        patch.setattr(lock_retry, "execute_with_lock_retries", interrupted)
        with pytest.raises(RuntimeError, match="interrupted retirement DDL"):
            command.upgrade(migration_config(owner_engine), "0709")
    identifier = next(iter(originals["access_marking_authorities"]))
    with owner_engine.begin() as c:
        assert c.scalar(text("SELECT to_regclass('public.access_marking_assignments')")) is None
        c.execute(
            text("UPDATE access_marking_authorities SET may_remove=false WHERE id=:id"),
            {"id": identifier},
        )
    with pytest.raises(DBAPIError) as denied:
        command.upgrade(migration_config(owner_engine), "0709")
    assert denied.value.orig.pgcode == "23514"
    with owner_engine.begin() as c:
        assert c.scalar(text("SELECT to_regclass('public.access_marking_authorities')"))
        c.execute(
            text("UPDATE access_marking_authorities SET may_remove=true WHERE id=:id"),
            {"id": identifier},
        )
    command.upgrade(migration_config(owner_engine), "0709")
    with owner_engine.connect() as c:
        _assert_retired(c, originals)
