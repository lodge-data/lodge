"""Project-scoped operational projection for apps and API clients."""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types import list_type_definitions
from backend.modules.ontology.operations.runtime_models import OperationsRuntimeRead
from backend.modules.ontology.operations.runtime_view import build_operations_runtime

router = APIRouter()


@router.get("/operational-runtime", response_model=OperationsRuntimeRead)
async def get_operational_runtime(
    request: Request,
    project_id: uuid.UUID = Query(...),
    entity_type: Optional[str] = Query(default=None, max_length=64),
    query: Optional[str] = Query(default=None, max_length=200),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    include_type_counts: bool = Query(default=True),
    include_related: bool = Query(default=True),
    include_latest_run: bool = Query(default=True),
    user: AuthUser = Depends(get_current_user),
) -> OperationsRuntimeRead:
    """Return a server-hydrated operational page with state, actions, and links."""

    def _compute() -> OperationsRuntimeRead:
        with get_session() as session:
            verify_project_capability(session, project_id, user, "operation.run.read")
            project = session.get(Project, project_id)
            if project is None:  # verify_project_capability already enforces this boundary.
                raise RuntimeError("authorized project disappeared during request")
            enforce_entity_content_read(session, project_id, user)
            entity_types = list_type_definitions(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
            )
            result = build_operations_runtime(
                session,
                project=project,
                entity_types=entity_types,
                entity_type=entity_type,
                search_query=query,
                limit=limit,
                offset=offset,
                prioritize_pending=False,
                include_type_counts=include_type_counts,
                include_related=include_related,
                include_latest_run=include_latest_run,
            )
            record_entity_content_disclosure(
                session,
                request,
                project_id,
                user,
                asset_type="ontology_operational_runtime",
                asset_id=project_id,
                details={"entity_count": len(result.objects)},
            )
            return result

    return await asyncio.to_thread(_compute)


__all__ = ["router"]
