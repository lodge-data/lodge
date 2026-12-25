"""Scope lineage stays restrictive through graph edits, cycles and source changes."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.support import legacy_subject_scopes as legacy
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision


def _set(connection, fixture, target, source, keys):
    scopes = [{"dimension_id": str(fixture.dimension), "acceptable_keys": [str(k)]} for k in keys]
    connection.execute(
        text(
            "SELECT lodge_set_access_contributions(:p,'direct',:s,jsonb_build_array("
            "jsonb_build_object('target_kind','entity','target_id',CAST(:id AS text),'tuple_id',"
            "lodge_intern_access_tuple(:p,CAST(:scopes AS jsonb),'{}'::uuid[]))))"
        ),
        {"p": fixture.project, "s": source, "id": target, "scopes": json.dumps(scopes)},
    )


def _edge(connection, f, upstream, downstream):
    return legacy.insert(
        connection,
        "asset_edges",
        tenant_id=f.tenant,
        upstream_kind="entity",
        upstream_id=upstream,
        downstream_kind="entity",
        downstream_id=downstream,
        edge_type="derived_from",
    )


def _visible(engine, f, targets):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        return set(
            session.scalars(text("SELECT id FROM entities WHERE id=ANY(:ids)"), {"ids": targets})
        )


@at_access_revision("0705")
def test_scope_lineage_changes_and_cycles_fail_closed(engine, owner_engine, access_fixture):
    f = access_fixture
    source, independent = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as c:
        a, b, d = [legacy.entity(c, f.project, f.tenant, "record", name, {}) for name in "abd"]
        _set(c, f, a, source, [f.first])
        ab = _edge(c, f, a, b)
        _edge(c, f, b, d)
    assert _visible(engine, f, [a, b, d]) == set()

    with owner_engine.begin() as c:
        # A cycle cannot make a restriction disappear or keep it alive after
        # the original independent contribution is withdrawn.
        _edge(c, f, d, a)
        _set(c, f, a, source, [])
    assert _visible(engine, f, [a, b, d]) == {a, b, d}

    with owner_engine.begin() as c:
        _set(c, f, a, source, [f.first])
        _set(c, f, b, independent, [f.second])
    assert _visible(engine, f, [a, b, d]) == set()
    with owner_engine.begin() as c:
        _set(c, f, a, source, [])
    assert _visible(engine, f, [a, b, d]) == set(), (
        "the independent source still restricts the cycle"
    )
    with owner_engine.begin() as c:
        _set(c, f, b, independent, [])
    assert _visible(engine, f, [a, b, d]) == {a, b, d}

    with owner_engine.begin() as c:
        _set(c, f, a, source, [f.first])
        c.execute(text("DELETE FROM asset_edges WHERE id=:id"), {"id": ab})
    assert _visible(engine, f, [a, b, d]) == {b, d}
    with owner_engine.begin() as c:
        # Repointing an existing edge withdraws its previous target's source.
        replacement = _edge(c, f, a, b)
        c.execute(
            text("UPDATE asset_edges SET downstream_id=:d WHERE id=:id"),
            {"id": replacement, "d": d},
        )
    assert _visible(engine, f, [a, b, d]) == {b}

    with owner_engine.begin() as locked:
        locked.execute(text("SELECT lodge_private.marking_project_fence(:p)"), {"p": f.project})
        with pytest.raises(DBAPIError) as error, owner_engine.begin() as c:
            _edge(c, f, a, b)
        assert error.value.orig.pgcode == "55P03"
    assert _visible(engine, f, [a, b, d]) == {b}



@at_access_revision("0704")
def test_upgrade_backfills_existing_scope_lineage_without_subject_policies(
    engine, owner_engine, access_fixture
):
    from alembic import command

    from backend.tests.support.historical_access import migration_config

    f = access_fixture
    with owner_engine.begin() as c:
        upstream = legacy.entity(c, f.project, f.tenant, "record", "source", {})
        downstream = legacy.entity(c, f.project, f.tenant, "record", "derived", {})
        _set(c, f, upstream, uuid.uuid4(), [f.first])
        _edge(c, f, upstream, downstream)
    assert _visible(engine, f, [upstream, downstream]) == {downstream}
    command.upgrade(migration_config(owner_engine), "0705")
    assert _visible(engine, f, [upstream, downstream]) == set()
