"""The database refuses audit_log writes that would break the hash chain.

Migration 0887's trigger is the backstop behind ``HASH_CHAINED_TABLES``: a
DELETE, TRUNCATE, or hashed-column UPDATE fails unless the transaction opened
the guard, and only the evidence-gated repair opens it.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select

from backend.core.db.tenant_policies import HASH_CHAINED_TABLES
from backend.core.ops.audit_chain import verify_chain
from backend.core.ops.audit_chain_maintenance import (
    CHAIN_REPAIR_SETTING,
    repair_known_mutations,
)
from backend.core.ops.audit_log import record_event
from backend.models.audit.logs import AuditLog
from backend.tests.support.audit_chain_tampering import (
    audit_chain_tampering,
    reset_audit_chain,
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.unit

_REFUSED = "audit_log is append-only"

#: One assignment per column the row hash covers, plus the chain links.
_HASHED_COLUMN_UPDATES = [
    "tenant_id = gen_random_uuid()",
    "prev_hash = repeat('0', 64)",
    "row_hash = repeat('0', 64)",
    "created_at = created_at - interval '1 day'",
    "actor_user_id = gen_random_uuid()",
    "actor_email = 'someone-else@example.org'",
    "details = '{\"tampered\": true}'::jsonb",
    "event_type = 'rewritten.event'",
    "outcome = 'failure'",
    "target_type = 'rewritten'",
    "target_id = 'rewritten'",
    "ip_address = '10.0.0.1'",
    "user_agent = 'rewritten'",
    "id = gen_random_uuid()",
]


def _fresh_chain(session: Session) -> AuditLog:
    """An empty chain plus one appended row, with the guard closed again."""
    reset_audit_chain(session)
    record_event(session=session, event_type="guard.probe", required=True)
    return session.scalars(select(AuditLog).where(AuditLog.event_type == "guard.probe")).one()


def test_every_hash_chained_table_has_the_guard(db_session: Session) -> None:
    guarded = set(
        db_session.execute(
            text(
                "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                "WHERE t.tgname = c.relname || '_chain_guard_row'"
            )
        ).scalars()
    )

    assert set(HASH_CHAINED_TABLES) <= guarded


def test_plain_delete_is_refused(db_session: Session) -> None:
    row = _fresh_chain(db_session)

    with pytest.raises(DBAPIError, match=_REFUSED), db_session.begin_nested():
        db_session.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": row.id})

    assert db_session.get(AuditLog, row.id) is not None


@pytest.mark.parametrize("assignment", _HASHED_COLUMN_UPDATES)
def test_hashed_column_update_is_refused(db_session: Session, assignment: str) -> None:
    row = _fresh_chain(db_session)

    with pytest.raises(DBAPIError, match=_REFUSED), db_session.begin_nested():
        db_session.execute(
            text(f"UPDATE audit_log SET {assignment} WHERE id = :id"), {"id": row.id}
        )

    assert verify_chain(db_session).ok is True


def test_updated_at_alone_may_change(db_session: Session) -> None:
    row = _fresh_chain(db_session)

    db_session.execute(
        text("UPDATE audit_log SET updated_at = now() + interval '1 hour' WHERE id = :id"),
        {"id": row.id},
    )

    assert verify_chain(db_session).ok is True


@pytest.mark.parametrize("statement", ["DELETE FROM audit_log", "TRUNCATE audit_log"])
def test_schema_owner_does_not_bypass_the_guard(db_session: Session, statement: str) -> None:
    row = _fresh_chain(db_session)

    with (
        pytest.raises(DBAPIError, match=_REFUSED),
        db_session.begin_nested(),
        schema_owner(db_session),
    ):
        db_session.execute(text(statement))

    assert db_session.get(AuditLog, row.id) is not None


def test_replica_replication_role_does_not_bypass_the_guard(db_session: Session) -> None:
    row = _fresh_chain(db_session)

    with (
        pytest.raises(DBAPIError, match=_REFUSED),
        db_session.begin_nested(),
        schema_owner(db_session),
    ):
        db_session.execute(text("SET LOCAL session_replication_role = replica"))
        db_session.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": row.id})

    assert db_session.get(AuditLog, row.id) is not None


def test_repair_opens_the_guard_for_itself_and_verifies(
    db_session: Session,
    tmp_path: Path,
) -> None:
    row = _fresh_chain(db_session)
    record_event(session=db_session, event_type="guard.after", required=True)
    with audit_chain_tampering(db_session):
        db_session.execute(
            text("UPDATE audit_log SET tenant_id = :tenant WHERE id = :id"),
            {"id": row.id, "tenant": uuid.uuid4()},
        )
        db_session.commit()
    guard = db_session.execute(
        text("SELECT current_setting(:name, true)"), {"name": CHAIN_REPAIR_SETTING}
    ).scalar_one()
    assert guard != "on"
    assert verify_chain(db_session).ok is False

    result = repair_known_mutations(db_session, evidence_path=tmp_path / "evidence.json")

    assert result.rows_rehashed == 2
    assert verify_chain(db_session).ok is True
