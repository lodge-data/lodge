"""Run route for transform tests."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from backend.api.auth import get_current_user
from backend.api.deps import ProjectPolicyOperation, get_session, parse_actor
from backend.api.transform_tests.access import (
    _load_test_or_404,
    _verify_transform_access,
    _verify_transform_capability_and_policy,
)
from backend.core.auth.base import AuthUser
from backend.core.transforms.execution.tests import run_test
from backend.models.transforms.tests import TransformTestRead

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "/{transform_id}/tests/{test_id}/run",
    response_model=TransformTestRead,
)
def run_transform_test(
    transform_id: uuid.UUID,
    test_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> TransformTestRead:
    with get_session() as session:
        actor_id = parse_actor(user)
        transform = _verify_transform_access(session, transform_id, user)
        _verify_transform_capability_and_policy(
            session,
            transform,
            user,
            required_capability="transform.write",
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        test = _load_test_or_404(session, transform_id, test_id)

        result = run_test(session, test)

        test.last_outcome = result.outcome
        test.last_run_at = datetime.now(timezone.utc)
        test.last_error = result.error
        test.last_actual_output = result.actual_output
        session.add(test)
        session.commit()
        session.refresh(test)
        logger.info(
            "Transform test run: id=%s transform=%s outcome=%s actor=%s",
            test.id,
            transform_id,
            result.outcome,
            actor_id,
        )
        return TransformTestRead.model_validate(test)
