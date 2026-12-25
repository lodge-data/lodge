"""Bounded access refreshes and private-file commits retain canonical policy."""

from __future__ import annotations

import importlib
import json
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.files import create_file_asset
from backend.models.file_asset import FileAsset
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.integration.apps.test_library_my_files import Team, person
from backend.tests.integration.apps.test_library_my_files import team as team
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

_MIGRATION = importlib.import_module("backend.migrations.versions.0756_access_grant_key_index")
_INDEX = "ix_access_principal_grants_key"


def _functions(connection):
    return connection.execute(
        text(
            "SELECT oid::regprocedure::text, prosrc, proowner, prosecdef, proconfig, provolatile "
            "FROM pg_proc WHERE proname IN ('tuple_allows','lodge_access_changed',"
            "'lodge_refresh_access_visibility','lodge_access_validate') ORDER BY 1"
        )
    ).all()


def _migration(connection, monkeypatch, method):
    operations = Operations(MigrationContext.configure(connection))
    monkeypatch.setattr(_MIGRATION, "op", operations)
    getattr(_MIGRATION, method)()


def test_index_upgrade_downgrade_keeps_all_policy_functions(owner_engine, monkeypatch):
    with owner_engine.begin() as connection:
        original = _functions(connection)
        _migration(connection, monkeypatch, "downgrade")
        assert connection.scalar(text("SELECT to_regclass(:i)"), {"i": _INDEX}) is None
        _migration(connection, monkeypatch, "upgrade")
        row = connection.execute(
            text(
                "SELECT i.indisvalid,i.indisready,i.indisunique,pg_get_indexdef(i.indexrelid) "
                "FROM pg_index i WHERE i.indexrelid=to_regclass(:i)"
            ),
            {"i": _INDEX},
        ).one()
        assert row.indisvalid and row.indisready and not row.indisunique
        assert "(project_id, key_id, principal_kind, principal_id)" in row.pg_get_indexdef
        assert _functions(connection) == original


def _seed_scale(connection, fixture: AccessFixture, size: int):
    """Seed canonical tuples before any grant exists, so setup does no refresh work."""
    params = {"p": fixture.project, "t": fixture.tenant, "n": size}
    connection.execute(
        text(
            "CREATE TEMP TABLE grant_index_keys ON COMMIT DROP AS "
            "SELECT n,gen_random_uuid() dimension,gen_random_uuid() key "
            "FROM generate_series(1,:n) n"
        ),
        params,
    )
    connection.execute(
        text(
            "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
            "SELECT dimension,:t,:p,'scope','index-'||n,'index-'||n FROM grant_index_keys"
        ),
        params,
    )
    connection.execute(
        text(
            "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
            "SELECT key,:t,:p,dimension,'private','private' FROM grant_index_keys"
        ),
        params,
    )
    connection.execute(
        text(
            "SELECT lodge_intern_access_tuple(:p,jsonb_build_array(jsonb_build_object("
            "'dimension_id',dimension,'acceptable_keys',jsonb_build_array(key))),ARRAY[]::uuid[]) "
            "FROM grant_index_keys"
        ),
        params,
    ).all()
    actors = [fixture.principal.principal_id, str(uuid.uuid4())]
    for actor, maximum in ((actors[0], size), (actors[1], 1)):
        connection.execute(
            text(
                "INSERT INTO access_principal_grants(tenant_id,project_id,principal_kind,"
                "principal_id,key_id,source_kind,source_id) SELECT :t,:p,'user',:a,key,"
                "'direct',gen_random_uuid() FROM grant_index_keys WHERE n<=:max"
            ),
            {**params, "a": actor, "max": maximum},
        )
    connection.execute(text("ANALYZE access_principal_grants"))
    connection.execute(text("ANALYZE access_tuples"))
    return actors


def test_refresh_seeks_keys_and_matches_all_principals_canonical_predicate(
    owner_engine: Engine, access_fixture: AccessFixture, record_property
):
    f = access_fixture
    size = 7_050
    with owner_engine.begin() as connection:
        actors = _seed_scale(connection, f, size)
        for actor in actors:
            plan = connection.execute(
                text(
                    "EXPLAIN(ANALYZE,BUFFERS,FORMAT JSON) "
                    "SELECT lodge_refresh_access_visibility(:p,'user',:a)"
                ),
                {"p": f.project, "a": actor},
            ).scalar_one()[0]
            record_property(f"refresh_{actor}", json.dumps(plan))
            # The almost-ungranted principal must seek each key, rather than
            # rescanning every grant for every tuple. This counts work, not time.
            if actor == actors[1]:
                blocks = plan["Plan"].get("Shared Hit Blocks", 0)
                blocks += plan["Plan"].get("Shared Read Blocks", 0)
                assert blocks < size * 15, plan
        actual = connection.execute(
            text(
                "SELECT principal_kind,principal_id,tuple_id FROM principal_visible_tuples "
                "WHERE project_id=:p ORDER BY 1,2,3"
            ),
            {"p": f.project},
        ).all()
        expected = connection.execute(
            text(
                "SELECT g.principal_kind,g.principal_id,t.id FROM (SELECT DISTINCT "
                "principal_kind,principal_id FROM access_principal_grants WHERE project_id=:p)g "
                "CROSS JOIN access_tuples t WHERE t.project_id=:p AND "
                "lodge_private.tuple_allows(t.project_id,t.scope_requirements,t.markings,"
                "g.principal_kind,g.principal_id) ORDER BY 1,2,3"
            ),
            {"p": f.project},
        ).all()
        assert actual == expected
        assert len(actual) == size + 1


