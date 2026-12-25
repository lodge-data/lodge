"""List route for transform tests."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.deps import ProjectPolicyOperation, get_session
from backend.api.transform_tests.access import (
    _verify_transform_access,
    _verify_transform_capability_and_policy,
)
from backend.api.transform_tests.serialization import _summary
from backend.core.auth.base import AuthUser
from backend.models.transforms.tests import TransformTest, TransformTestSummary

router = APIRouter()


@router.get(
    "/{transform_id}/tests",
    response_model=list[TransformTestSummary],
)
def list_transform_tests(
    transform_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[TransformTestSummary]:
    with get_session() as session:
        transform = _verify_transform_access(session, transform_id, user)
        _verify_transform_capability_and_policy(
            session,
            transform,
            user,
            required_capability="asset.read.metadata",
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = list(
            session.scalars(
                select(TransformTest)
                .where(TransformTest.transform_id == transform_id)
                .order_by(TransformTest.created_at.desc())  # type: ignore[attr-defined]
            )
        )
        return [_summary(t) for t in rows]
