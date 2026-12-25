"""Cached membership plans preserve complete visibility and real private writes."""

from __future__ import annotations

import hashlib
import importlib
import json
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlmodel import Session

from backend.core.files import create_file_asset
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_access_grant_key_index import _seed_scale
from backend.tests.integration.apps.test_library_my_files import Team, person
from backend.tests.integration.apps.test_library_my_files import team as team
from backend.tests.support.data_access import access_fixture as access_fixture

_MIGRATION = importlib.import_module("backend.migrations.versions.0757_access_grant_membership")
_PARENT_BODIES = {
    "lodge_private.tuple_allows(uuid,jsonb,uuid[],text,text)": (
        "67c8e0229d88ddc5ba8fd8fb37a00302b97545c40f6450cbabe3cec053359697"
    ),
    "lodge_access_changed()": "ad7c8e23524c46a156a1e107f739d0781f335435784717cd9be57249cffcefa5",
}


def _catalog(connection):
    return connection.execute(
        text(
            "SELECT oid::regprocedure::text,prosrc,proowner,proacl,proconfig,prosecdef,"
            "provolatile,proleakproof,proparallel,oid,proisstrict,procost,prorows,prorettype,"
            "proretset,prokind,proargtypes,proallargtypes,proargmodes,proargnames,prosupport "
            "FROM pg_proc WHERE proname IN "
            "('tuple_allows','lodge_access_changed','lodge_access_validate',"
            "'lodge_intern_access_tuple','lodge_refresh_access_visibility') ORDER BY 1"
        )
    ).all()


def test_migration_restores_exact_bodies_and_preserves_authority(owner_engine, monkeypatch):
    with owner_engine.begin() as connection:
        # The tenant-vocabulary migration replaced both bodies after 0757 ran; the
        # replay below ends on 0757's, so put the current ones back afterwards.
        current = [
            connection.scalar(text(f"SELECT pg_get_functiondef('{signature}'::regprocedure)"))
            for signature in _PARENT_BODIES
        ]
        monkeypatch.setattr(_MIGRATION, "op", Operations(MigrationContext.configure(connection)))

        def migrate(method):
            connection.execute(text("SET LOCAL search_path=lodge_private,pg_catalog"))
            getattr(_MIGRATION, method)()
            assert (
                connection.scalar(
                    text("SELECT to_regprocedure('lodge_private.lodge_access_changed()')")
                )
                is None
            )
            connection.execute(text("SET LOCAL search_path=pg_catalog,public"))

        migrate("downgrade")
        original = _catalog(connection)
        for row in original:
            if row[0] in _PARENT_BODIES:
                assert hashlib.sha256(row[1].encode()).hexdigest() == _PARENT_BODIES[row[0]]
        migrate("upgrade")
        upgraded = _catalog(connection)
        assert [tuple(r[:1]) + tuple(r[2:]) for r in original] == [
            tuple(r[:1]) + tuple(r[2:]) for r in upgraded
        ]
        for before, after in zip(original, upgraded, strict=True):
            if before[0] not in (
                "lodge_private.tuple_allows(uuid,jsonb,uuid[],text,text)",
                "lodge_access_changed()",
            ):
                assert before == after
        migrate("downgrade")
        assert _catalog(connection) == original
        migrate("upgrade")
        assert _catalog(connection) == upgraded
        for definition in current:
            connection.execute(text(definition))


def test_whole_dimension_grants_cannot_open_empty_scopes_or_missing_markings(
    owner_engine, access_fixture
):
    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        unresolved = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset())})),
        )
        plain = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        marked = intern_requirements(
            session,
            f.project,
            AccessRequirements(
                frozenset({ScopeRequirement(f.dimension, frozenset({f.second}))}),
                frozenset({f.marking}),
            ),
        )
        for keys, expected in (([f.marking], {plain, marked}), ([], {plain})):
            replace_principal_grants(
                session,
                f.project,
                f.principal,
                source_kind="direct",
                source_id=source,
                dimension_ids=[f.dimension],
                key_ids=keys,
            )
            session.commit()
            actual = set(
                session.scalars(
                    text("SELECT tuple_id FROM principal_visible_tuples WHERE project_id=:p"),
                    {"p": f.project},
                )
            )
            assert actual == expected and unresolved not in actual


