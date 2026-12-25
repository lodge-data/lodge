"""Grant additions preserve existing visibility and evaluate complete requirements."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text

from backend.tests.support.data_access import access_fixture as access_fixture


def _tuple(connection, fixture, keys=(), *, markings=()):
    scopes = (
        [{"dimension_id": str(fixture.dimension), "acceptable_keys": [str(k) for k in keys]}]
        if keys
        else []
    )
    return connection.scalar(
        text("SELECT lodge_intern_access_tuple(:p, CAST(:s AS jsonb), CAST(:m AS uuid[]))"),
        {"p": fixture.project, "s": json.dumps(scopes), "m": list(markings)},
    )


def _grant(connection, fixture, *, key=None, dimension=None, principal="holder"):
    source = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO access_principal_grants(tenant_id, project_id, principal_kind, "
            "principal_id, key_id, dimension_id, source_kind, source_id) "
            "VALUES (:t, :p, 'user', :u, :k, :d, 'direct', :s)"
        ),
        {
            "t": fixture.tenant,
            "p": fixture.project,
            "u": principal,
            "k": key,
            "d": dimension,
            "s": source,
        },
    )
    return source


def _visible(connection, fixture, principal="holder"):
    return set(
        connection.scalars(
            text(
                "SELECT tuple_id FROM principal_visible_tuples WHERE project_id=:p "
                "AND principal_kind='user' AND principal_id=:u"
            ),
            {"p": fixture.project, "u": principal},
        )
    )


@pytest.mark.parametrize("access_fixture", [None, "legacy"], indirect=True)
def test_additions_preserve_rows_and_require_all_scopes_and_markings(owner_engine, access_fixture):
    f = access_fixture
    with owner_engine.begin() as c:
        first = _tuple(c, f, [f.first])
        second = _tuple(c, f, [f.second])
        marked = _tuple(c, f, [f.second], markings=[f.marking])
        marking_only = _tuple(c, f, markings=[f.marking])
        # An empty acceptable-key clause remains impossible even with a whole-dimension grant.
        impossible = c.scalar(
            text(
                "SELECT lodge_intern_access_tuple(:p, jsonb_build_array(jsonb_build_object("
                "'dimension_id', CAST(:d AS text), 'acceptable_keys', '[]'::jsonb)), '{}'::uuid[])"
            ),
            {"p": f.project, "d": f.dimension},
        )
        _grant(c, f, key=f.first)
        assert _visible(c, f) == {first}
        existing = c.scalar(
            text(
                "SELECT ctid::text FROM principal_visible_tuples WHERE tuple_id=:t "
                "AND principal_id='holder'"
            ),
            {"t": first},
        )
        _grant(c, f, key=f.second)
        assert _visible(c, f) == {first, second}
        assert (
            c.scalar(
                text(
                    "SELECT ctid::text FROM principal_visible_tuples WHERE tuple_id=:t "
                    "AND principal_id='holder'"
                ),
                {"t": first},
            )
            == existing
        )
        marking_source = _grant(c, f, key=f.marking)
        assert _visible(c, f) == {first, second, marked, marking_only}
        assert not _visible(c, f, "other")
        _grant(c, f, dimension=f.dimension, principal="other")
        assert _visible(c, f, "other") == {first, second}
        assert impossible not in _visible(c, f, "other")
        # UPDATE and DELETE must still revoke immediately, including compound requirements.
        c.execute(
            text("UPDATE access_principal_grants SET principal_id='recipient' WHERE source_id=:s"),
            {"s": marking_source},
        )
        assert _visible(c, f) == {first, second}
        assert _visible(c, f, "recipient") == {marking_only}
        c.execute(
            text("DELETE FROM access_principal_grants WHERE source_id=:s"), {"s": marking_source}
        )
        assert not _visible(c, f, "recipient")


def test_private_create_grant_does_not_call_full_visibility_refresh(owner_engine, access_fixture):
    f = access_fixture
    # A function-level mutation makes any INSERT path that rebuilds a person's
    # visibility fail. Everything rolls back, including this test's replacement.
    with owner_engine.connect() as c:
        transaction = c.begin()
        try:
            first = _tuple(c, f, [f.first])
            _grant(c, f, key=f.first)
            c.execute(
                text("""
                CREATE OR REPLACE FUNCTION public.lodge_refresh_access_visibility(
                    p_project uuid,p_kind text,p_id text)
                RETURNS void LANGUAGE plpgsql AS $fn$
                BEGIN RAISE EXCEPTION 'full refresh on grant addition'; END $fn$
            """)
            )
            # Duplicate effective grants, batched principals and an empty INSERT
            # are all normal call sites. None may rebuild the old visibility.
            c.execute(
                text(
                    "INSERT INTO access_principal_grants(tenant_id, project_id, principal_kind, "
                    "principal_id, key_id, source_kind, source_id) "
                    "SELECT :t, :p, 'user', u, :k, 'direct', gen_random_uuid() "
                    "FROM unnest(ARRAY['holder','other']) u"
                ),
                {"t": f.tenant, "p": f.project, "k": f.first},
            )
            c.execute(
                text(
                    "INSERT INTO access_principal_grants SELECT * "
                    "FROM access_principal_grants WHERE false"
                )
            )
            assert _visible(c, f) == {first}
            assert _visible(c, f, "other") == {first}
        finally:
            transaction.rollback()
