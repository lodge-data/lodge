"""Read route for transform tests."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from backend.api.auth import get_current_user
from backend.api.deps import ProjectPolicyOperation, get_session
from backend.api.transform_tests.access import (
    _load_test_or_404,
    _verify_transform_access,
    _verify_transform_capability_and_policy,
)
from backend.core.auth.base import AuthUser
from backend.models.transforms.tests import TransformTestRead

router = APIRouter()


@router.get(
    "/{transform_id}/tests/{test_id}",
    response_model=TransformTestRead,
)
def read_transform_test(
    transform_id: uuid.UUID,
    test_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> TransformTestRead:
    with get_session() as session:
        transform = _verify_transform_access(session, transform_id, user)
        _verify_transform_capability_and_policy(
            session,
            transform,
            user,
            required_capability="asset.read.metadata",
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        test = _load_test_or_404(session, transform_id, test_id)
        return TransformTestRead.model_validate(test)
