"""Update route for transform tests."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError

from backend.api.auth import get_current_user
from backend.api.deps import ProjectPolicyOperation, get_session
from backend.api.transform_tests.access import (
    _load_test_or_404,
    _verify_transform_access,
    _verify_transform_capability_and_policy,
)
from backend.core.auth.base import AuthUser
from backend.models.transforms.tests import TransformTestRead, TransformTestUpdate

router = APIRouter()


@router.patch(
    "/{transform_id}/tests/{test_id}",
    response_model=TransformTestRead,
)
def update_transform_test(
    transform_id: uuid.UUID,
    test_id: uuid.UUID,
    body: TransformTestUpdate,
    user: AuthUser = Depends(get_current_user),
) -> TransformTestRead:
    with get_session() as session:
        transform = _verify_transform_access(session, transform_id, user)
        _verify_transform_capability_and_policy(
            session,
            transform,
            user,
            required_capability="transform.write",
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        test = _load_test_or_404(session, transform_id, test_id)

        changed = False
        if body.name is not None and body.name != test.name:
            test.name = body.name
            changed = True
        if "description" in body.model_fields_set and body.description != test.description:
            test.description = body.description
            changed = True
        if body.fixture_inputs is not None and body.fixture_inputs != test.fixture_inputs:
            test.fixture_inputs = body.fixture_inputs
            changed = True
        if body.expected_output is not None and body.expected_output != test.expected_output:
            test.expected_output = body.expected_output
            changed = True

        if not changed:
            return TransformTestRead.model_validate(test)

        test.last_outcome = None
        test.last_run_at = None
        test.last_error = None
        test.last_actual_output = None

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
        return TransformTestRead.model_validate(test)
