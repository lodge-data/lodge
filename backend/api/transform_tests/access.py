"""Access helpers for transform test routes."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status

from backend.api.deps import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.transforms.helpers import verify_transform_access
from backend.core.auth.base import AuthUser
from backend.models.transforms import Transform
from backend.models.transforms.tests import TransformTest


def _load_test_or_404(
    session,
    transform_id: uuid.UUID,
    test_id: uuid.UUID,
) -> TransformTest:
    test = session.get(TransformTest, test_id)
    if test is None or test.transform_id != transform_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Test not found",
        )
    return test


def _verify_transform_access(
    session,
    transform_id: uuid.UUID,
    user: AuthUser,
) -> Transform:
    transform = session.get(Transform, transform_id)
    if transform is None:
        raise HTTPException(status_code=404, detail="Transform not found")
    verify_transform_access(session, transform, user, "asset.read.metadata")
    return transform


def _verify_transform_capability_and_policy(
    session,
    transform: Transform,
    user: AuthUser,
    *,
    required_capability: str,
    operation: ProjectPolicyOperation,
) -> None:
    verify_transform_access(session, transform, user, required_capability)
    if operation == ProjectPolicyOperation.ASSET_READ_METADATA:
        verify_project_export_controls(
            session,
            transform.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
    elif operation == ProjectPolicyOperation.ASSET_READ_CONTENT:
        verify_project_export_controls(
            session,
            transform.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
    elif operation == ProjectPolicyOperation.ASSET_WRITE_CONTENT:
        verify_project_irb_active(
            session,
            transform.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            transform.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
    elif operation == ProjectPolicyOperation.ASSET_MATERIALIZE:
        verify_project_irb_active(
            session,
            transform.project_id,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        verify_project_export_controls(
            session,
            transform.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
    else:
        raise ValueError(f"unsupported transform test operation: {operation.value}")
