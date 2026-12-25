"""The tenant backfill fixes exactly the rows that contradict their parent, and reverts."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.core.db.tenant_backfill import (
    LEDGER_TABLE,
    revert_tenant_backfill,
    run_tenant_backfill,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def rows(owner_engine: Engine) -> Iterator[dict[str, uuid.UUID]]:
    ids = {
        name: uuid.uuid4()
        for name in (
            "tenant_old",
            "tenant_new",
            "user",
            "project",
            "run_moved",
            "run_right",
            "conversation",
            "message",
            "audit",
        )
    }
    with owner_engine.begin() as conn:
        for tenant in (ids["tenant_old"], ids["tenant_new"]):
            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, display_name, status, settings_json, "
                    "created_at, updated_at) VALUES (:id, :n, :s, :n, 'active', '{}'::jsonb, "
                    "now(), now())"
                ),
                {"id": tenant, "n": f"t-{tenant}", "s": f"t-{tenant.hex[:12]}"},
            )
        conn.execute(
            text(
                "INSERT INTO users (id, email, display_name, force_password_change, created_at, "
                "updated_at) VALUES (:id, :e, 'Backfill', false, now(), now())"
            ),
            {"id": ids["user"], "e": f"backfill-{ids['user']}@test.local"},
        )
        conn.execute(
            text(
                "INSERT INTO projects (id, name, owner_id, tenant_id, created_at, updated_at) "
                "VALUES (:id, 'Backfill', :owner, :tenant, now(), now())"
            ),
            {"id": ids["project"], "owner": ids["user"], "tenant": ids["tenant_new"]},
        )
        for run, tenant in (
            (ids["run_moved"], ids["tenant_old"]),
            (ids["run_right"], ids["tenant_new"]),
        ):
            conn.execute(
                text(
                    "INSERT INTO pipeline_runs (id, project_id, pipeline_type, tenant_id, "
                    "created_at, updated_at) "
                    "VALUES (:id, :project, 'backfill', :tenant, now(), now())"
                ),
                {"id": run, "project": ids["project"], "tenant": tenant},
            )
        conn.execute(
            text(
                "INSERT INTO pipeline_audit (id, run_id, item_id, action, timestamp, created_at, "
                "updated_at) VALUES (:id, :run, 'item', 'check', now(), now(), now())"
            ),
            {"id": ids["audit"], "run": ids["run_right"]},
        )
        conn.execute(
            text(
                "INSERT INTO conversations (id, project_id, user_id, created_at, updated_at) "
                "VALUES (:id, :project, :user, now(), now())"
            ),
            {"id": ids["conversation"], "project": ids["project"], "user": ids["user"]},
        )
        conn.execute(
            text(
                "INSERT INTO messages (id, conversation_id, role, content, created_at, updated_at) "
                "VALUES (:id, :conversation, 'user', 'hi', now(), now())"
            ),
            {"id": ids["message"], "conversation": ids["conversation"]},
        )
    yield ids
    with owner_engine.begin() as conn:
        conn.execute(text("DELETE FROM messages WHERE id = :id"), {"id": ids["message"]})
        conn.execute(text("DELETE FROM conversations WHERE id = :id"), {"id": ids["conversation"]})
        conn.execute(text("DELETE FROM pipeline_audit WHERE id = :id"), {"id": ids["audit"]})
        conn.execute(
            text("DELETE FROM pipeline_runs WHERE id = ANY(:ids)"),
            {"ids": [ids["run_moved"], ids["run_right"]]},
        )
        conn.execute(text("DELETE FROM projects WHERE id = :id"), {"id": ids["project"]})
        conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": ids["user"]})
        conn.execute(
            text("DELETE FROM tenants WHERE id = ANY(:ids)"),
            {"ids": [ids["tenant_old"], ids["tenant_new"]]},
        )
        if conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": LEDGER_TABLE}).scalar():
            conn.execute(
                text(f"DELETE FROM {LEDGER_TABLE} WHERE row_key ->> 'id' = ANY(:ids)"),
                {"ids": [str(value) for value in ids.values()]},
            )


def _tenant(owner_engine: Engine, table: str, row_id: uuid.UUID):
    with owner_engine.connect() as conn:
        return conn.execute(
            text(f"SELECT tenant_id FROM {table} WHERE id = :id"), {"id": row_id}
        ).scalar_one()


def test_backfill_takes_the_parents_tenant_and_reverts(
    owner_engine: Engine, rows: dict[str, uuid.UUID]
) -> None:
    new, old = rows["tenant_new"], rows["tenant_old"]
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        changed = run_tenant_backfill(conn, batch_size=1)

    assert _tenant(owner_engine, "pipeline_runs", rows["run_moved"]) == new
    assert _tenant(owner_engine, "pipeline_runs", rows["run_right"]) == new
    assert _tenant(owner_engine, "conversations", rows["conversation"]) == new
    assert _tenant(owner_engine, "messages", rows["message"]) == new
    assert _tenant(owner_engine, "pipeline_audit", rows["audit"]) == new
    assert changed["pipeline_runs"] >= 1 and changed["messages"] >= 1
    with owner_engine.connect() as conn:
        ledgered = conn.execute(
            text(
                f"SELECT table_name, previous_tenant_id FROM {LEDGER_TABLE} "
                "WHERE row_key ->> 'id' = ANY(:ids)"
            ),
            {"ids": [str(rows[k]) for k in ("run_moved", "conversation", "message", "audit")]},
        ).all()
    assert sorted(ledgered) == sorted(
        [
            ("pipeline_runs", old),
            ("conversations", None),
            ("messages", None),
            ("pipeline_audit", None),
        ]
    )

    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        revert_tenant_backfill(conn)

    assert _tenant(owner_engine, "pipeline_runs", rows["run_moved"]) == old
    assert _tenant(owner_engine, "conversations", rows["conversation"]) is None
    assert _tenant(owner_engine, "messages", rows["message"]) is None
    assert _tenant(owner_engine, "pipeline_audit", rows["audit"]) is None
    assert _tenant(owner_engine, "pipeline_runs", rows["run_right"]) == new


def test_backfill_is_safe_to_rerun(owner_engine: Engine, rows: dict[str, uuid.UUID]) -> None:
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        run_tenant_backfill(conn)
        again = run_tenant_backfill(conn)
    assert all(count == 0 for count in again.values()), again


@pytest.fixture
def member_rows(owner_engine: Engine) -> Iterator[dict[str, uuid.UUID]]:
    ids = {name: uuid.uuid4() for name in ("tenant", "member", "usage", "search")}
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tenants (id, name, slug, display_name, status, settings_json, "
                "created_at, updated_at) VALUES (:id, :n, :s, :n, 'active', '{}'::jsonb, "
                "now(), now())"
            ),
            {"id": ids["tenant"], "n": f"t-{ids['tenant']}", "s": f"t-{ids['tenant'].hex[:12]}"},
        )
        conn.execute(
            text(
                "INSERT INTO users (id, email, display_name, force_password_change, tenant_id, "
                "created_at, updated_at) VALUES (:id, :e, 'Member', false, :tenant, now(), now())"
            ),
            {
                "id": ids["member"],
                "e": f"member-{ids['member']}@test.local",
                "tenant": ids["tenant"],
            },
        )
        conn.execute(
            text(
                "INSERT INTO token_usage (id, provider, model_id, cached_input_tokens, user_id) "
                "VALUES (:id, 'test', 'test-model', 0, :user)"
            ),
            {"id": ids["usage"], "user": ids["member"]},
        )
        conn.execute(
            text("INSERT INTO search_queries (id, user_id, q) VALUES (:id, :user, 'q')"),
            {"id": ids["search"], "user": ids["member"]},
        )
    yield ids
    with owner_engine.begin() as conn:
        conn.execute(text("DELETE FROM token_usage WHERE id = :id"), {"id": ids["usage"]})
        conn.execute(text("DELETE FROM search_queries WHERE id = :id"), {"id": ids["search"]})
        conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": ids["member"]})
        conn.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": ids["tenant"]})
        conn.execute(
            text(f"DELETE FROM {LEDGER_TABLE} WHERE row_key ->> 'id' = ANY(:ids)"),
            {"ids": [str(ids["usage"]), str(ids["search"])]},
        )


def test_a_members_usage_and_searches_take_the_members_tenant(
    owner_engine: Engine, member_rows: dict[str, uuid.UUID]
) -> None:
    # A tenant member's usage written without a tenant would be left out of
    # the member's export and erasure once tenants are policed.
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        run_tenant_backfill(conn)
    assert _tenant(owner_engine, "token_usage", member_rows["usage"]) == member_rows["tenant"]
    assert _tenant(owner_engine, "search_queries", member_rows["search"]) == member_rows["tenant"]

    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        revert_tenant_backfill(conn)
    assert _tenant(owner_engine, "token_usage", member_rows["usage"]) is None
    assert _tenant(owner_engine, "search_queries", member_rows["search"]) is None
