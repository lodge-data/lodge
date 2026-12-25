"""Read only the immutable files explicitly included in a standard publication."""

import uuid

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.migrations.release import revision_is_applied
from backend.modules.modeling.runner_protocol import RunnerIdentity


def require_standard_artifacts(session: Session) -> None:
    if not revision_is_applied(session, "0834_standard_model_artifacts"):
        raise HTTPException(409, "Standard model downloads are awaiting runtime convergence")


def standard_artifact_location(
    session: Session,
    *,
    runner: RunnerIdentity,
    token_hash: str,
    publication_id: uuid.UUID,
    path: str,
) -> dict:
    """Resolve a source only after the database checks the runner and publication."""
    require_standard_artifacts(session)
    if runner.tenant_id is None:
        raise HTTPException(403, "An organization runner is required")
    payload, signature = sign_auth_assertion(
        "lodge-db:standard-model-artifact",
        {
            "runner_id": str(runner.id),
            "tenant_id": str(runner.tenant_id),
            "token_hash": token_hash,
            "publication_id": str(publication_id),
            "path": path,
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "backend": session.scalar(text("SELECT pg_backend_pid()")),
        },
    )
    try:
        with session.begin_nested():
            location = session.scalar(
                text("SELECT public.lodge_standard_model_artifact(:payload,:signature)"),
                {"payload": payload, "signature": signature},
            )
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) in {"42501", "55000"}:
            raise HTTPException(404, "Standard model artifact unavailable") from None
        raise
    if not isinstance(location, dict):
        raise HTTPException(404, "Standard model artifact unavailable")
    return location
