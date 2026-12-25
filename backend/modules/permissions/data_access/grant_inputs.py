"""Admit grant-driving data writes using the persisted initiating person's authority."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    in_http_request,
    principal_scope,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.permissions.data_access.admin_writes import (
    authorize_admin_transaction,
)
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.input_policy import allowed_input_purposes

# A save locks each record it touches. One larger than this is a bulk change and
# takes the project's lock instead of filling the database's shared lock table.
_MAX_RECORD_LOCKS = 500
# Writing any other kind takes the project's lock later in the same transaction,
# to place a library item for example. So does the first edit of a record on a
# branch, which copies its access. Those take it first, as they always have.
_SHARED_KINDS = frozenset({"entity", "relationship"})


def persisted_actor(session: Session, project_id: uuid.UUID, actor_id: uuid.UUID) -> Actor:
    """Resolve live authority; queued options and caller-supplied admin flags are irrelevant."""
    from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities

    row = session.execute(
        text(
            "SELECT u.is_admin AND (u.tenant_id IS NULL OR u.tenant_id=p.tenant_id) AS is_admin,"
            "p.tenant_id AS "
            "project_tenant FROM users u JOIN projects p ON p.id=:p "
            "WHERE u.id=:u AND u.is_active AND ((u.tenant_id IS NULL AND "
            "(u.is_admin OR p.tenant_id IS NULL)) OR EXISTS (SELECT 1 FROM tenant_memberships tm "
            "WHERE tm.user_id=u.id AND tm.tenant_id=p.tenant_id AND tm.is_active))"
        ),
        {"p": project_id, "u": actor_id},
    ).one_or_none()
    if row is None:
        raise PermissionError("The initiating person is no longer active in this organization")
    administrator = row.is_admin or "tenant.administer" in resolve_tenant_capabilities(
        session, tenant_id=row.project_tenant, user_id=actor_id, principal_kind="user"
    )
    return Actor(actor_id, administrator=administrator)


def may_change_access(session: Session, project_id: uuid.UUID, actor: Actor) -> bool:
    """Whether ``actor`` may change access rules in this project's organization."""
    from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities

    tenant_id = session.scalar(
        text("SELECT tenant_id FROM projects WHERE id=:p"), {"p": project_id}
    )
    return actor.administrator or "access.rules.write" in resolve_tenant_capabilities(
        session, tenant_id=tenant_id, user_id=actor.user_id, principal_kind="user"
    )


def lock_grant_input_writes(session: Session, project_id: uuid.UUID) -> None:
    """Take the transaction lock shared by protected writes and access refreshes."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": project_id},
    )


def wait_for_open_saves(session: Session, project_id: uuid.UUID) -> None:
    """Let saves checked against the current rules commit before one's key changes.

    A save holds the policy lock (1966) and then refers to the rule in its
    evidence. Deleting or renaming a rule locks that reference out, so doing it
    first and waiting for the save only at commit would deadlock.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1966))"),
        {"p": project_id},
    )


def save_shares_inputs(kind: str, records: int = 1) -> bool:
    """Whether this write is a person's save that needs only the shared locks."""
    return (
        in_http_request()
        and kind in _SHARED_KINDS
        and records <= _MAX_RECORD_LOCKS
        and current_project_branch_id() is None
    )


def share_access_inputs(
    session: Session,
    project_id: uuid.UUID,
    kind: str,
    target_ids: Sequence[uuid.UUID],
    linked_entity_ids: Sequence[uuid.UUID],
) -> None:
    """Hold what a person's save depends on until it commits, and nothing more.

    Those are the project's access rules and the access requirement of each record
    the save writes or links to. Both are shared: saves do not wait for each other,
    and a source refresh holds neither, so a save never waits for one. It waits only
    while a rule change commits, or while access to one of these records is being
    recalculated.
    """
    session.execute(
        text(
            "SELECT lodge_share_access_inputs(:p,:kind,CAST(:ids AS uuid[]),"
            "CAST(:entities AS uuid[]))"
        ),
        {
            "p": project_id,
            "kind": kind,
            "ids": list(target_ids),
            "entities": list(linked_entity_ids),
        },
    )