@pytest.fixture
def skewed_team(owner_engine, team: Team):
    t = team
    projects = []
    with Session(owner_engine) as session:
        for n in range(8):
            project = Project(
                name=f"Grant membership background {n}", tenant_id=t.f.tenant, owner_id=t.admin
            )
            session.add(project)
            projects.append(project)
        session.commit()
        project_ids = [project.id for project in projects]
    try:
        with owner_engine.begin() as connection:
            fixture = replace(t.f, principal=AccessPrincipal("user", str(t.alice)))
            actors = _seed_scale(connection, fixture, 7_050)
            connection.execute(
                text(
                    "INSERT INTO access_principal_grants(tenant_id,project_id,principal_kind,"
                    "principal_id,key_id,source_kind,source_id) SELECT :t,:p,'user',:a,key,"
                    "'direct',gen_random_uuid() FROM grant_index_keys WHERE n<=5"
                ),
                {"t": t.f.tenant, "p": t.f.project, "a": actors[0]},
            )
            background = [str(uuid.uuid4()) for _ in range(10)]
            for n, project in enumerate(project_ids):
                dimension, key = uuid.uuid4(), uuid.uuid4()
                connection.execute(
                    text(
                        "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
                        "VALUES(:d,:t,:p,'scope','background','Background')"
                    ),
                    {"d": dimension, "t": t.f.tenant, "p": project},
                )
                connection.execute(
                    text(
                        "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                        "VALUES(:k,:t,:p,:d,'key','Background')"
                    ),
                    {"k": key, "t": t.f.tenant, "p": project, "d": dimension},
                )
                for position in range(n, 121, 8):
                    actor = actors[0] if position < 73 else background[(position - 73) % 10]
                    connection.execute(
                        text(
                            "INSERT INTO access_principal_grants(tenant_id,project_id,"
                            "principal_kind,principal_id,key_id,source_kind,source_id) "
                            "VALUES(:t,:p,'user',:a,:k,'direct',gen_random_uuid())"
                        ),
                        {"t": t.f.tenant, "p": project, "a": actor, "k": key},
                    )
            connection.execute(text("ANALYZE access_principal_grants"))
        yield t, actors
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM projects WHERE id=ANY(:ids)"), {"ids": project_ids}
            )


