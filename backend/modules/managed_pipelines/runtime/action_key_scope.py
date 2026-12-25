"""Keep action history within the API-key scopes that requested it."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlmodel import Session

from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.api_keys.merge_grant import keys_without_scope
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError


def require_action_key_scope(
    session: Session,
    project_id: uuid.UUID,
    origin_keys: Iterable[str] = (),
    *,
    scope: str = "read:entities",
) -> None:
    keys = set(origin_keys) | set(current_api_key_origin())
    if keys and keys_without_scope(
        session,
        keys,
        scope,
        project_id=project_id,
        tenant_id=get_tenant_id(),
    ):
        raise ManagedPipelineValidationError("An API key cannot read this action history")


def require_recorded_action_key_scopes(session: Session, project_id: uuid.UUID, sources, missing):
    """Recheck the original and current key grants carried by saved action history."""
    origins: set[str] = set()
    temporal = False
    for source in sources:
        if not isinstance(source, dict):
            continue
        temporal |= source.get("temporal_action_source") is True
        if source.get("action_history") is not True:
            continue
        recorded = source.get("origin_api_keys")
        if not isinstance(recorded, list) or any(not isinstance(key, str) for key in recorded):
            raise ManagedPipelineValidationError(missing)
        origins.update(recorded)
    if origins:
        require_action_key_scope(session, project_id, origins)
    if temporal:
        require_action_key_scope(session, project_id, origins, scope="read:documents")
