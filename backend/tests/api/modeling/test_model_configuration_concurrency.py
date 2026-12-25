"""Real backend.api.modeling.studio_routes requests preserve concurrent owner edits."""

from __future__ import annotations

import threading
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, text
from sqlmodel import Session, select

from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.http_fixtures import _token_for

pytestmark = pytest.mark.integration


class _ModelCase(SimpleNamespace):
    def __repr__(self) -> str:
        return f"ModelCase(model_id={self.model_id})"


@pytest.fixture
def model_case(app, engine, owner_engine, monkeypatch):
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    tenant = DEFAULT_TEST_TENANT_ID
    with Session(owner_engine) as owner:
        user = User(
            email=f"model-owner-{uuid.uuid4()}@test.local",
            display_name="Model owner",
            tenant_id=tenant,
            hashed_password="test-fixture-not-used-for-login",
            is_active=True,
            force_password_change=False,
        )
        outsider = User(
            email=f"model-reader-{uuid.uuid4()}@test.local",
            display_name="Other person",
            tenant_id=tenant,
            hashed_password="test-fixture-not-used-for-login",
            is_active=True,
            force_password_change=False,
        )
        owner.add_all([user, outsider])
        owner.flush()
        project = Project(name="Configuration concurrency", tenant_id=tenant, owner_id=user.id)
        owner.add(project)
        owner.flush()
        add_member(owner, project_id=project.id, user_id=user.id, role="viewer")
        model = ModelAsset(
            tenant_id=tenant,
            project_id=project.id,
            name="Approved encoder",
            task_type="classification",
            target_column="score",
            input_schema={},
            output_schema={},
            training_spec={},
            release_policy={"entity_encoder": {"channel": "production", "enabled": True}},
            created_by=user.id,
            updated_by=user.id,
        )
        owner.add(model)
        owner.commit()
        for row in (user, outsider, project, model):
            owner.refresh(row)
        ids = model.id, project.id, user.id, outsider.id
        headers = {"Authorization": "Bearer " + _token_for(user), "X-Tenant-Id": str(tenant)}
        outsider_headers = {
            "Authorization": "Bearer " + _token_for(outsider),
            "X-Tenant-Id": str(tenant),
        }

    def factory():
        return Session(engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    try:
        with TestClient(app, headers=headers) as client:
            yield _ModelCase(
                client=client,
                model_id=ids[0],
                owner_engine=owner_engine,
                engine=engine,
                project_id=ids[1],
                owner_user_id=ids[2],
                tenant_id=tenant,
                other_user_id=ids[3],
                outsider_headers=outsider_headers,
            )
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM domain_events WHERE project_id=:id"), {"id": ids[1]}
            )
            connection.execute(text("DELETE FROM projects WHERE id=:id"), {"id": ids[1]})
            connection.execute(
                text("DELETE FROM model_serving_profiles WHERE created_by=:id"), {"id": ids[2]}
            )
            connection.execute(
                text("DELETE FROM users WHERE id IN (:owner,:other)"),
                {"owner": ids[2], "other": ids[3]},
            )


def _snapshot(case):
    with Session(case.owner_engine) as owner:
        model = owner.get(ModelAsset, case.model_id)
        count = owner.scalar(
            select(func.count()).select_from(DomainEvent).where(DomainEvent.asset_id == model.id)
        )
        return model.model_dump(mode="json"), count


