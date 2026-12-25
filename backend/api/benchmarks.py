"""Read an approved shared result through its live audience and source gates."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.modules.permissions.data_access.aggregate_publication import read_result

router = APIRouter(prefix="/projects/{project_id}/benchmarks", tags=["benchmarks"])


@router.get("/{rule_id}/result")
def read_benchmark_result(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        result = read_result(session, project_id, rule_id)
        if result is None:
            raise HTTPException(status_code=404, detail="Benchmark result not available")
        return result
