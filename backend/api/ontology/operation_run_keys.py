"""The ``Idempotency-Key`` boundary of operation run creation.

See :mod:`backend.modules.ontology.operations.run_request_keys` for the
contract. This module turns it into the route's header, its replayed response
and its 409.
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import Header, HTTPException, status
from sqlmodel import Session

from backend.api.ontology.operations_context import _run_reads_with_context
from backend.api.ontology.operations_schemas import OperationRunCreate, OperationRunRead
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.operations.run_request_keys import (
    IDEMPOTENCY_KEY_MAX_LENGTH,
    IdempotencyKeyReused,
    keyed_run,
    request_digest,
)

IDEMPOTENCY_KEY_HEADER: Optional[str] = Header(
    default=None,
    alias="Idempotency-Key",
    min_length=1,
    max_length=IDEMPOTENCY_KEY_MAX_LENGTH,
    # Visible ASCII, as the SDKs and the App Workspace bridge require.
    pattern=r"^[\x21-\x7e]+$",
    description=(
        "Makes the request safe to retry. Re-sending the same key with the same request "
        "returns the run it created, in its current status, and executes nothing again. "
        "The same key with a different request is a 409. Scoped to the project and the "
        "caller."
    ),
)


def keyed_request_digest(body: OperationRunCreate, idempotency_key: str | None) -> str | None:
    """The digest stored with a keyed run; ``None`` when the request has no key."""

    if idempotency_key is None:
        return None
    return request_digest(body.model_dump(mode="json"), current_project_branch_id())


def replay_keyed_run(
    session: Session,
    *,
    idempotency_key: str | None,
    digest: str | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    caller_capabilities: frozenset[str],
) -> OperationRunRead | None:
    """The run this key already created, or ``None`` to create it under the claim."""

    if idempotency_key is None or digest is None:
        return None
    try:
        existing = keyed_run(
            session,
            project_id=project_id,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
            digest=digest,
        )
    except IdempotencyKeyReused as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if existing is None:
        return None
    return _run_reads_with_context(session, [existing], caller_capabilities=caller_capabilities)[0]


__all__ = ["IDEMPOTENCY_KEY_HEADER", "keyed_request_digest", "replay_keyed_run"]