def test_compare_and_swap_and_restore_preserve_intervening_owner_edit(model_case):
    case = model_case
    path = f"/api/models/{case.model_id}"
    initial = case.client.get(path)
    assert initial.status_code == 200, initial.text
    version = initial.json()["config_version"]
    bridge = case.client.patch(
        path,
        json={
            "expected_config_version": version,
            "release_policy": {"entity_encoder": {"channel": "qualified", "enabled": True}},
        },
    )
    assert bridge.status_code == 200, bridge.text
    assert bridge.json()["config_version"] == version + 1
    owner_edit = case.client.patch(path, json={"description": "Owner's current description"})
    assert owner_edit.status_code == 200, owner_edit.text
    before = _snapshot(case)
    stale = case.client.patch(
        path, json={"expected_config_version": version + 1, "description": "Stale copy"}
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "model_configuration_conflict"
    assert stale.json()["detail"]["current_config_version"] == version + 2
    assert _snapshot(case) == before
    current = case.client.get(path).json()
    policy = current["release_policy"]
    policy["entity_encoder"]["channel"] = "production"
    restored = case.client.patch(
        path, json={"expected_config_version": current["config_version"], "release_policy": policy}
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["description"] == "Owner's current description"
    assert restored.json()["config_version"] == version + 3
    with Session(case.owner_engine) as owner:
        events = owner.exec(select(DomainEvent).where(DomainEvent.asset_id == case.model_id)).all()
        assert len(events) == 3
        assert all(
            "expected_config_version" not in event.payload["changed_fields"] for event in events
        )


def _edit_while_configuration_write_waits(case, change):
    waiting = threading.Event()
    responses, errors = [], []

    def before_execute(_conn, _cursor, statement, _parameters, _context, _many):
        if "model_assets" in statement and "FOR UPDATE" in statement:
            waiting.set()

    def write():
        try:
            responses.append(
                case.client.patch(
                    f"/api/models/{case.model_id}",
                    json={"expected_config_version": 1, "description": "Waiting owner's copy"},
                )
            )
        except Exception as error:
            errors.append(error)

    thread = threading.Thread(target=write)
    event.listen(case.engine, "before_cursor_execute", before_execute)
    try:
        with Session(case.owner_engine) as owner:
            model = owner.get(ModelAsset, case.model_id, with_for_update=True)
            try:
                thread.start()
                assert waiting.wait(5), "HTTP writer never attempted the configuration row lock"
                change(owner, model)
                owner.commit()
            finally:
                owner.rollback()
        thread.join(timeout=10)
        assert not thread.is_alive() and not errors
        return responses[0]
    finally:
        event.remove(case.engine, "before_cursor_execute", before_execute)
        if thread.ident is not None:
            thread.join(timeout=10)


def test_waiting_configuration_write_rechecks_version_after_real_row_lock(model_case):
    def owner_edit(owner, model):
        model.description = "Concurrent committed owner edit"
        model.config_version += 1
        owner.add(model)

    response = _edit_while_configuration_write_waits(model_case, owner_edit)
    assert response.status_code == 409, response.text
    snapshot, count = _snapshot(model_case)
    assert snapshot["description"] == "Concurrent committed owner edit"
    assert snapshot["config_version"] == 2
    assert count == 0


def test_configuration_precondition_does_not_grant_write_authority(model_case):
    case = model_case
    before = _snapshot(case)
    response = case.client.patch(
        f"/api/models/{case.model_id}",
        headers=case.outsider_headers,
        json={"expected_config_version": 1, "description": "Other person's edit"},
    )
    assert response.status_code == 404, response.text
    assert _snapshot(case) == before


def test_configuration_lock_wait_rechecks_revoked_project_authority(model_case):
    def revoke(owner, model):
        project = owner.get(Project, model.project_id)
        project.owner_id = model_case.other_user_id
        owner.add(project)

    before = _snapshot(model_case)
    response = _edit_while_configuration_write_waits(model_case, revoke)
    assert response.status_code == 404, response.text
    assert _snapshot(model_case) == before


def test_configuration_deleted_during_the_lock_wait_returns_not_found(model_case):
    response = _edit_while_configuration_write_waits(
        model_case, lambda owner, model: owner.delete(model)
    )
    assert response.status_code == 404, response.text
    with Session(model_case.owner_engine) as owner:
        assert owner.get(ModelAsset, model_case.model_id) is None
        assert (
            owner.scalar(
                select(func.count())
                .select_from(DomainEvent)
                .where(DomainEvent.asset_id == model_case.model_id)
            )
            == 0
        )


@pytest.mark.parametrize(
    "body", [{"expected_config_version": 1}, {"expected_config_version": 0, "name": "Name"}]
)
def test_configuration_precondition_requires_a_change_and_positive_version(model_case, body):
    before = _snapshot(model_case)
    response = model_case.client.patch(f"/api/models/{model_case.model_id}", json=body)
    assert response.status_code == 422, response.text
    assert _snapshot(model_case) == before
