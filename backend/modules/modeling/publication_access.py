"""Read public model identities without borrowing the publisher's project authority."""

from __future__ import annotations

import hashlib
import json
import uuid

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.enterprise_hooks import LODGE_AI_DISABLED_DETAIL, lodge_ai_scoring_entitled
from backend.core.middleware.principal_context import get_access_principal
from backend.migrations.release import revision_is_applied
from backend.models.modeling.publications import PlatformModelBinding, PlatformModelPublication
from backend.models.modeling.serving import ModelDeployment
from backend.modules.modeling.shared_compute import (
    is_shared_provider_binding,
    shared_provider_identity,
)


def publications_active(session: Session) -> bool:
    return revision_is_applied(session, "0762")


def require_publications(session: Session) -> None:
    if not publications_active(session):
        raise HTTPException(409, "Shared model publications are awaiting runtime convergence")


def publication_role_entitled(role: str) -> bool:
    """M1 and M3 are standard offerings; M2 retains its plan entitlement."""
    return role in {"entity_extractor", "resolution_scorer"} or lodge_ai_scoring_entitled()


def require_publication_role(role: str) -> None:
    if not publication_role_entitled(role):
        raise HTTPException(403, LODGE_AI_DISABLED_DETAIL)


def deployment_publication(
    session: Session, deployment_id: uuid.UUID
) -> PlatformModelPublication | None:
    # Generic deployments remain compatible before the additive activation revision.
    if not publications_active(session):
        return None
    binding = session.get(PlatformModelBinding, deployment_id)
    if binding is None:
        return None
    publication = session.get(PlatformModelPublication, binding.publication_id)
    if publication is None or publication.digest != binding.publication_digest:
        raise HTTPException(409, "The shared model publication binding changed")
    return publication


def publication_command(session: Session, command: str, data: dict) -> dict:
    """An authenticated system administrator publishes or withdraws an exact identity."""
    require_publications(session)
    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        raise HTTPException(403, "A current system administrator is required")
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload, signature = sign_auth_assertion(
        "lodge-db:model-publication",
        {
            "actor": principal.principal_id,
            "command": command,
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "backend": session.scalar(text("SELECT pg_backend_pid()")),
            "data_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
        },
    )
    try:
        with session.begin_nested():
            return session.scalar(
                text("SELECT public.lodge_model_publication(:p,:s,:d)"),
                {"p": payload, "s": signature, "d": encoded},
            )
    except DBAPIError as exc:
        code = getattr(exc.orig, "pgcode", None)
        if code in {"42501", "55000"}:
            raise HTTPException(
                403 if code == "42501" else 409, "The exact certified publication is unavailable"
            ) from None
        raise


def dedicated_deployment_only(session: Session, deployment_id: uuid.UUID) -> None:
    """A consumer cannot provision, inspect, or delete the shared provider resource."""
    if deployment_publication(session, deployment_id) is not None:
        raise HTTPException(409, "Shared model bindings have no consumer provider lifecycle")
    deployment = session.get(ModelDeployment, deployment_id)
    if deployment is not None and is_shared_provider_binding(deployment):
        raise HTTPException(409, "Shared model bindings have no consumer provider lifecycle")


def publication_ready(session: Session, deployment_id: uuid.UUID) -> bool:
    publication = deployment_publication(session, deployment_id)
    return publication is None or publication_available(session, publication.id)


def publication_available(session: Session, publication_id: uuid.UUID) -> bool:
    return bool(
        session.scalar(
            text("SELECT public.lodge_model_publication_available(:id)"), {"id": publication_id}
        )
    )


def provider_response_identity(session: Session, deployment) -> tuple[uuid.UUID, uuid.UUID]:
    publication = deployment_publication(session, deployment.id)
    if publication is not None:
        return (
            uuid.UUID(publication.provider_identity["deployment_id"]),
            uuid.UUID(publication.provider_identity["model_version_id"]),
        )
    shared = shared_provider_identity(deployment)
    if shared is not None:
        return shared
    return deployment.id, deployment.model_version_id
