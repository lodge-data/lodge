"""Actual post-serialization authority withdrawal cannot disclose a committed review result."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.api.admin_entity import resolution
from backend.core.auth.local import LocalAuthProvider
from backend.core.middleware.authz_memo import AuthzMemoMiddleware
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.modules.permissions.tenant_roles import grant_tenant_role
from backend.tests.integration.access.test_model_snapshot_access import (
    access_fixture as access_fixture,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.access.test_model_snapshot_access import (
    native_storage as native_storage,
)
from backend.tests.integration.access.test_model_snapshot_access import storage as storage
from backend.tests.integration.access.test_model_snapshot_access import world as world
from backend.tests.integration.modeling.test_entity_encoder_decision_origin import _decision
from backend.tests.support.entity_encoder_access import encoder_access as encoder_access
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.parametrize("world", ["native"], indirect=True)]


def test_post_dto_model_read_withdrawal_returns_only_a_saved_action_receipt(
    app, encoder_access, monkeypatch, tmp_path
):
    f = encoder_access
    from backend.api.auth import dependencies
    from backend.core.db import session as sessions

    _, decision_id, _ = _decision(f, monkeypatch)
    with Session(f.world.owner_engine) as owner:
        role_id = owner.scalar(
            text("SELECT role_id FROM project_members WHERE project_id=:project AND user_id=:user"),
            {"project": f.world.f.project, "user": f.requester},
        )
        original_caps = list(owner.get(RoleDefinition, role_id).capabilities)
        assert "model.read" in original_caps and not owner.get(User, f.requester).is_admin
        reviewer = RoleDefinition(
            tenant_id=f.world.f.tenant,
            scope="tenant",
            key=f"receipt-review-{uuid.uuid4().hex}",
            name="Resolution reviewer",
            capabilities=["tenant.ontology.manage"],
        )
        owner.add(reviewer)
        owner.flush()
        grant_tenant_role(
            owner,
            tenant_id=f.world.f.tenant,
            role_id=reviewer.id,
            user_id=f.requester,
            principal_kind="user",
        )
        owner.commit()
        reviewer_id = reviewer.id
        token = _token_for(owner.get(User, f.requester))

    def factory():
        return Session(f.world.engine)

    monkeypatch.setattr(sessions, "_session_factory", factory)
    monkeypatch.setattr(dependencies, "_auth_provider", LocalAuthProvider(session_factory=factory))
    app.add_middleware(AuthzMemoMiddleware)
    serialize = resolution._decision_to_read
    serialized = []

    def withdraw_after_payload(*args, **kwargs):
        payload = serialize(*args, **kwargs)
        serialized.append(payload)
        with Session(f.world.owner_engine) as owner:
            role = owner.get(RoleDefinition, role_id)
            role.capabilities = [value for value in original_caps if value != "model.read"]
            owner.add(role)
            owner.commit()
        return payload

    monkeypatch.setattr(resolution, "_decision_to_read", withdraw_after_payload)
    try:
        with TestClient(
            app, headers={"Authorization": "Bearer " + token, "X-Tenant-Id": str(f.world.f.tenant)}
        ) as client:
            response = client.post(
                f"/api/admin/entity-resolution-decisions/{decision_id}/reject",
                json={"note": "One authorized saved review", "protected": False},
            )
        (tmp_path / "actual-post-dto-review-response.json").write_bytes(response.content)
        assert response.status_code == 200 and len(serialized) == 1, response.text
        assert response.json() == {
            "type": "committed_action",
            "decision_id": str(decision_id),
            "action": "reject",
            "results_withheld": True,
        }
        with Session(f.world.owner_engine) as owner:
            row = owner.get(EntityResolutionDecision, decision_id)
            assert row.status == "rejected" and row.decision_note == "One authorized saved review"
    finally:
        with Session(f.world.owner_engine) as owner:
            role = owner.get(RoleDefinition, role_id)
            role.capabilities = original_caps
            owner.add(role)
            owner.execute(
                text("DELETE FROM tenant_role_grants WHERE role_id=:id"), {"id": reviewer_id}
            )
            owner.delete(owner.get(RoleDefinition, reviewer_id))
            owner.commit()
