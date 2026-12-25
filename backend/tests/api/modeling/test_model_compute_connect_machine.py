"""Connecting a customer's GPU machine, and what the machine downloads to install the runner.

Every test runs twice: ``policed`` is the production shape (row-level security
as the runtime role), ``owner`` bypasses row-level security so the
application-level tenant filters are proved on their own.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelComputePolicy, ModelComputeProfile
from backend.models.modeling.runners import ModelComputeRunner
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.modeling.capacity import read_compute_capacity
from backend.modules.tenants.service import create_tenant

pytestmark = [
    pytest.mark.integration,
    pytest.mark.tenant_isolation,
    pytest.mark.usefixtures("async_redis"),
]

CONNECT = "/api/admin/model-compute/runners/connect-machine"
RUNNERS = "/api/admin/model-compute/runners"
NEW_GROUP = {
    "display_name": "Gym GPU",
    "label": "gym-gpu",
    "hourly_rate_microusd": 1_500_000,
    "max_runtime_seconds": 4 * 3600,
    "gpu_count_per_instance": 1,
}
BUDGET = {"monthly_budget_microusd": 500_000_000, "per_run_limit_microusd": 50_000_000}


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


def _project(session: Session, tenant: Tenant, owner: User) -> Project:
    project = Project(id=uuid.uuid4(), tenant_id=tenant.id, name="Video", owner_id=owner.id)
    session.add(project)
    session.commit()
    return project


@pytest.fixture
def world(db_session: Session) -> dict:
    a = create_tenant(db_session, name="A", slug=f"a-{uuid.uuid4().hex[:6]}")
    b = create_tenant(db_session, name="B", slug=f"b-{uuid.uuid4().hex[:6]}")
    db_session.commit()
    admin_a = _user(db_session, a, is_admin=True, label="admin-a")
    return {
        "a": a,
        "b": b,
        "admin_a": admin_a,
        "admin_b": _user(db_session, b, is_admin=True, label="admin-b"),
        "member_a": _user(db_session, a, is_admin=False, label="member-a"),
        "project_a": _project(db_session, a, admin_a),
    }


def _as(client: TestClient, user: User) -> TestClient:
    client.headers["Authorization"] = f"Bearer {issue_token_pair(user).access_token}"
    return client


def _connect(client: TestClient, user: User, **body: object) -> dict:
    response = _as(client, user).post(CONNECT, json={"runner_name": "gym-5090", **body})
    assert response.status_code == 201, response.text
    return response.json()


def _policies(session: Session, tenant: Tenant) -> list[ModelComputePolicy]:
    session.expire_all()
    return list(
        session.exec(select(ModelComputePolicy).where(ModelComputePolicy.tenant_id == tenant.id))
    )


def _counts(session: Session) -> tuple[int, int, int]:
    session.expire_all()
    return (
        len(session.exec(select(ModelComputeRunner)).all()),
        len(session.exec(select(ModelComputeProfile)).all()),
        len(session.exec(select(ModelComputePolicy)).all()),
    )


def test_connecting_a_new_machine_makes_its_group_runnable_by_every_project(
    client: TestClient, db_session: Session, world: dict
) -> None:
    body = _connect(client, world["admin_a"], new_group=NEW_GROUP, budget=BUDGET)

    assert body["runner"]["token"].startswith("lmr_")
    assert body["runner"]["labels"] == ["gym-gpu"]
    assert body["profile"]["runner_label"] == "gym-gpu"
    assert body["profile"]["display_name"] == "Gym GPU"
    assert body["policies_updated"] == 1
    [policy] = _policies(db_session, world["a"])
    assert policy.project_id is None
    assert policy.allowed_profile_ids == [body["profile"]["id"]]
    assert policy.allowed_regions == ["self-hosted"]
    assert policy.monthly_budget_microusd == BUDGET["monthly_budget_microusd"]
    assert policy.max_concurrent_gpu_runs == 1
    capacity = read_compute_capacity(
        db_session, tenant_id=world["a"].id, project_id=world["project_a"].id
    )
    assert [option.runner_label for option in capacity.profiles] == ["gym-gpu"]


def test_a_new_group_is_added_to_project_policies_without_changing_their_budgets(
    client: TestClient, db_session: Session, world: dict
) -> None:
    first = _connect(client, world["admin_a"], new_group=NEW_GROUP, budget=BUDGET)
    project_policy = ModelComputePolicy(
        tenant_id=world["a"].id,
        project_id=world["project_a"].id,
        monthly_budget_microusd=9_000_000,
        per_run_limit_microusd=1_000_000,
        max_concurrent_runs=2,
        max_concurrent_gpu_runs=0,
        allowed_profile_ids=[first["profile"]["id"]],
        allowed_regions=["self-hosted"],
        updated_by=world["admin_a"].id,
    )
    db_session.add(project_policy)
    db_session.commit()

    second = _connect(
        client,
        world["admin_a"],
        runner_name="lab-4090",
        new_group={**NEW_GROUP, "display_name": "Lab GPU", "label": "lab.gpu"},
    )

    assert second["policies_updated"] == 2
    assert second["profile"]["name"] == "lab-gpu"
    for policy in _policies(db_session, world["a"]):
        assert second["profile"]["id"] in policy.allowed_profile_ids
        assert policy.allowed_regions == ["self-hosted"]
    db_session.refresh(project_policy)
    assert project_policy.monthly_budget_microusd == 9_000_000
    assert project_policy.max_concurrent_gpu_runs == 1


def test_a_second_machine_joins_an_existing_group_with_its_label(
    client: TestClient, db_session: Session, world: dict
) -> None:
    first = _connect(client, world["admin_a"], new_group=NEW_GROUP, budget=BUDGET)

    second = _connect(
        client, world["admin_a"], runner_name="gym-5090-b", profile_id=first["profile"]["id"]
    )

    assert second["runner"]["labels"] == ["gym-gpu"]
    assert second["profile"]["id"] == first["profile"]["id"]
    [policy] = _policies(db_session, world["a"])
    assert policy.allowed_profile_ids == [first["profile"]["id"]]


def test_the_first_group_needs_a_budget_and_a_refusal_leaves_nothing_behind(
    client: TestClient, db_session: Session, world: dict
) -> None:
    before = _counts(db_session)

    response = _as(client, world["admin_a"]).post(
        CONNECT, json={"runner_name": "gym-5090", "new_group": NEW_GROUP}
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "compute_budget_required"
    assert _counts(db_session) == before


def test_a_taken_runner_name_rolls_back_the_new_group_and_policy(
    client: TestClient, db_session: Session, world: dict
) -> None:
    _connect(client, world["admin_a"], new_group=NEW_GROUP, budget=BUDGET)
    before = _counts(db_session)
    [policy] = _policies(db_session, world["a"])
    allowed_before = list(policy.allowed_profile_ids)

    response = _as(client, world["admin_a"]).post(
        CONNECT,
        json={"runner_name": "gym-5090", "new_group": {**NEW_GROUP, "label": "other-gpu"}},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "runner_name_taken"
    assert _counts(db_session) == before
    [policy] = _policies(db_session, world["a"])
    assert policy.allowed_profile_ids == allowed_before


def test_a_label_already_used_by_a_group_is_refused(client: TestClient, world: dict) -> None:
    _connect(client, world["admin_a"], new_group=NEW_GROUP, budget=BUDGET)

    response = _as(client, world["admin_a"]).post(
        CONNECT, json={"runner_name": "other", "new_group": NEW_GROUP}
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "gpu_group_label_taken"


def test_another_tenants_group_cannot_be_joined(client: TestClient, world: dict) -> None:
    group = _connect(client, world["admin_a"], new_group=NEW_GROUP, budget=BUDGET)["profile"]

    response = _as(client, world["admin_b"]).post(
        CONNECT, json={"runner_name": "intruder", "profile_id": group["id"], "budget": BUDGET}
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "gpu_group_not_found"


def test_connecting_a_machine_requires_the_compute_capability(
    client: TestClient, world: dict
) -> None:
    response = _as(client, world["member_a"]).post(
        CONNECT, json={"runner_name": "gym", "new_group": NEW_GROUP, "budget": BUDGET}
    )

    assert response.status_code == 403


def test_exactly_one_group_choice_is_required(client: TestClient, world: dict) -> None:
    response = _as(client, world["admin_a"]).post(
        CONNECT, json={"runner_name": "gym", "budget": BUDGET}
    )

    assert response.status_code == 422


def test_install_script_is_public_static_text(client: TestClient) -> None:
    client.headers.pop("Authorization", None)

    response = client.get("/api/model-runners/install.sh")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/x-shellscript")
    assert response.text.startswith("#!/usr/bin/env bash")
    assert "/api/model-runners/host-package" in response.text


def test_host_package_needs_an_enabled_runner_token(
    client: TestClient, db_session: Session, world: dict
) -> None:
    issued = _connect(client, world["admin_a"], new_group=NEW_GROUP, budget=BUDGET)["runner"]
    client.headers.pop("Authorization", None)
    assert client.get("/api/model-runners/host-package").status_code == 401

    response = client.get(
        "/api/model-runners/host-package",
        headers={"Authorization": f"Bearer {issued['token']}"},
    )

    assert response.status_code == 200
    assert response.headers["x-content-sha256"] == hashlib.sha256(response.content).hexdigest()
    names = tarfile.open(fileobj=io.BytesIO(response.content)).getnames()
    assert "lodge_runner_host/__main__.py" in names
    assert "lodge_runner_host/requirements.lock" in names
    assert "lodge_runner_host/standard_runtime.tar.gz" in names
    assert not any("/tests/" in name for name in names)
    assert response.headers["x-lodge-runner-version"]

    _as(client, world["admin_a"]).post(f"{RUNNERS}/{issued['id']}/disable")
    client.headers.pop("Authorization", None)
    refused = client.get(
        "/api/model-runners/host-package",
        headers={"Authorization": f"Bearer {issued['token']}"},
    )
    assert refused.status_code == 401


def test_replacing_a_token_restarts_presence_until_the_new_token_reports_in(
    client: TestClient, db_session: Session, world: dict
) -> None:
    issued = _connect(client, world["admin_a"], new_group=NEW_GROUP, budget=BUDGET)["runner"]
    seen = client.get(
        "/api/model-runners/host-package",
        headers={"Authorization": f"Bearer {issued['token']}"},
    )
    assert seen.status_code == 200
    listed = _as(client, world["admin_a"]).get(RUNNERS).json()
    assert listed[0]["online"] is True

    rotated = _as(client, world["admin_a"]).post(f"{RUNNERS}/{issued['id']}/rotate-token").json()

    assert rotated["last_seen_at"] is None
    assert rotated["online"] is False
    client.headers.pop("Authorization", None)
    client.get(
        "/api/model-runners/host-package",
        headers={"Authorization": f"Bearer {rotated['token']}"},
    )
    assert _as(client, world["admin_a"]).get(RUNNERS).json()[0]["online"] is True


def test_capacity_without_a_policy_says_compute_is_not_configured(
    client: TestClient, world: dict
) -> None:
    response = _as(client, world["admin_a"]).get(
        f"/api/projects/{world['project_a'].id}/model-compute-capacity"
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "model_compute_not_configured"
