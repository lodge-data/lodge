"""Tenant isolation for the admin surfaces gated by ``require_tenant_capability``.

That gate admits every ``is_admin`` user, tenant admins included, so the route
body must confine rows to the caller's tenant. For each surface these tests
prove, over HTTP:

- (a) a tenant-A admin cannot read or modify tenant-B rows (404),
- (b) a tenant-A admin still fully works on tenant-A rows,
- (c) a system admin (``is_admin`` with no tenant) keeps the unconfined view.

Every test runs twice. ``policed`` is the production shape: the runtime role
under row-level security, where a tenant caller cannot see deployment-level
(NULL-tenant) rows on strict tables at all. ``owner`` switches to the schema
owner, which bypasses row-level security, so the application-level filters are
proved on their own and the deployment-level read semantics (visible but not
modifiable) are observable.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.core.auth.local import hash_password
from backend.models.access.groups import Group, ProjectGroupMember
from backend.models.access.users import User
from backend.models.assets.custom_fields import AssetCustomFieldSchema
from backend.models.audit.destinations import AuditDestination
from backend.models.communications.broadcast_messages import BroadcastMessage
from backend.models.communications.webhook_deliveries import WebhookDelivery
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.modules.tenants.service import create_tenant
from backend.modules.webhooks import PostResult
from backend.modules.webhooks.service import encrypt_secret

pytestmark = [
    pytest.mark.integration,
    pytest.mark.tenant_isolation,
    pytest.mark.usefixtures("async_redis"),
]


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


_SECRET = "sentinel-sixteen-chars-for-tests-only"


@pytest.fixture(autouse=True, params=["policed", "owner"])
def rls_mode(request: pytest.FixtureRequest, db_session: Session) -> str:
    if request.param == "owner":
        # Transaction-local, so the test's rollback restores the runtime role.
        db_session.execute(text("SELECT set_config('role', session_user, true)"))
    return str(request.param)


@pytest.fixture
def two_tenants(db_session: Session) -> tuple[Tenant, Tenant]:
    a = create_tenant(db_session, name="A", slug=f"a-{uuid.uuid4().hex[:6]}")
    b = create_tenant(db_session, name="B", slug=f"b-{uuid.uuid4().hex[:6]}")
    db_session.commit()
    db_session.refresh(a)
    db_session.refresh(b)
    return a, b


def _user(session: Session, tenant: Tenant | None, *, is_admin: bool, label: str = "u") -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"{label}-{uuid.uuid4().hex[:8]}@t.local",
        display_name=label,
        hashed_password=hash_password("test-password-1234"),
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant.id if tenant is not None else None,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _as(client: TestClient, user: User | None) -> TestClient:
    """Switch the shared client to ``user``; ``None`` makes it anonymous."""
    if user is None:
        client.headers.pop("Authorization", None)
    else:
        client.headers["Authorization"] = f"Bearer {tokens.issue_token_pair(user).access_token}"
    return client


def _project(session: Session, tenant: Tenant, owner: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        name=f"p-{uuid.uuid4().hex[:8]}",
        owner_id=owner.id,
        tenant_id=tenant.id,
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


@pytest.fixture
def world(db_session: Session, two_tenants: tuple[Tenant, Tenant]) -> dict[str, Any]:
    a, b = two_tenants
    admin_a = _user(db_session, a, is_admin=True, label="admin-a")
    admin_b = _user(db_session, b, is_admin=True, label="admin-b")
    return {
        "a": a,
        "b": b,
        "admin_a": admin_a,
        "admin_b": admin_b,
        "user_a": _user(db_session, a, is_admin=False, label="user-a"),
        "user_b": _user(db_session, b, is_admin=False, label="user-b"),
        "sysadmin": _user(db_session, None, is_admin=True, label="sys"),
        "project_a": _project(db_session, a, admin_a),
        "project_b": _project(db_session, b, admin_b),
    }


# ---------------------------------------------------------------------------
# 1. Webhooks
# ---------------------------------------------------------------------------


def _webhook_body(name: str, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "url": f"https://example.com/{name}",
        "secret": _SECRET,
        "event_patterns": ["asset.archived"],
        "enabled": True,
        **extra,
    }


class _OkPoster:
    def post(self, url: str, **_kwargs: Any) -> PostResult:
        return PostResult(status_code=200, error=None)


class TestWebhookTenantIsolation:
    def _seed_delivery(self, session: Session, sub_id: uuid.UUID) -> WebhookDelivery:
        event = DomainEvent(
            verb="asset.archived", payload={}, emitted_at=datetime.now(timezone.utc)
        )
        session.add(event)
        session.commit()
        delivery = WebhookDelivery(
            subscription_id=sub_id,
            event_id=event.id,
            url="https://example.com/hook",
            tenant_id=session.get(WebhookSubscription, sub_id).tenant_id,  # type: ignore[union-attr]
            attempt_count=3,
            last_status_code=500,
            sent_at=datetime.now(timezone.utc),
        )
        session.add(delivery)
        session.commit()
        session.refresh(delivery)
        return delivery

    def test_list_is_confined_to_the_callers_tenant(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        mine = client.post("/api/webhook-subscriptions", json=_webhook_body("mine"))
        assert mine.status_code == 201, mine.text
        _as(client, world["admin_b"])
        theirs = client.post("/api/webhook-subscriptions", json=_webhook_body("theirs"))
        assert theirs.status_code == 201, theirs.text

        _as(client, world["admin_a"])
        names = {row["name"] for row in client.get("/api/webhook-subscriptions").json()}
        assert names == {"mine"}

        _as(client, world["sysadmin"])
        names = {row["name"] for row in client.get("/api/webhook-subscriptions").json()}
        assert {"mine", "theirs"} <= names

    def test_foreign_subscription_is_404_on_every_route(
        self, client: TestClient, db_session: Session, world: dict[str, Any], app
    ) -> None:
        from backend.api.webhook_subscriptions import _default_test_poster

        _as(client, world["admin_b"])
        sub = client.post("/api/webhook-subscriptions", json=_webhook_body("b-hook")).json()
        sub_id = sub["id"]
        delivery_id = self._seed_delivery(db_session, uuid.UUID(sub_id)).id
        base = f"/api/webhook-subscriptions/{sub_id}"

        app.dependency_overrides[_default_test_poster] = lambda: _OkPoster()
        try:
            _as(client, world["admin_a"])
            assert client.patch(base, json={"name": "hijacked"}).status_code == 404
            assert client.post(f"{base}/rotate-secret").status_code == 404
            assert client.get(f"{base}/deliveries").status_code == 404
            assert client.post(f"{base}/test").status_code == 404
            retry = client.post(f"/api/webhook-deliveries/{delivery_id}/retry")
            assert retry.status_code == 404
            assert client.delete(base).status_code == 404
        finally:
            app.dependency_overrides.pop(_default_test_poster, None)

        db_session.expire_all()
        row = db_session.get(WebhookSubscription, uuid.UUID(sub_id))
        assert row is not None and row.name == "b-hook"
        refreshed = db_session.get(WebhookDelivery, delivery_id)
        assert refreshed is not None and refreshed.sent_at is not None

    def test_own_subscription_works_end_to_end(
        self, client: TestClient, db_session: Session, world: dict[str, Any], app
    ) -> None:
        from backend.api.webhook_subscriptions import _default_test_poster

        _as(client, world["admin_a"])
        sub = client.post(
            "/api/webhook-subscriptions",
            json=_webhook_body("a-hook", project_id=str(world["project_a"].id)),
        )
        assert sub.status_code == 201, sub.text
        sub_id = sub.json()["id"]
        row = db_session.get(WebhookSubscription, uuid.UUID(sub_id))
        assert row is not None and row.tenant_id == world["a"].id
        delivery_id = self._seed_delivery(db_session, uuid.UUID(sub_id)).id
        base = f"/api/webhook-subscriptions/{sub_id}"

        app.dependency_overrides[_default_test_poster] = lambda: _OkPoster()
        try:
            assert client.patch(base, json={"name": "renamed"}).json()["name"] == "renamed"
            assert client.post(f"{base}/rotate-secret").status_code == 200
            assert client.get(f"{base}/deliveries").status_code == 200
            assert client.post(f"{base}/test").status_code == 200
        finally:
            app.dependency_overrides.pop(_default_test_poster, None)
        retry = client.post(f"/api/webhook-deliveries/{delivery_id}/retry")
        assert retry.status_code == 200, retry.text
        assert client.delete(base).status_code == 204

    def test_create_rejects_another_tenants_project(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        res = client.post(
            "/api/webhook-subscriptions",
            json=_webhook_body("x", project_id=str(world["project_b"].id)),
        )
        assert res.status_code == 404

    def test_tenant_admin_cannot_touch_deployment_level_subscription(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        deployment = WebhookSubscription(
            user_id=world["sysadmin"].id,
            tenant_id=None,
            name="deployment",
            url="https://example.com/dep",
            secret=encrypt_secret(_SECRET),
            event_patterns=["asset.*"],
            enabled=True,
        )
        db_session.add(deployment)
        db_session.commit()

        _as(client, world["admin_a"])
        assert "deployment" not in {
            r["name"] for r in client.get("/api/webhook-subscriptions").json()
        }
        assert client.delete(f"/api/webhook-subscriptions/{deployment.id}").status_code == 404

        _as(client, world["sysadmin"])
        assert client.delete(f"/api/webhook-subscriptions/{deployment.id}").status_code == 204


# ---------------------------------------------------------------------------
# 2. Broadcast
# ---------------------------------------------------------------------------


def _broadcast(
    session: Session,
    *,
    message: str,
    tenant: Tenant | None,
    audience: str = "all",
) -> BroadcastMessage:
    row = BroadcastMessage(
        message=message,
        severity="info",
        target_audience=audience,
        tenant_id=tenant.id if tenant is not None else None,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


class TestBroadcastTenantIsolation:
    def test_admin_list_and_mutations_are_confined(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        mine = _broadcast(db_session, message="mine", tenant=world["a"])
        theirs = _broadcast(db_session, message="theirs", tenant=world["b"])
        deployment = _broadcast(db_session, message="deployment", tenant=None)

        _as(client, world["admin_a"])
        listed = {row["message"] for row in client.get("/api/admin/broadcast").json()}
        assert listed == {"mine"}
        for foreign in (theirs, deployment):
            assert (
                client.patch(
                    f"/api/admin/broadcast/{foreign.id}", json={"message": "x"}
                ).status_code
                == 404
            )
            assert client.delete(f"/api/admin/broadcast/{foreign.id}").status_code == 404
        patched = client.patch(f"/api/admin/broadcast/{mine.id}", json={"message": "edited"})
        assert patched.status_code == 200
        assert client.delete(f"/api/admin/broadcast/{mine.id}").status_code == 204

        _as(client, world["sysadmin"])
        sys_listed = {row["message"] for row in client.get("/api/admin/broadcast").json()}
        assert {"theirs", "deployment"} <= sys_listed
        assert client.delete(f"/api/admin/broadcast/{theirs.id}").status_code == 204

    def test_tenant_admin_create_is_stamped_and_project_checked(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        created = client.post("/api/admin/broadcast", json={"message": "hello a"})
        assert created.status_code == 201, created.text
        row = db_session.get(BroadcastMessage, uuid.UUID(created.json()["id"]))
        assert row is not None and row.tenant_id == world["a"].id

        foreign = client.post(
            "/api/admin/broadcast",
            json={"message": "x", "project_id": str(world["project_b"].id)},
        )
        assert foreign.status_code == 404
        own_project = client.post(
            "/api/admin/broadcast",
            json={"message": "p", "project_id": str(world["project_a"].id)},
        )
        assert own_project.status_code == 201

    def test_anonymous_login_page_shows_only_deployment_wide_broadcasts(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _broadcast(db_session, message="tenant a notice", tenant=world["a"])
        _broadcast(db_session, message="deployment notice", tenant=None)

        _as(client, None)
        messages = {row["message"] for row in client.get("/api/broadcast/active").json()}
        assert messages == {"deployment notice"}

    def test_authenticated_delivery_is_deployment_plus_own_tenant(
        self, client: TestClient, db_session: Session, world: dict[str, Any], rls_mode: str
    ) -> None:
        # broadcast_messages is a catalog table (migration 0640): a project-less
        # broadcast with no tenant reaches every tenant under row security too.
        deployment = {"deployment"}
        _broadcast(db_session, message="a notice", tenant=world["a"], audience="authenticated")
        _broadcast(db_session, message="b notice", tenant=world["b"], audience="authenticated")
        _broadcast(db_session, message="deployment", tenant=None, audience="authenticated")

        _as(client, world["user_a"])
        seen_a = {r["message"] for r in client.get("/api/broadcast/active/authenticated").json()}
        assert seen_a == {"a notice"} | deployment
        _as(client, world["user_b"])
        seen_b = {r["message"] for r in client.get("/api/broadcast/active/authenticated").json()}
        assert seen_b == {"b notice"} | deployment
        _as(client, world["sysadmin"])
        seen_sys = {r["message"] for r in client.get("/api/broadcast/active/authenticated").json()}
        assert seen_sys == {"deployment"}


# ---------------------------------------------------------------------------
# 3. Groups
# ---------------------------------------------------------------------------


def _group(session: Session, name: str, tenant: Tenant | None) -> Group:
    row = Group(name=name, tenant_id=tenant.id if tenant is not None else None)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


class TestGroupTenantIsolation:
    def test_tenant_admin_sees_and_manages_own_groups(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _group(db_session, "b-group", world["b"])
        _group(db_session, "deployment-group", None)

        _as(client, world["admin_a"])
        created = client.post("/api/groups", json={"name": "a-group"})
        assert created.status_code == 201, created.text
        group_id = created.json()["id"]
        row = db_session.get(Group, uuid.UUID(group_id))
        assert row is not None and row.tenant_id == world["a"].id

        names = {g["name"] for g in client.get("/api/groups").json()}
        assert names == {"a-group"}

        member = client.post(
            f"/api/groups/{group_id}/members", json={"user_id": str(world["user_a"].id)}
        )
        assert member.status_code == 201, member.text
        member_row = client.get(f"/api/groups/{group_id}/members").json()
        assert [m["user_id"] for m in member_row] == [str(world["user_a"].id)]
        assert client.get(f"/api/groups/{group_id}/project-grants").status_code == 200
        removed = client.delete(f"/api/groups/{group_id}/members/{world['user_a'].id}")
        assert removed.status_code == 204
        assert client.delete(f"/api/groups/{group_id}").status_code == 204

    def test_same_group_name_is_allowed_in_different_tenants(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _group(db_session, "ops", world["b"])
        _as(client, world["admin_a"])
        assert client.post("/api/groups", json={"name": "ops"}).status_code == 201
        assert client.post("/api/groups", json={"name": "ops"}).status_code == 409

    def test_foreign_and_deployment_groups_are_404(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        theirs_id = _group(db_session, "theirs", world["b"]).id
        deployment_id = _group(db_session, "deployment", None).id

        _as(client, world["admin_a"])
        for gid in (theirs_id, deployment_id):
            assert client.delete(f"/api/groups/{gid}").status_code == 404
            assert client.get(f"/api/groups/{gid}/members").status_code == 404
            assert client.get(f"/api/groups/{gid}/project-grants").status_code == 404
            add = client.post(
                f"/api/groups/{gid}/members", json={"user_id": str(world["user_a"].id)}
            )
            assert add.status_code == 404
            rm = client.delete(f"/api/groups/{gid}/members/{world['user_a'].id}")
            assert rm.status_code == 404
        db_session.expire_all()
        assert db_session.get(Group, theirs_id) is not None
        assert db_session.get(Group, deployment_id) is not None

    def test_member_must_belong_to_the_callers_tenant(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        group_id = client.post("/api/groups", json={"name": "a-only"}).json()["id"]
        res = client.post(
            f"/api/groups/{group_id}/members", json={"user_id": str(world["user_b"].id)}
        )
        assert res.status_code == 404

    def test_grant_requires_a_group_in_the_callers_tenant(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        theirs = _group(db_session, "theirs", world["b"])
        _as(client, world["admin_a"])
        res = client.post(
            f"/api/projects/{world['project_a'].id}/group-grants",
            json={"group_id": str(theirs.id), "role": "viewer"},
        )
        assert res.status_code == 404

    def test_project_grants_report_whether_the_caller_can_manage_them(
        self, client: TestClient, db_session: Session, world: dict[str, Any], rls_mode: str
    ) -> None:
        _as(client, world["admin_a"])
        group_id = client.post("/api/groups", json={"name": "granted"}).json()["id"]
        granted = client.post(
            f"/api/projects/{world['project_a'].id}/group-grants",
            json={"group_id": group_id, "role": "viewer"},
        )
        assert granted.status_code == 200, granted.text

        grants = client.get(f"/api/groups/{group_id}/project-grants").json()
        assert [g["can_manage"] for g in grants] == [True]

        # A grant on a project the caller holds no authority over (here one
        # in another tenant) is listed but not manageable.
        unowned = world["project_b"]
        db_session.add(
            ProjectGroupMember(
                project_id=unowned.id,
                group_id=uuid.UUID(group_id),
                role_id=role_id_for_key(db_session, key="viewer", tenant_id=world["a"].id),
                tenant_id=world["a"].id,
            )
        )
        db_session.commit()
        grants = client.get(f"/api/groups/{group_id}/project-grants").json()
        by_project = {g["project_id"]: g["can_manage"] for g in grants}
        assert by_project[str(world["project_a"].id)] is True
        # Under row-level security the other tenant's grant is not visible at all.
        assert by_project.get(str(unowned.id), False) is False
        if rls_mode == "owner":
            assert str(unowned.id) in by_project

    def test_system_admin_keeps_the_deployment_group_view(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _group(db_session, "b-group", world["b"])
        deployment = _group(db_session, "deployment-group", None)

        _as(client, world["sysadmin"])
        names = {g["name"] for g in client.get("/api/groups").json()}
        assert names == {"deployment-group"}
        assert client.delete(f"/api/groups/{deployment.id}").status_code == 204


# ---------------------------------------------------------------------------
# 4. Per-user notification subscriptions
# ---------------------------------------------------------------------------


class TestAdminUserSubscriptionsTenantIsolation:
    def test_foreign_user_is_404_on_every_route(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["sysadmin"])
        created = client.post(
            f"/api/admin/users/{world['user_b'].id}/subscriptions",
            json={"project_id": str(world["project_b"].id), "delivery": "email"},
        )
        assert created.status_code == 201, created.text
        sub_id = created.json()["id"]
        base = f"/api/admin/users/{world['user_b'].id}/subscriptions"

        _as(client, world["admin_a"])
        assert client.get(base).status_code == 404
        post = client.post(
            base, json={"project_id": str(world["project_a"].id), "delivery": "email"}
        )
        assert post.status_code == 404
        assert client.patch(f"{base}/{sub_id}", json={"delivery": "email"}).status_code == 404
        assert client.post(f"{base}/{sub_id}/pause").status_code == 404
        assert client.post(f"{base}/{sub_id}/resume").status_code == 404
        assert client.delete(f"{base}/{sub_id}").status_code == 404

    def test_own_tenant_user_works_and_foreign_project_is_refused(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        base = f"/api/admin/users/{world['user_a'].id}/subscriptions"
        refused = client.post(
            base, json={"project_id": str(world["project_b"].id), "delivery": "email"}
        )
        assert refused.status_code == 400
        created = client.post(
            base, json={"project_id": str(world["project_a"].id), "delivery": "email"}
        )
        assert created.status_code == 201, created.text
        sub_id = created.json()["id"]
        assert len(client.get(base).json()) == 1
        assert client.post(f"{base}/{sub_id}/pause").status_code == 200
        assert client.post(f"{base}/{sub_id}/resume").status_code == 200
        assert client.patch(f"{base}/{sub_id}", json={"delivery": "email"}).status_code == 200
        assert client.delete(f"{base}/{sub_id}").status_code == 204

    def test_system_admin_reaches_any_tenants_user(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["sysadmin"])
        res = client.post(
            f"/api/admin/users/{world['user_a'].id}/subscriptions",
            json={"project_id": str(world["project_a"].id), "delivery": "email"},
        )
        assert res.status_code == 201, res.text


# ---------------------------------------------------------------------------
# 5. Custom fields
# ---------------------------------------------------------------------------


def _schema(session: Session, name: str, tenant: Tenant | None) -> AssetCustomFieldSchema:
    row = AssetCustomFieldSchema(
        tenant_id=tenant.id if tenant is not None else None,
        asset_kind="document",
        field_name=name,
        field_type="text",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


class TestCustomFieldSchemaTenantIsolation:
    def test_list_is_own_tenant_plus_globals(
        self, client: TestClient, db_session: Session, world: dict[str, Any], rls_mode: str
    ) -> None:
        _schema(db_session, "mine", world["a"])
        _schema(db_session, "theirs", world["b"])
        _schema(db_session, "global_field", None)

        _as(client, world["admin_a"])
        names = {r["field_name"] for r in client.get("/api/admin/asset-custom-fields").json()}
        # A catalog table since 0640: global schemas are readable under row
        # security as well as through the application filter.
        assert names == {"mine", "global_field"}

        _as(client, world["sysadmin"])
        names = {r["field_name"] for r in client.get("/api/admin/asset-custom-fields").json()}
        assert {"mine", "theirs", "global_field"} <= names

    def test_delete_only_own_tenant_rows(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        mine = _schema(db_session, "mine", world["a"]).id
        theirs = _schema(db_session, "theirs", world["b"]).id
        global_row = _schema(db_session, "global_field", None).id
        base = "/api/admin/asset-custom-fields"

        _as(client, world["admin_a"])
        assert client.delete(f"{base}/{theirs}").status_code == 404
        assert client.delete(f"{base}/{global_row}").status_code == 404
        assert client.delete(f"{base}/{mine}").status_code == 204

        _as(client, world["sysadmin"])
        assert client.delete(f"{base}/{global_row}").status_code == 204
        assert client.delete(f"{base}/{theirs}").status_code == 204


# ---------------------------------------------------------------------------
# 6. Quality rules asset picker
# ---------------------------------------------------------------------------


def _document(session: Session, project: Project, title: str) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        title=title,
        source_path=f"/d/{uuid.uuid4().hex}",
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


class TestQualityAssetPickerTenantIsolation:
    URL = "/api/admin/quality-rules/asset-options"

    def test_picker_is_confined_to_the_callers_projects(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        mine = _document(db_session, world["project_a"], "picker-mine")
        theirs = _document(db_session, world["project_b"], "picker-theirs")

        _as(client, world["admin_a"])
        res = client.get(self.URL, params={"kind": "document"})
        assert res.status_code == 200, res.text
        ids = {h["id"] for h in res.json()["hits"]}
        assert str(mine.id) in ids and str(theirs.id) not in ids
        assert res.json()["total"] == len(ids)

        scoped = client.get(
            self.URL, params={"kind": "document", "project_id": str(world["project_a"].id)}
        )
        assert scoped.status_code == 200
        assert {h["id"] for h in scoped.json()["hits"]} == {str(mine.id)}

    def test_supplied_foreign_project_id_is_404(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _document(db_session, world["project_b"], "picker-theirs")
        _as(client, world["admin_a"])
        res = client.get(
            self.URL, params={"kind": "document", "project_id": str(world["project_b"].id)}
        )
        assert res.status_code == 404

    def test_system_admin_sees_every_project(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        mine = _document(db_session, world["project_a"], "picker-mine")
        theirs = _document(db_session, world["project_b"], "picker-theirs")
        _as(client, world["sysadmin"])
        ids = {h["id"] for h in client.get(self.URL, params={"kind": "document"}).json()["hits"]}
        assert {str(mine.id), str(theirs.id)} <= ids


# ---------------------------------------------------------------------------
# 7. Audit destinations
# ---------------------------------------------------------------------------


def _destination(session: Session, name: str, tenant: Tenant | None) -> AuditDestination:
    row = AuditDestination(
        id=uuid.uuid4(),
        tenant_id=tenant.id if tenant is not None else None,
        name=name,
        url="https://siem.example.com/ingest",
        hmac_secret="x" * 32,
        enabled=True,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


class TestAuditDestinationTenantIsolation:
    BASE = "/api/admin/audit-destinations"

    def test_deployment_level_destinations_are_immutable_for_tenants(
        self, client: TestClient, db_session: Session, world: dict[str, Any], rls_mode: str
    ) -> None:
        deployment_id = _destination(db_session, "deployment", None).id

        _as(client, world["admin_a"])
        listed = "deployment" in {d["name"] for d in client.get(self.BASE).json()}
        # Row-level security hides the row outright (404); without it the
        # application lists it read-only and refuses changes with 403.
        assert listed == (rls_mode == "owner")
        expected = 403 if rls_mode == "owner" else 404
        for res in (
            client.patch(f"{self.BASE}/{deployment_id}", json={"enabled": False}),
            client.delete(f"{self.BASE}/{deployment_id}"),
            client.post(f"{self.BASE}/{deployment_id}/test"),
        ):
            assert res.status_code == expected, res.text
        if rls_mode == "owner":
            assert "system administrator" in res.json()["detail"]
        db_session.expire_all()
        row = db_session.get(AuditDestination, deployment_id)
        assert row is not None and row.enabled is True

    def test_foreign_destination_is_404_and_own_is_manageable(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        mine = _destination(db_session, "mine", world["a"])
        theirs = _destination(db_session, "theirs", world["b"])

        _as(client, world["admin_a"])
        assert client.patch(f"{self.BASE}/{theirs.id}", json={"enabled": False}).status_code == 404
        assert client.delete(f"{self.BASE}/{theirs.id}").status_code == 404
        assert client.post(f"{self.BASE}/{theirs.id}/test").status_code == 404
        patched = client.patch(f"{self.BASE}/{mine.id}", json={"enabled": False})
        assert patched.status_code == 200, patched.text
        assert client.delete(f"{self.BASE}/{mine.id}").status_code == 204

    def test_system_admin_can_change_deployment_level_destination(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        deployment = _destination(db_session, "deployment", None)
        _as(client, world["sysadmin"])
        assert (
            client.patch(f"{self.BASE}/{deployment.id}", json={"enabled": False}).status_code == 200
        )
        assert client.delete(f"{self.BASE}/{deployment.id}").status_code == 204
