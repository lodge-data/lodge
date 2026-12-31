"""Public connector-type metadata endpoint.

Surfaces every registered `Source`'s `ConfigSpec` so the admin UI
can render type-aware "Add connector" forms without
hardcoding any provider-specific knowledge. The endpoint is
authenticated but not project-scoped — connector types are global to
the deployment.

Two routes:

- `GET /api/connectors/types` returns a list of all registered
  source specs sorted by `connector_type`.
- `GET /api/connectors/types/{connector_type}` returns one spec or
  404 if the type is not registered.

The response shape is `ConfigSpec.model_dump(by_alias=False)` —
JSON-Schema dict fields pass through unchanged so the form generator
can consume them without an adapter layer.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.owner_changes import fixed_settings
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.registry import SourceRegistryError
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec
from backend.core.connectors.writers import write_record_types
from backend.core.llm.dispatch import available_codex_vision_model_ids

router = APIRouter(prefix="/connectors", tags=["connectors"])

logger = logging.getLogger(__name__)


def _with_runtime_options(spec: ConfigSpec, model_ids: list[str], source_cls: Any) -> ConfigSpec:
    """Populate deployment-specific choices and write capabilities without mutating specs."""

    resolved = spec.model_copy(deep=True)
    resolved.has_connection_setup = source_cls.has_connection_setup()
    resolved.has_eligibility_check = source_cls.has_eligibility_check()
    # A secret setting is never described back to people.
    properties = resolved.config_schema.get("properties", {})
    resolved.scope_fields = [
        field
        for field in source_cls.SCOPE_FIELDS
        if not properties.get(field, {}).get(SECRET_MARKER)
    ]
    resolved.fixed_settings = sorted(fixed_settings(resolved.connector_type))
    resolved.write_record_types = [
        kind.as_dict() for kind in write_record_types(resolved.connector_type)
    ]
    extraction = resolved.config_schema.get("properties", {}).get("document_extraction")
    if isinstance(extraction, dict):
        model = extraction.get("properties", {}).get("model")
        if isinstance(model, dict):
            model["enum"] = ["auto", *model_ids]
    return resolved


@router.get("/types", response_model=list[ConfigSpec])
def list_connector_types(
    user: AuthUser = Depends(get_current_user),
) -> list[ConfigSpec]:
    """Return every registered source's ConfigSpec.

    Stable order (sorted by connector_type) so the admin UI's
    dropdown is deterministic between requests. Any signed-in caller
    may read it: every project member can create a connector through
    ``POST /api/connectors``, which validates against these same specs,
    so the catalog is the documentation for a call they may already make.
    It carries no tenant or project data.
    """
    del user  # auth gate only; no per-user filtering
    specs: list[ConfigSpec] = []
    with get_session() as session:
        model_ids = available_codex_vision_model_ids(session)
    for connector_type in SourceRegistry.list_types():
        source_cls = SourceRegistry.get(connector_type)
        try:
            specs.append(_with_runtime_options(source_cls.spec(), model_ids, source_cls))
        except NotImplementedError:
            # A registered source that hasn't shipped its spec yet —
            # skip rather than 500 the whole listing. This shouldn't
            # happen in practice (the abstract method enforces
            # implementation at class-definition time) but defensive
            # because the UI's degraded state is more useful than a
            # blank dropdown.
            logger.warning("Source %s is registered but has no ConfigSpec", connector_type)
            continue
    return specs


@router.get("/types/{connector_type}", response_model=ConfigSpec)
def get_connector_type(
    connector_type: str,
    user: AuthUser = Depends(get_current_user),
) -> ConfigSpec:
    """Return a single source's ConfigSpec by `connector_type`."""
    del user
    try:
        source_cls = SourceRegistry.get(connector_type)
    except SourceRegistryError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown connector_type: {connector_type}",
        ) from exc
    try:
        spec = source_cls.spec()
    except NotImplementedError as exc:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=f"Source {connector_type} has no ConfigSpec",
        ) from exc
    with get_session() as session:
        model_ids = available_codex_vision_model_ids(session)
    return _with_runtime_options(spec, model_ids, source_cls)


@router.get("/types/{connector_type}/eligibility")
def get_connector_type_eligibility(
    connector_type: str,
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Whether this project's organization can connect this type, and why not."""
    from backend.api.deps import verify_project_access

    try:
        source_cls = SourceRegistry.get(connector_type)
    except SourceRegistryError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown connector_type: {connector_type}",
        ) from exc
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="connector.read")
        try:
            source_cls.check_project_eligibility(session, project)
        except ValueError as exc:
            return {"eligible": False, "reason": str(exc)}
        return {"eligible": True, "reason": None}
