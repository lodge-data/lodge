"""A member probe of a revision's effective set uses the member index.

Endpoint identity reads probe ``revision_id = :revision AND member_entity_id =
:entity`` once per endpoint. Statistics that know only one large revision cost
every other revision at one row, and the revision-only index then won, reading
every member of the probed revision per endpoint. With every revision in the
statistics the unique member index answers the probe, and migration 0906 keeps
the table analyzed after every revision's set is written.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.project_read_world import add_project, add_user

pytestmark = pytest.mark.integration

_MEMBER_INDEX = "uq_entity_graph_effective_membership_member"


def _revision(connection: Any, project: uuid.UUID, number: int) -> uuid.UUID:
    revision = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO entity_graph_revisions (id, project_id, tenant_id, revision_number, "
            "status, source_kind, created_at, updated_at) "
            "VALUES (:id, :project, :tenant, :number, 'superseded', 'test', now(), now())"
        ),
        {"id": revision, "project": project, "tenant": DEFAULT_TEST_TENANT_ID, "number": number},
    )
    return revision


def _members(connection: Any, revision: uuid.UUID, count: int) -> None:
    connection.execute(
        text(
            "INSERT INTO entity_graph_effective_memberships (id, tenant_id, revision_id, "
            "canonical_entity_id, member_entity_id, membership_status, created_at, updated_at) "
            "SELECT gen_random_uuid(), :tenant, :revision, gen_random_uuid(), gen_random_uuid(), "
            "'merged', now(), now() FROM generate_series(1, :count)"
        ),
        {"tenant": DEFAULT_TEST_TENANT_ID, "revision": revision, "count": count},
    )


def test_a_member_probe_uses_the_member_index_once_revisions_are_analyzed(
    owner_engine: Any,
) -> None:
    user, project = uuid.uuid4(), uuid.uuid4()
    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            add_user(connection, user, DEFAULT_TEST_TENANT_ID)
            add_project(connection, project, DEFAULT_TEST_TENANT_ID, user)
            known = _revision(connection, project, 1)
            _members(connection, known, 20_000)
            small = _revision(connection, project, 2)
            _members(connection, small, 935)
            connection.execute(text("ANALYZE entity_graph_effective_memberships"))

            plan = "\n".join(
                row[0]
                for row in connection.execute(
                    text(
                        "EXPLAIN SELECT canonical_entity_id "
                        "FROM entity_graph_effective_memberships "
                        "WHERE revision_id = :revision AND member_entity_id = :member"
                    ),
                    {"revision": small, "member": uuid.uuid4()},
                )
            )
        finally:
            transaction.rollback()

    assert _MEMBER_INDEX in plan, plan


def test_the_effective_set_is_reanalyzed_after_a_small_revision(owner_engine: Any) -> None:
    with owner_engine.connect() as connection:
        options = connection.execute(
            text(
                "SELECT reloptions FROM pg_class "
                "WHERE oid = 'entity_graph_effective_memberships'::regclass"
            )
        ).scalar_one()

    assert set(options) >= {
        "autovacuum_analyze_scale_factor=0",
        "autovacuum_analyze_threshold=200",
    }