def authorize_grant_inputs(
    session: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    *,
    kind: str,
    target_ids: Iterable[uuid.UUID] = (),
    linked_entity_ids: Iterable[uuid.UUID] = (),
    mapping_id: uuid.UUID | None = None,
    materialization_id: uuid.UUID | None = None,
) -> None:
    """Authorize one transaction, including an exact persisted mapping output batch.

    ``linked_entity_ids`` are the endpoints of links this write creates.

    Call inside ``grant_input_writer`` for worker writes, and call again after
    each transaction checkpoint or in a fresh fenced side-write session.
    """
    if actor_id is None:
        return
    current = get_access_principal()
    if current is None or current.kind != "user" or current.principal_id != str(actor_id):
        raise PermissionError("The write initiator must match the authenticated person")
    identifiers = tuple(target_ids)
    targets = [f"{kind}:{identifier}" for identifier in identifiers]
    if mapping_id is not None and materialization_id is not None:
        targets.append(f"mapping:{mapping_id}:{materialization_id}")
    if not targets:
        return
    endpoints = tuple(linked_entity_ids)
    shares = save_shares_inputs(kind, len(identifiers) + len(endpoints))
    # Ordinary writes in an ungoverned project take no access lock. Recheck
    # admitted purposes after locking governed input.
    governed = bool(allowed_input_purposes(session, project_id, kind))
    # A new link inherits its endpoints' requirements even when no rule reads
    # links, so it always keeps them from changing until it commits.
    if shares and (governed or endpoints):
        share_access_inputs(session, project_id, kind, identifiers, endpoints)
    if not governed:
        return
    if not shares:
        lock_grant_input_writes(session, project_id)
    # The fixed-purpose probe reveals only this person's authorization. It does
    # not admit governance metadata reads for an ordinary content editor.
    for operation in allowed_input_purposes(session, project_id, kind):
        for start in range(0, len(targets), 1000):
            authorize_admin_transaction(
                session,
                project_id,
                actor_id,
                operation=operation,
                targets=targets[start : start + 1000],
            )


@contextmanager
def grant_input_writer(
    session: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    *,
    kind: str,
    target_ids: Iterable[uuid.UUID] = (),
    linked_entity_ids: Iterable[uuid.UUID] = (),
    mapping_id: uuid.UUID | None = None,
    materialization_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    lease_token: uuid.UUID | None = None,
    resolution_review_id: uuid.UUID | None = None,
) -> Iterator[None]:
    """Restore only the persisted initiator while the guarded worker writes data."""
    from backend.modules.permissions.data_access.source_input_authority import (
        source_input_admission,
    )

    identifiers = tuple(target_ids)
    if resolution_review_id is not None:
        from backend.modules.permissions.data_access.resolution_review_admission import (
            require_review_write,
        )

        require_review_write(session, project_id, actor_id, resolution_review_id, kind, identifiers)
    source = (
        source_input_admission(
            session,
            project_id,
            actor_id,
            run_id=run_id,
            lease_token=lease_token,
            mapping_id=mapping_id,
            materialization_id=materialization_id,
        )
        if run_id is not None and lease_token is not None
        else None
    )
    current = get_access_principal()
    if in_http_request() and (
        current is None or current.kind != "user" or current.principal_id != str(actor_id)
    ):
        raise PermissionError("The write initiator must match the authenticated person")
    tenant = session.scalar(text("SELECT tenant_id FROM projects WHERE id=:p"), {"p": project_id})
    effective_actor = source.actor_id if source is not None else actor_id
    principal = (
        AccessPrincipal("user", str(effective_actor)) if effective_actor is not None else None
    )
    with tenant_scope(tenant), principal_scope(principal):
        authorize_grant_inputs(
            session,
            project_id,
            effective_actor,
            kind=kind,
            target_ids=identifiers,
            linked_entity_ids=linked_entity_ids,
            mapping_id=mapping_id,
            materialization_id=materialization_id,
        )
        if source is not None:
            source.authorize(session, project_id, kind, identifiers)
        if kind in {"entity", "relationship", "asset_edge"}:
            from backend.modules.permissions.data_access.marking_lineage import (
                authorize_marking_lineage_inputs,
            )

            authorize_marking_lineage_inputs(
                session,
                worker={
                    "project": str(project_id),
                    "run": str(run_id),
                    "lease": str(lease_token),
                    "approvals": [str(identifier) for identifier in source.approvals]
                    if source
                    else [],
                }
                if run_id is not None and lease_token is not None
                else None,
            )
        yield
