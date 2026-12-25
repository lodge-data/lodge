"""Delete route for transform tests."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, status

from backend.api.auth import get_current_user
from backend.api.deps import ProjectPolicyOperation, get_session, parse_actor
from backend.api.transform_tests.access import (
    _load_test_or_404,
    _verify_transform_access,
    _verify_transform_capability_and_policy,
)
from backend.core.auth.base import AuthUser

logger = logging.getLogger(__name__)
router = APIRouter()


@router.delete(
    "/{transform_id}/tests/{test_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_transform_test(
    transform_id: uuid.UUID,
    test_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        actor_id = parse_actor(user)
        transform = _verify_transform_access(session, transform_id, user)
        _verify_transform_capability_and_policy(
            session,
            transform,
            user,
            required_capability="transform.write",
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        test = _load_test_or_404(session, transform_id, test_id)
        session.delete(test)
        session.commit()
        logger.info(
            "Transform test deleted: id=%s transform=%s actor=%s",
            test_id,
            transform_id,
            actor_id,
        )
