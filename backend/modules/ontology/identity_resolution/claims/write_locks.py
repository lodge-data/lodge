"""Transaction-scoped ownership for identifier-claim writers."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from datetime import timedelta
from time import monotonic, sleep
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

ClaimWriteScope = tuple[uuid.UUID | None, uuid.UUID, uuid.UUID | None]

#: How long one claim writer waits for another's batch drain to commit.
CLAIM_WRITE_LOCK_WAIT = timedelta(minutes=30)
CLAIM_WRITE_LOCK_POLL = timedelta(seconds=1)
#: One request-sized create holds a value lock; waiters poll briefly.
IDENTIFIER_VALUE_LOCK_WAIT = timedelta(seconds=30)
IDENTIFIER_VALUE_LOCK_POLL = timedelta(milliseconds=50)


def acquire_identifier_claim_write_lock(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Serialize claim writers for one tenant/project/branch transaction."""

    if session.get_bind().dialect.name != "postgresql":
        return
    scope = ":".join(
        (
            str(tenant_id or "global"),
            str(project_id),
            str(project_branch_id or "main"),
            "identifier-claim-write",
        )
    )
    # Poll a try-lock instead of blocking: the run kinds cap ``lock_timeout``
    # at 15s so a writer never waits forever on a row lock, but a parallel
    # materialization lane legitimately holds this scope for a whole batch
    # drain, and a waiter that hits ``lock_timeout`` aborts its own batch.
    # Each attempt is a statement, so the wait never idles the transaction.
    _poll_advisory_xact_lock(session, scope, wait=CLAIM_WRITE_LOCK_WAIT, poll=CLAIM_WRITE_LOCK_POLL)


def acquire_identifier_value_locks(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    values: Iterable[tuple[str, str]],
) -> None:
    """Serialize writers that would claim the same identifier for one entity type.

    Keyed by (tenant, project, entity type, namespace, normalized value) and
    not by branch, so a Main and a branch writer of the same value also queue.
    The locks are taken in sorted order and held until COMMIT.
    """

    if session.get_bind().dialect.name != "postgresql":
        return
    for namespace_name, normalized_value in sorted(set(values)):
        scope = ":".join(
            (
                str(tenant_id or "global"),
                str(project_id),
                entity_type_name,
                namespace_name,
                normalized_value,
                "identifier-value-write",
            )
        )
        _poll_advisory_xact_lock(
            session, scope, wait=IDENTIFIER_VALUE_LOCK_WAIT, poll=IDENTIFIER_VALUE_LOCK_POLL
        )


def acquire_entity_name_lock(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    normalized_name: str,
) -> None:
    """Serialize creates, without identifiers, of one name for one entity type.

    The same-name check before such a create is a read with no unique index
    behind it, so two concurrent creates of one name would both pass it. Keyed
    like the identifier value locks (not by branch) and held until COMMIT, so
    the second create's check sees the first one's entity.
    """

    if session.get_bind().dialect.name != "postgresql":
        return
    scope = ":".join(
        (
            str(tenant_id or "global"),
            str(project_id),
            entity_type_name,
            normalized_name,
            "entity-name-create",
        )
    )
    _poll_advisory_xact_lock(
        session, scope, wait=IDENTIFIER_VALUE_LOCK_WAIT, poll=IDENTIFIER_VALUE_LOCK_POLL
    )


def acquire_relationship_create_lock(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_type: str,
) -> None:
    """Serialize request-facing creates of one edge (from, to, type).

    ``create_relationship`` reads for an existing edge and inserts when none is
    found, with no unique index behind the read, so a request and its retry
    could both insert. Only the request-facing create route calls this: bulk
    writers never race their own retries and take no new lock, and the routes
    that create an edge through a graph fact proposal are already serialized by
    the proposal's and the relationship contribution's unique keys.

    Lock order: the caller takes this immediately before the create, the
    point where ``create_relationship`` takes the same key for a qualified
    type. ``create_relationship`` then asks for that key again, and
    Postgres grants it at once to the backend that holds it, so a qualified
    create still holds one lock on the edge, taken in the same place as
    before. For an unqualified type no other writer ever takes this key, so
    the lock cannot join a cycle with a bulk writer. A request holds at most
    one such key, so two requests cannot deadlock on each other either. The
    wait is a polled try-lock that never blocks inside Postgres; after
    ``IDENTIFIER_VALUE_LOCK_WAIT`` it raises ``TimeoutError``.
    """

    if session.get_bind().dialect.name != "postgresql":
        return
    # The exact key create_relationship takes for a qualified type.
    scope = (
        f"ontology:qualified-relationship:{tenant_id}:{project_id}:"
        f"{project_branch_id}:{from_entity_id}:{to_entity_id}:{relationship_type}"
    )
    _poll_advisory_xact_lock(
        session, scope, wait=IDENTIFIER_VALUE_LOCK_WAIT, poll=IDENTIFIER_VALUE_LOCK_POLL
    )


def _poll_advisory_xact_lock(
    session: Session, scope: str, *, wait: timedelta, poll: timedelta
) -> None:
    deadline = monotonic() + wait.total_seconds()
    while True:
        acquired = session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:scope, 0))"),
            {"scope": scope},
        ).scalar()
        if acquired:
            return
        if monotonic() >= deadline:
            raise TimeoutError(
                f"identifier claim write lock {scope} still held after {wait.total_seconds():.0f}s"
            )
        sleep(poll.total_seconds())


def acquire_identifier_claim_scope_locks(
    session: Session,
    scopes: Iterable[ClaimWriteScope],
) -> None:
    """Acquire exact writer scopes once in deterministic order."""

    with session.no_autoflush:
        for tenant_id, project_id, project_branch_id in sorted(
            set(scopes), key=lambda scope: tuple(str(value or "") for value in scope)
        ):
            acquire_identifier_claim_write_lock(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                project_branch_id=project_branch_id,
            )


def identifier_claim_value_scopes(values: Iterable[Mapping[str, Any]]) -> set[ClaimWriteScope]:
    """Return exact writer scopes represented by pending claim values."""

    return {
        (value.get("tenant_id"), value["project_id"], value.get("project_branch_id"))
        for value in values
    }


def acquire_identifier_claim_overlay_locks(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Serialize a resolver against every writer scope visible in its overlay."""

    scopes: list[ClaimWriteScope] = [(tenant_id, project_id, None)]
    if project_branch_id is not None:
        scopes.append((tenant_id, project_id, project_branch_id))
    acquire_identifier_claim_scope_locks(session, scopes)


__all__ = [
    "ClaimWriteScope",
    "acquire_identifier_claim_overlay_locks",
    "acquire_identifier_claim_scope_locks",
    "acquire_identifier_claim_write_lock",
    "acquire_identifier_value_locks",
    "identifier_claim_value_scopes",
]