def test_warm_membership_seeks_exact_keys_and_preserves_every_visible_row(
    owner_engine, skewed_team, record_property
):
    t, actors = skewed_team
    with owner_engine.begin() as connection:
        actual = connection.execute(
            text(
                "SELECT principal_kind,principal_id,tuple_id FROM principal_visible_tuples "
                "WHERE project_id=:p ORDER BY 1,2,3"
            ),
            {"p": t.f.project},
        ).all()
        expected = connection.execute(
            text(
                "SELECT DISTINCT g.principal_kind,g.principal_id,t.id FROM access_tuples t "
                "CROSS JOIN LATERAL jsonb_array_elements(t.scope_requirements) r(value) "
                "JOIN access_principal_grants g ON g.project_id=t.project_id "
                "AND g.key_id=(r.value->'acceptable_keys'->>0)::uuid "
                "WHERE t.project_id=:p ORDER BY 1,2,3"
            ),
            {"p": t.f.project},
        ).all()
        assert actual == expected and len(actual) == 7_051
        scopes = connection.scalar(
            text(
                "SELECT jsonb_build_array(jsonb_build_object('dimension_id',dimension_id,"
                "'acceptable_keys',jsonb_build_array(id))) FROM access_keys "
                "WHERE project_id=:p AND dimension_id IN (SELECT id FROM access_dimensions "
                "WHERE project_id=:p AND lodge_access_local_key(key) LIKE 'index-%') "
                "ORDER BY id DESC LIMIT 1"
            ),
            {"p": t.f.project},
        )
        for turn in range(8):
            plan = connection.scalar(
                text(
                    "EXPLAIN(ANALYZE,BUFFERS,FORMAT JSON) SELECT lodge_private.tuple_allows("
                    ":p,CAST(:s AS jsonb),ARRAY[]::uuid[],'user',:a)"
                ),
                {"p": t.f.project, "s": json.dumps(scopes), "a": actors[0]},
            )[0]
            record_property(f"warm_membership_{turn}", json.dumps(plan))
            if turn >= 5:
                blocks = plan["Plan"].get("Shared Hit Blocks", 0)
                blocks += plan["Plan"].get("Shared Read Blocks", 0)
                assert blocks < 64, plan
        pairs = connection.execute(
            text(
                "SELECT dimension_id,id FROM access_keys WHERE project_id=:p "
                "AND dimension_id IN (SELECT id FROM access_dimensions WHERE project_id=:p "
                "AND lodge_access_local_key(key) LIKE 'index-%') ORDER BY id DESC LIMIT 16"
            ),
            {"p": t.f.project},
        ).all()
        grant_count = connection.scalar(text("SELECT count(*) FROM access_principal_grants"))
        for turn in range(8):
            scope = [
                {"dimension_id": str(dimension), "acceptable_keys": [str(key)]}
                for dimension, key in pairs[turn * 2 : turn * 2 + 2]
            ]
            before = connection.scalar(
                text("SELECT count(*) FROM access_tuples WHERE project_id=:p"),
                {"p": t.f.project},
            )
            plan = connection.scalar(
                text(
                    "EXPLAIN(ANALYZE,BUFFERS,FORMAT JSON) SELECT lodge_intern_access_tuple("
                    ":p,CAST(:s AS jsonb),ARRAY[]::uuid[])"
                ),
                {"p": t.f.project, "s": json.dumps(scope)},
            )[0]
            record_property(f"new_tuple_{turn}", json.dumps(plan))
            blocks = plan["Plan"].get("Shared Hit Blocks", 0)
            blocks += plan["Plan"].get("Shared Read Blocks", 0)
            assert blocks < grant_count * 4, plan
            after = connection.scalar(
                text("SELECT count(*) FROM access_tuples WHERE project_id=:p"),
                {"p": t.f.project},
            )
            assert after == before + 1
            visible = connection.scalars(
                text(
                    "SELECT principal_id FROM principal_visible_tuples WHERE tuple_id IN ("
                    "SELECT id FROM access_tuples WHERE project_id=:p "
                    "AND scope_requirements @> CAST(:s AS jsonb))"
                ),
                {"p": t.f.project, "s": json.dumps(scope)},
            ).all()
            assert visible == [actors[0]]


def test_private_file_root_commit_after_full_skew_retains_owner_only_access(
    engine, owner_engine, skewed_team, tmp_path: Path
):
    t, _actors = skewed_team
    with owner_engine.connect() as connection:
        before = connection.scalar(
            text("SELECT count(*) FROM access_tuples WHERE project_id=:p"), {"p": t.f.project}
        )
    storage = LocalFilesystemBackend(tmp_path)
    payload = b"A complete private file written after the global grant population was loaded."
    with person(engine, t, t.alice, personal=True) as session:
        file = create_file_asset(
            session,
            project_id=t.f.project,
            tenant_id=t.f.tenant,
            created_by=t.alice,
            data=payload,
            filename="private.txt",
            content_type="text/plain",
            object_storage=storage,
        )
        ident, blob = file.id, file.blob_key
        session.commit()
    assert storage.get(blob) == payload
    with owner_engine.connect() as connection:
        after = connection.scalar(
            text("SELECT count(*) FROM access_tuples WHERE project_id=:p"), {"p": t.f.project}
        )
        assert after > before
        assert connection.scalar(
            text(
                "SELECT own_access_tuple_id IS NOT NULL AND access_tuple_id IS NOT NULL "
                "FROM files WHERE id=:id"
            ),
            {"id": ident},
        )
    for actor, allowed in ((t.alice, True), (t.bob, False), (t.admin, False)):
        with person(engine, t, actor) as session:
            assert (session.get(FileAsset, ident) is not None) is allowed
