"""Create route for transform tests."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError

from backend.api.auth import get_current_user
from backend.api.deps import ProjectPolicyOperation, get_session, parse_actor
from backend.api.transform_tests.access import (
    _verify_transform_access,
    _verify_transform_capability_and_policy,
)
from backend.core.auth.base import AuthUser
from backend.models.transforms.tests import TransformTest, TransformTestCreate, TransformTestRead

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "/{transform_id}/tests",
    response_model=TransformTestRead,
    status_code=status.HTTP_201_CREATED,
)
def create_transform_test(
    transform_id: uuid.UUID,
    body: TransformTestCreate,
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
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        test = TransformTest(
            id=uuid.uuid4(),
            transform_id=transform.id,
            name=body.name,
            description=body.description,
            fixture_inputs=body.fixture_inputs,
            expected_output=body.expected_output,
            created_by=actor_id,
        )
        session.add(test)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(f"A test named {body.name!r} already exists on this transform."),
            ) from exc
        session.commit()
        session.refresh(test)
        logger.info(
            "Transform test created: id=%s transform=%s actor=%s",
            test.id,
            transform.id,
            actor_id,
        )
        return TransformTestRead.model_validate(test)
