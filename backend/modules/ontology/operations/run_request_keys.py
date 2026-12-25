"""One ``Idempotency-Key``, one operation run.

Creating a run with ``execute: true`` commits the run and then applies its
effects, detached from the caller. A client that times out and retries would
otherwise create a second run and apply the effects twice, because the first
run, once finished, no longer blocks a new one on its target.

A key is scoped to its project and the person proposing (the key's owner):
two people never collide on one key, and one person's key never returns
another's run. A repeat with the same key and the same request returns the
original run in whatever state it has reached (waiting out an execution in
progress), without executing anything. The same key with a different request
is refused. The key is claimed under a
transaction-scoped advisory lock before the lookup, so concurrent first
attempts serialize: the second waits for the first to commit and then finds
its run. The partial unique index on the columns is the backstop.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_operation_vocabulary import IDEMPOTENCY_KEY_MAX_LENGTH
from backend.models.knowledge.ontology_operations import OntologyOperationRun


class IdempotencyKeyReused(Exception):
    """The key already names a run created from a different request."""

    def __init__(self) -> None:
        super().__init__(
            "This Idempotency-Key was already used for a different operation run request "
            "(operation type, target, parameters, connector, source refs, execute flag, or "
            "branch differ). Use a new key for a new request, and reuse a key only to "
            "retry the identical request."
        )


def request_digest(request: dict[str, Any], project_branch_id: uuid.UUID | None) -> str:
    """Fingerprint of what was asked, including the branch it was asked on."""

    canonical = {
        "request": request,
        "project_branch_id": str(project_branch_id) if project_branch_id else None,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def keyed_run(
    session: Session,
    *,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    idempotency_key: str,
    digest: str,
) -> OntologyOperationRun | None:
    """Claim the key for this transaction and return the run it already names.

    Raises :class:`IdempotencyKeyReused` when that run came from a different
    request. ``None`` means the caller creates the run, still holding the claim,
    and stores ``idempotency_key`` and ``digest`` on it before committing.
    """

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
        {"scope": f"ontology:operation-run-idempotency:{project_id}:{actor_id}:{idempotency_key}"},
    )
    # Every branch: the key is unique per project and proposer, so a reuse on
    # another branch must be seen (and refused by the digest), not missed.
    existing = session.exec(
        select(OntologyOperationRun)
        .where(
            col(OntologyOperationRun.project_id) == project_id,
            col(OntologyOperationRun.proposed_by) == actor_id,
            col(OntologyOperationRun.idempotency_key) == idempotency_key,
        )
        # Execution holds the run's row lock until its outcome commits, so a
        # retry that arrives mid-execution waits here and answers with it.
        .with_for_update(read=True)
        .execution_options(include_all_project_branches=True, populate_existing=True)
    ).one_or_none()
    if existing is None:
        return None
    if existing.request_digest != digest:
        raise IdempotencyKeyReused()
    return existing


__all__ = [
    "IDEMPOTENCY_KEY_MAX_LENGTH",
    "IdempotencyKeyReused",
    "keyed_run",
    "request_digest",
]
