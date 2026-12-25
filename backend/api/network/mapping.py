"""Network-mapping API: draft CRUD + /graph + /facets.

A `NetworkMapping` is the generic "dataset-backed network" binding. Given a
node-table DataTable and an optional edge-table DataTable plus a set of
column bindings, `/graph` materializes a `{nodes, edges, stats}` response
shaped like :mod:`backend.api.network` so the frontend can share loader code.

Security invariants:

- Column names NEVER come from the request body. They come from the stored
  `NetworkMapping` row (or its `filters` catalog) and are validated against
  :attr:`DataTable.columns` at write time.
- Every column name is re-checked with :func:`PG_IDENT_RE.fullmatch` before
  being quoted and interpolated into SQL. This is defence-in-depth on top
  of the catalog validation.
- Filter *values* always flow through SQLAlchemy text bindings, never
  through string interpolation.

Graph + facet SQL assembly lives in :mod:`backend.core.network.mappings.core` so
the publish-snapshot adapter can reuse the same code.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.network.mappings.core import (
    FilterValidationError,
    MappingConfigError,
    build_facets,
    build_graph_from_tables,
)
from backend.core.network.mappings.service import (
    NetworkMappingNotFoundError,
    NetworkMappingServiceError,
)
from backend.core.network.mappings.service import (
    create_mapping as service_create_mapping,
)
from backend.core.network.mappings.service import (
    load_mapping_with_access as service_load_mapping_with_access,
)
from backend.core.network.mappings.service import (
    update_mapping as service_update_mapping,
)
from backend.models.workspaces.network_mappings import (
    NetworkMapping,
    NetworkMappingCreate,
    NetworkMappingRead,
    NetworkMappingUpdate,
)

router = APIRouter(prefix="/network/mappings", tags=["network"])
logger = logging.getLogger(__name__)


# Validation + create/update logic lives in
# :mod:`backend.core.network.mappings.service` so the agent control tool reuses
# the exact same code. The route handlers below are thin adapters that
# translate service-layer errors to HTTPException.


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


@router.post("", response_model=NetworkMappingRead, status_code=status.HTTP_201_CREATED)
def create_mapping(
    payload: NetworkMappingCreate,
    user: AuthUser = Depends(get_current_user),
) -> NetworkMappingRead:
    with get_session() as session:
        verify_project_access(session, payload.project_id, user, capability="asset.read.content")
        verify_project_capability(session, payload.project_id, user, "asset.write.content")
        verify_project_irb_active(
            session,
            payload.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            payload.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        try:
            mapping = service_create_mapping(session, payload)
        except NetworkMappingServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return NetworkMappingRead.model_validate(mapping)


@router.get("", response_model=list[NetworkMappingRead])
def list_mappings(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> list[NetworkMappingRead]:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = session.scalars(
            select(NetworkMapping)
            .where(
                NetworkMapping.project_id == project_id,
                col(NetworkMapping.archived_at).is_(None),
            )
            .order_by(col(NetworkMapping.created_at))
        ).all()
        return [NetworkMappingRead.model_validate(r) for r in rows]


def _load_mapping_with_access(
    session: Session, mapping_id: uuid.UUID, user: AuthUser
) -> NetworkMapping:
    """HTTP adapter around :func:`service_load_mapping_with_access`.

    Translates :class:`NetworkMappingNotFoundError` to 404 so the user
    can't distinguish "mapping in another project" from "no such mapping".
    """
    try:
        return service_load_mapping_with_access(session, mapping_id, actor=user)
    except NetworkMappingNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _reject_transform_projection(mapping: NetworkMapping, action: str) -> None:
    if mapping.source_transform_id is None:
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            f"Cannot {action} a network mapping projection owned by a source "
            "transform. Edit or rerun the source transform instead."
        ),
    )


@router.get("/{mapping_id}", response_model=NetworkMappingRead)
def get_mapping(
    mapping_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> NetworkMappingRead:
    with get_session() as session:
        mapping = _load_mapping_with_access(session, mapping_id, user)
        verify_project_export_controls(
            session,
            mapping.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return NetworkMappingRead.model_validate(mapping)


@router.patch("/{mapping_id}", response_model=NetworkMappingRead)
def update_mapping(
    mapping_id: uuid.UUID,
    payload: NetworkMappingUpdate,
    user: AuthUser = Depends(get_current_user),
) -> NetworkMappingRead:
    with get_session() as session:
        mapping = _load_mapping_with_access(session, mapping_id, user)
        verify_project_capability(session, mapping.project_id, user, "asset.write.content")
        verify_project_irb_active(
            session,
            mapping.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            mapping.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        _reject_transform_projection(mapping, "update")
        try:
            mapping = service_update_mapping(session, mapping, payload, actor_id=parse_actor(user))
        except NetworkMappingServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return NetworkMappingRead.model_validate(mapping)


@router.delete("/{mapping_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_mapping(
    mapping_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        mapping = _load_mapping_with_access(session, mapping_id, user)
        verify_project_capability(session, mapping.project_id, user, "asset.write.content")
        verify_project_irb_active(
            session,
            mapping.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            mapping.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        _reject_transform_projection(mapping, "delete")
        session.delete(mapping)
        session.commit()


# ---------------------------------------------------------------------------
# Facets
# ---------------------------------------------------------------------------


@router.get("/{mapping_id}/facets")
def get_facets(
    mapping_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return distinct values / min+max for every filter in the catalog."""
    with get_session() as session:
        mapping = _load_mapping_with_access(session, mapping_id, user)
        verify_project_export_controls(
            session,
            mapping.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            return build_facets(session, mapping)
        except MappingConfigError as exc:
            logger.exception("Invalid stored mapping %s: %s", mapping.id, exc)
            raise HTTPException(status_code=500, detail="Invalid mapping config") from exc


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------


def _parse_filters_param(raw: Optional[str]) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid filters JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="filters must be a JSON object")
    return parsed


@router.get("/{mapping_id}/graph")
def get_graph(
    mapping_id: uuid.UUID,
    filters: Optional[str] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return a `{nodes, edges, stats}` graph using the mapping + filters."""
    with get_session() as session:
        mapping = _load_mapping_with_access(session, mapping_id, user)
        verify_project_export_controls(
            session,
            mapping.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        requested = _parse_filters_param(filters)
        try:
            return build_graph_from_tables(session, mapping, requested_filters=requested)
        except FilterValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except MappingConfigError as exc:
            logger.exception("Invalid stored mapping %s: %s", mapping.id, exc)
            raise HTTPException(status_code=500, detail="Invalid mapping config") from exc
