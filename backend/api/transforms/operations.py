"""Transform operation catalog routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.api.auth import get_current_user
from backend.api.transforms.contracts import TransformOperationSpecRead
from backend.core.auth.base import AuthUser
from backend.modules.transforms.operation_registry import list_operation_specs

router = APIRouter(prefix="/transforms", tags=["transforms"])


@router.get("/operation-kinds", response_model=list[TransformOperationSpecRead])
def list_transform_operation_kinds(
    user: AuthUser = Depends(get_current_user),
) -> list[TransformOperationSpecRead]:
    """Return the registry of semantic transform operation kinds."""
    return [
        TransformOperationSpecRead(
            kind=spec.kind,
            label=spec.label,
            description=spec.description,
            managed_execution=spec.managed_execution,
            allowed_transform_kinds=list(spec.allowed_transform_kinds),
            config_schema=spec.config_schema,
        )
        for spec in list_operation_specs()
    ]
