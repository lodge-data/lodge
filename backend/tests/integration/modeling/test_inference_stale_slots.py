"""Integration test verifying orphaned in-flight inference rows stop holding concurrency slots."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.serving import ModelInferenceRequest
from backend.models.projects.projects import Project
from backend.modules.modeling.serving_cost import (
    IN_FLIGHT_STALE_SECONDS,
    policy_request_counts,
)
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor


def test_policy_request_counts_excludes_stale_orphaned_in_flight_requests(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    now = datetime(2026, 12, 12, 14, 0, 0, tzinfo=timezone.utc)

    fresh = ModelInferenceRequest(
        id=uuid.uuid4(),
        tenant_id=deployment.tenant_id,
        deployment_id=deployment.id,
        project_id=deployment.project_id,
        model_id=deployment.model_id,
        model_version_id=deployment.model_version_id,
        requested_by=admin_user.id,
        idempotency_key="fresh-in-flight",
        status="running",
        row_count=10,
        request_size_bytes=512,
        input_object_key="models/inference/fresh.json",
        input_sha256="a" * 64,
        created_at=now - timedelta(seconds=30),
        updated_at=now - timedelta(seconds=30),
    )
    stale = ModelInferenceRequest(
        id=uuid.uuid4(),
        tenant_id=deployment.tenant_id,
        deployment_id=deployment.id,
        project_id=deployment.project_id,
        model_id=deployment.model_id,
        model_version_id=deployment.model_version_id,
        requested_by=admin_user.id,
        idempotency_key="orphaned-in-flight",
        status="running",
        row_count=10,
        request_size_bytes=512,
        input_object_key="models/inference/stale.json",
        input_sha256="b" * 64,
        created_at=now - timedelta(seconds=IN_FLIGHT_STALE_SECONDS + 120),
        updated_at=now - timedelta(seconds=IN_FLIGHT_STALE_SECONDS + 120),
    )
    db_session.add(fresh)
    db_session.add(stale)
    db_session.commit()

    counts = policy_request_counts(
        db_session,
        tenant_id=deployment.tenant_id,
        project_id=None,
        now=now,
    )
    assert counts.active == 1
    assert counts.last_minute == 1
    assert counts.today == 2
