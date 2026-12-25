"""Run test setup that needs schema-owner privileges.

Tests run as the non-owner runtime role. Some setup is legitimately
schema-level and has no runtime equivalent: installing or disabling triggers,
replaying an old migration step, creating fixture-only tables, or setting
``session_replication_role``. ``schema_owner`` switches the test's own
connection back to the owner for exactly that block, inside the same
transaction, so the setup still rolls back with the test.

The switch is transaction-local. A session-level ``SET ROLE`` issued inside a
transaction that later rolls back would be undone, and the pooled connection
would go back to the next test as the owner. A local switch always ends with
its transaction and falls back to the connection's startup role, the runtime
role, so a block must not span a commit.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.security.sql_safety import quote_ident
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim


@contextlib.contextmanager
def schema_owner(executor: Session | Connection) -> Iterator[None]:
    """Execute the enclosed statements as the schema owner."""
    # Restore exactly the role in effect before: the runtime role on test
    # sessions, the owner itself on setup connections.
    previous = executor.execute(text("SELECT current_setting('role')")).scalar_one()
    # NONE is the session user, the owner. RESET would mean the startup role,
    # which the test engine sets to the runtime role.
    executor.execute(text("SET LOCAL ROLE NONE"))
    try:
        yield
    finally:
        restore = "NONE" if previous == "none" else quote_ident(previous)
        # After a failure the transaction is aborted and refuses SET; ending it
        # restores the startup role on its own.
        with contextlib.suppress(DBAPIError):
            executor.execute(text(f"SET LOCAL ROLE {restore}"))


def detach_claim_tenant(session: Session, claim: EntityIdentifierClaim) -> None:
    """Leave an identifier claim whose tenant disagrees with its entity's.

    The record guard now copies the tenant from the entity, so only a row kept
    from before the guard can hold one.
    """
    session.flush()
    with schema_owner(session):
        session.execute(text("SET LOCAL session_replication_role = replica"))
        session.execute(
            text("UPDATE entity_identifier_claims SET tenant_id = NULL WHERE id = :id"),
            {"id": claim.id},
        )
        session.execute(text("SET LOCAL session_replication_role = origin"))
    session.refresh(claim)
    assert claim.tenant_id is None