def test_private_file_real_commit_stays_private_with_runtime_role(
    engine: Engine, owner_engine: Engine, team: Team, tmp_path: Path
):
    t = team
    storage = LocalFilesystemBackend(tmp_path)
    with person(engine, t, t.alice, personal=True) as session:
        role = session.execute(
            text(
                "SELECT r.rolsuper,r.rolbypassrls,c.relowner=r.oid AS owns_table "
                "FROM pg_roles r CROSS JOIN pg_class c "
                "WHERE r.rolname=current_user AND c.oid='files'::regclass"
            )
        ).one()
        assert not role.rolsuper and not role.rolbypassrls and not role.owns_table
        file = create_file_asset(
            session,
            project_id=t.f.project,
            tenant_id=t.f.tenant,
            created_by=t.alice,
            data=b"Private file commit probe",
            filename="private.txt",
            content_type="text/plain",
            object_storage=storage,
        )
        ident, blob = file.id, file.blob_key
        # This is a real root transaction, not the db_session savepoint fixture.
        session.commit()
    assert storage.get(blob) == b"Private file commit probe"
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT f.owner_user_id, t.id FROM asset_folder_placements p "
                "JOIN asset_folders f ON f.id=p.folder_id "
                "JOIN access_requirement_contributions c ON c.project_id=p.project_id "
                "AND c.target_id=p.logical_asset_id JOIN access_tuples t ON t.id=c.tuple_id "
                "WHERE p.asset_kind='file' AND p.logical_asset_id=:id"
            ),
            {"id": ident},
        ).first()
        assert row is not None and row.owner_user_id == t.alice
    for actor, allowed in ((t.alice, True), (t.bob, False), (t.admin, False)):
        with person(engine, t, actor) as session:
            assert (session.get(FileAsset, ident) is not None) is allowed


def test_index_defers_for_a_writer_without_partial_catalog_or_policy_change(
    owner_engine: Engine, monkeypatch
):
    from sqlalchemy import create_engine
    from sqlalchemy.exc import OperationalError

    from backend.core.db.migration_timeouts import install_migration_timeouts

    ddl = create_engine(owner_engine.url)
    install_migration_timeouts(ddl)
    try:
        with ddl.begin() as connection:
            _migration(connection, monkeypatch, "downgrade")
        with owner_engine.connect() as writer:
            writer.execute(text("LOCK TABLE access_principal_grants IN ROW EXCLUSIVE MODE"))
            with pytest.raises(OperationalError) as caught, ddl.begin() as connection:
                _migration(connection, monkeypatch, "upgrade")
            assert caught.value.orig.pgcode == "55P03"
            assert writer.scalar(text("SELECT to_regclass(:i)"), {"i": _INDEX}) is None
            writer.rollback()
        with ddl.begin() as connection:
            _migration(connection, monkeypatch, "upgrade")
    finally:
        ddl.dispose()


def test_concurrent_revocation_cannot_leave_a_new_tuple_visible(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic, sleep

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.permissions.data_access.store import (
        intern_requirements,
        replace_principal_grants,
        visible_tuple_ids,
    )
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()
    started = Event()
    state = {}

    def revoke():
        with owner_engine.begin() as connection:
            state["pid"] = connection.scalar(text("SELECT pg_backend_pid()"))
            started.set()
            connection.execute(
                text("DELETE FROM access_principal_grants WHERE project_id=:p"),
                {"p": f.project},
            )

    with Session(owner_engine) as creator, ThreadPoolExecutor(max_workers=1) as pool:
        ident = intern_requirements(
            creator,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        creator_pid = creator.scalar(text("SELECT pg_backend_pid()"))
        pending = pool.submit(revoke)
        try:
            assert started.wait(5)
            deadline = monotonic() + 5
            with owner_engine.connect() as observer:
                while monotonic() < deadline:
                    blockers = observer.scalar(
                        text("SELECT pg_blocking_pids(:pid)"), {"pid": state["pid"]}
                    )
                    if creator_pid in blockers:
                        break
                    sleep(0.01)
                else:
                    raise AssertionError("revocation did not serialize behind tuple creation")
            creator.commit()
            pending.result(timeout=5)
        finally:
            creator.rollback()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert ident not in visible_tuple_ids(session)
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert ident in visible_tuple_ids(session)
