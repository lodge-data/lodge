from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.core.auth.base import AuthUser
from backend.enterprise.foundry_access import require_foundry_operator
from backend.enterprise.monitoring.deployments import (
    ManagedDeploymentsSnapshot,
    collect_managed_deployments_snapshot,
)

router = APIRouter(
    prefix="/foundry/managed-deployments",
    tags=["foundry", "managed-deployments"],
)


@router.get("", response_model=ManagedDeploymentsSnapshot)
async def list_managed_deployments(
    _operator: AuthUser = Depends(require_foundry_operator),
) -> ManagedDeploymentsSnapshot:
    return await collect_managed_deployments_snapshot()
