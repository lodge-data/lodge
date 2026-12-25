"""Tenant administration of self-hosted model runners and self-hosted profiles.

Every test runs twice: ``policed`` is the production shape (row-level security
as the runtime role), ``owner`` bypasses row-level security so the
application-level tenant filters are proved on their own.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.core.security.tokens import hash_token
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.base import utcnow
from backend.models.modeling.runners import ModelComputeRunner
from backend.models.tenants.tenants import Tenant
from backend.modules.modeling.runner_registry import authenticate_runner_token
from backend.modules.tenants.service import create_tenant

pytestmark = [
    pytest.mark.integration,
    pytest.mark.tenant_isolation,
    pytest.mark.usefixtures("async_redis"),
]

RUNNERS = "/api/admin/model-compute/runners"


@pytest.fixture(autouse=True, params=["policed", "owner"])
def rls_mode(request: pytest.FixtureRequest, db_session: Session) -> str:
    if request.param == "owner":
        db_session.execute(text("SELECT set_config('role', session_user, true)"))
    return str(request.param)


def _user(session: Session, tenant: Tenant, *, is_admin: bool, label: str) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"{label}-{uuid.uuid4().hex[:8]}@t.local",
        display_name=label,
        hashed_password=hash_password("test-password-1234"),
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant.id,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


@pytest.fixture
def world(db_session: Session) -> dict:
    a = create_tenant(db_session, name="A", slug=f"a-{uuid.uuid4().hex[:6]}")
    b = create_tenant(db_session, name="B", slug=f"b-{uuid.uuid4().hex[:6]}")
    db_session.commit()
    return {
        "a": a,
        "b": b,
        "admin_a": _user(db_session, a, is_admin=True, label="admin-a"),
        "admin_b": _user(db_session, b, is_admin=True, label="admin-b"),
        "member_a": _user(db_session, a, is_admin=False, label="member-a"),
    }


def _as(client: TestClient, user: User) -> TestClient:
    client.headers["Authorization"] = f"Bearer {issue_token_pair(user).access_token}"
    return client


def _register(client: TestClient, user: User, name: str = "gym-5090") -> dict:
    response = _as(client, user).post(
        RUNNERS, json={"name": name, "labels": ["gpu-5090", "cuda12"]}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _audit_types(session: Session, runner_id: str) -> list[str]:
    session.expire_all()
    rows = session.exec(
        select(AuditLog)
        .where(AuditLog.target_id == runner_id)
        .execution_options(include_all_project_branches=True)
    ).all()
    return sorted(row.event_type for row in rows)


def test_registration_returns_the_token_once_and_stores_only_its_digest(
    client: TestClient, db_session: Session, world: dict
) -> None:
    body = _register(client, world["admin_a"])

    token = body["token"]
    assert re.fullmatch(r"lmr_[0-9a-f]{48}", token)
    assert body["token_prefix"] == token[:8]
    assert body["labels"] == ["cuda12", "gpu-5090"]
    assert body["tenant_id"] == str(world["a"].id)
    row = db_session.get(ModelComputeRunner, uuid.UUID(body["id"]))
    assert row is not None and row.token_hash == hash_token(token)
    assert token not in {row.token_hash, row.token_prefix}
    listed = _as(client, world["admin_a"]).get(RUNNERS).json()
    assert [item["id"] for item in listed] == [body["id"]]
    assert "token" not in listed[0]
    assert _audit_types(db_session, body["id"]) == ["model.runner.registered"]
    assert authenticate_runner_token(db_session, token).id == row.id


def test_runners_are_tenant_scoped(client: TestClient, world: dict) -> None:
    runner = _register(client, world["admin_a"])

    assert _as(client, world["admin_b"]).get(RUNNERS).json() == []
    assert (
        _as(client, world["admin_b"]).post(f"{RUNNERS}/{runner['id']}/disable").status_code == 404
    )
    assert (
        _as(client, world["admin_b"]).post(f"{RUNNERS}/{runner['id']}/rotate-token").status_code
        == 404
    )
    # The same name is free in another tenant.
    _register(client, world["admin_b"])


def test_registration_requires_the_compute_capability(client: TestClient, world: dict) -> None:
    response = _as(client, world["member_a"]).post(
        RUNNERS, json={"name": "gym-5090", "labels": ["gpu"]}
    )
    assert response.status_code == 403
    assert _as(client, world["member_a"]).get(RUNNERS).status_code == 403


def test_duplicate_names_and_invalid_labels_are_refused(client: TestClient, world: dict) -> None:
    _register(client, world["admin_a"])

    duplicate = _as(client, world["admin_a"]).post(
        RUNNERS, json={"name": "gym-5090", "labels": ["gpu"]}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "runner_name_taken"
    invalid = _as(client, world["admin_a"]).post(
        RUNNERS, json={"name": "other", "labels": ["GPU BOX"]}
    )
    assert invalid.status_code == 422


def test_disable_refuses_the_token_at_once(
    client: TestClient, db_session: Session, world: dict
) -> None:
    runner = _register(client, world["admin_a"])

    disabled = _as(client, world["admin_a"]).post(f"{RUNNERS}/{runner['id']}/disable")
    again = _as(client, world["admin_a"]).post(f"{RUNNERS}/{runner['id']}/disable")

    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["enabled"] is False
    assert disabled.json()["disabled_at"] is not None
    assert again.status_code == 200
    assert again.json()["disabled_at"] == disabled.json()["disabled_at"]
    db_session.expire_all()
    assert authenticate_runner_token(db_session, runner["token"]) is None
    assert _audit_types(db_session, runner["id"]) == [
        "model.runner.disabled",
        "model.runner.registered",
    ]
    rotate = _as(client, world["admin_a"]).post(f"{RUNNERS}/{runner['id']}/rotate-token")
    assert rotate.status_code == 409
    assert rotate.json()["detail"]["code"] == "runner_disabled"


def test_rotation_replaces_the_token(client: TestClient, db_session: Session, world: dict) -> None:
    runner = _register(client, world["admin_a"])

    rotated = _as(client, world["admin_a"]).post(f"{RUNNERS}/{runner['id']}/rotate-token")

    assert rotated.status_code == 200, rotated.text
    new_token = rotated.json()["token"]
    assert new_token != runner["token"]
    assert rotated.json()["token_prefix"] == new_token[:8]
    db_session.expire_all()
    assert authenticate_runner_token(db_session, runner["token"]) is None
    assert authenticate_runner_token(db_session, new_token).id == uuid.UUID(runner["id"])
    assert _audit_types(db_session, runner["id"]) == [
        "model.runner.registered",
        "model.runner.token_rotated",
    ]


@pytest.mark.parametrize(
    "candidate",
    ["", "lmr_", "lmr_" + "0" * 47, "exk_" + "0" * 48, "lmr_" + "0" * 48, "lmr_" + "0" * 49],
)
def test_unknown_or_malformed_tokens_authenticate_nothing(
    db_session: Session, candidate: str
) -> None:
    assert authenticate_runner_token(db_session, candidate) is None


def test_self_hosted_compute_profile_is_created_by_an_administrator(
    client: TestClient, world: dict
) -> None:
    response = _as(client, world["admin_a"]).post(
        "/api/admin/model-compute/profiles",
        json={
            "name": "gym-gpu",
            "display_name": "Gym GPU",
            "provider": "self_hosted",
            "region": "self-hosted",
            "instance_type": "rtx-5090",
            "quota_name": "self-hosted",
            "cores_per_instance": 16,
            "gpu_count_per_instance": 1,
            "max_runtime_seconds": 14400,
            "hourly_rate_microusd": 900000,
            "environment_id": "runner-label:gpu-5090",
            "code_id": "model-version-artifact",
            "runner_kind": "approved_custom",
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["provider"] == "self_hosted"
    assert response.json()["environment_id"] == "runner-label:gpu-5090"
    refused = _as(client, world["admin_a"]).post(
        "/api/admin/model-compute/profiles",
        json={**response.json(), "name": "bad", "environment_id": "azureml:env:1"},
    )
    assert refused.status_code == 422


def test_online_presence_uses_the_configured_server_window(
    client: TestClient,
    db_session: Session,
    world: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = _register(client, world["admin_a"])
    assert body["online"] is False
    row = db_session.get(ModelComputeRunner, uuid.UUID(body["id"]))
    row.last_seen_at = utcnow() - timedelta(seconds=45)
    db_session.add(row)
    db_session.commit()
    monkeypatch.setattr("backend.config.settings.model_runner_online_window_seconds", 60)
    assert _as(client, world["admin_a"]).get(RUNNERS).json()[0]["online"] is True
    monkeypatch.setattr("backend.config.settings.model_runner_online_window_seconds", 30)
    assert _as(client, world["admin_a"]).get(RUNNERS).json()[0]["online"] is False
    disabled = _as(client, world["admin_a"]).post(f"{RUNNERS}/{row.id}/disable")
    assert disabled.status_code == 200
    assert disabled.json()["online"] is False
