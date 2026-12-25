"""Tenant-scoped audit log, model usage, and billing/usage read views.

Each surface is reachable by a tenant administrator (or a holder of the named
capability) and must show that caller only their own tenant:

- ``GET /admin/audit`` and ``/admin/audit/categories``: ``security.audit.read``.
- ``GET /admin/usage``: ``tenant.model_compute.manage``.
- ``GET /admin/{tenant-usage,tenant-quotas,cost-attribution,billing-reports}/self``:
  ``tenant.settings.read``, taking the tenant only from the caller.

Every test runs twice: ``policed`` is the production shape (row-level security
as the runtime role), ``owner`` bypasses row-level security so the
application-level filters are proved on their own.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.quotas import TenantQuota
from backend.models.tenants.tenants import Tenant
from backend.models.usage.events import UsageEvent
from backend.models.usage.token_usage import TokenUsage
from backend.modules.tenants.service import create_tenant

pytestmark = [
    pytest.mark.integration,
    pytest.mark.tenant_isolation,
    pytest.mark.usefixtures("async_redis"),
]


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


@pytest.fixture(autouse=True, params=["policed", "owner"])
def rls_mode(request: pytest.FixtureRequest, db_session: Session) -> str:
    if request.param == "owner":
        db_session.execute(text("SELECT set_config('role', session_user, true)"))
    return str(request.param)


def _user(session: Session, tenant: Tenant | None, *, is_admin: bool, label: str) -> User:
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


def _grant(session: Session, user: User, capabilities: list[str]) -> None:
    role = RoleDefinition(
        tenant_id=user.tenant_id,
        project_id=None,
        scope="tenant",
        key=f"custom_{uuid.uuid4().hex[:8]}",
        name="Custom tenant role",
        description="Test grant.",
        capabilities=capabilities,
        builtin=False,
        public_label="member",
        grants_project_read=False,
    )
    session.add(role)
    session.flush()
    session.add(
        TenantRoleGrant(tenant_id=user.tenant_id, user_id=user.id, group_id=None, role_id=role.id)
    )
    session.commit()


def _as(client: TestClient, user: User) -> TestClient:
    client.headers["Authorization"] = f"Bearer {issue_token_pair(user).access_token}"
    return client


@pytest.fixture
def world(db_session: Session) -> dict:
    a = create_tenant(db_session, name="A", slug=f"a-{uuid.uuid4().hex[:6]}")
    b = create_tenant(db_session, name="B", slug=f"b-{uuid.uuid4().hex[:6]}")
    db_session.commit()
    db_session.refresh(a)
    db_session.refresh(b)
    admin_a = _user(db_session, a, is_admin=True, label="admin-a")
    admin_b = _user(db_session, b, is_admin=True, label="admin-b")
    return {
        "a": a,
        "b": b,
        "admin_a": admin_a,
        "admin_b": admin_b,
        "member_a": _user(db_session, a, is_admin=False, label="member-a"),
        "sysadmin": _user(db_session, None, is_admin=True, label="sys"),
    }


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


def _audit(session: Session, tenant: Tenant | None, event_type: str, **kw) -> None:
    with tenant_scope(tenant.id if tenant is not None else None):
        record_event(session=session, event_type=event_type, **kw)


@pytest.fixture
def audit_rows(db_session: Session, world: dict) -> None:
    _audit(db_session, world["a"], "tsa.a.event", actor_email="actor@a.local", target_id="t-1")
    _audit(db_session, world["b"], "tsa.b.event", actor_email="actor@b.local", target_id="t-1")
    _audit(db_session, None, "tsa.null.event", actor_email="actor@a.local", target_id="t-1")


def _event_types(res) -> set[str]:
    assert res.status_code == 200, res.text
    return {e["event_type"] for e in res.json()["events"] if e["event_type"].startswith("tsa.")}


class TestAuditLogTenantScope:
    def test_tenant_admin_sees_only_own_tenant(
        self, client: TestClient, world: dict, audit_rows: None
    ) -> None:
        res = _as(client, world["admin_a"]).get("/api/admin/audit", params={"limit": 500})
        assert _event_types(res) == {"tsa.a.event"}

    def test_total_counts_only_own_tenant(
        self, client: TestClient, world: dict, audit_rows: None
    ) -> None:
        res = _as(client, world["admin_a"]).get(
            "/api/admin/audit", params={"event_type": "tsa.b.event"}
        )
        assert res.status_code == 200, res.text
        assert res.json()["total"] == 0 and res.json()["events"] == []
        res = client.get("/api/admin/audit", params={"event_type": "tsa.a.event"})
        assert res.json()["total"] == 1

    def test_filters_never_widen_the_tenant(
        self, client: TestClient, world: dict, audit_rows: None
    ) -> None:
        _as(client, world["admin_a"])
        # actor_email / target_id match rows of other tenants and of NULL tenant.
        for params in (
            {"actor_email": "actor@a.local"},
            {"target_id": "t-1"},
            {"target_type": None, "outcome": "success"},
            {"since": "2000-01-01T00:00:00Z"},
            {"event_types": ["tsa.a.event", "tsa.b.event", "tsa.null.event"]},
        ):
            clean = {k: v for k, v in params.items() if v is not None}
            res = client.get("/api/admin/audit", params={**clean, "limit": 500})
            assert _event_types(res) == {"tsa.a.event"}, params

    def test_system_admin_sees_every_tenant(
        self, client: TestClient, world: dict, audit_rows: None, rls_mode: str
    ) -> None:
        res = _as(client, world["sysadmin"]).get("/api/admin/audit", params={"limit": 500})
        seen = _event_types(res)
        if rls_mode == "owner":
            assert seen == {"tsa.a.event", "tsa.b.event", "tsa.null.event"}
        else:
            assert {"tsa.a.event", "tsa.b.event"} <= seen

    def test_grant_holder_reads_own_tenant_and_member_is_refused(
        self, client: TestClient, db_session: Session, world: dict, audit_rows: None
    ) -> None:
        holder = world["member_a"]
        _as(client, holder)
        assert client.get("/api/admin/audit").status_code == 403
        _grant(db_session, holder, ["security.audit.read"])
        _as(client, holder)
        assert _event_types(client.get("/api/admin/audit", params={"limit": 500})) == {
            "tsa.a.event"
        }
        assert client.get("/api/admin/audit/categories").status_code == 200

    def test_unrelated_grant_is_refused(
        self, client: TestClient, db_session: Session, world: dict
    ) -> None:
        holder = world["member_a"]
        _grant(db_session, holder, ["tenant.user.read"])
        _as(client, holder)
        assert client.get("/api/admin/audit").status_code == 403
        assert client.get("/api/admin/audit/categories").status_code == 403

    def test_chain_verification_stays_system_only(self, client: TestClient, world: dict) -> None:
        assert _as(client, world["admin_a"]).get("/api/admin/audit/verify").status_code == 403
        assert _as(client, world["sysadmin"]).get("/api/admin/audit/verify").status_code == 200


# ---------------------------------------------------------------------------
# Model usage
# ---------------------------------------------------------------------------


def _usage(session: Session, tenant: Tenant | None, user: User | None, cost: float) -> None:
    with tenant_scope(tenant.id if tenant is not None else None):
        session.add(
            TokenUsage(
                tenant_id=tenant.id if tenant is not None else None,
                user_id=user.id if user is not None else None,
                provider="openai",
                model_id=f"tsa-model-{cost}",
                input_tokens=10,
                output_tokens=5,
                input_cost_usd=cost / 2,
                output_cost_usd=cost / 2,
                total_cost_usd=cost,
            )
        )
        session.commit()


@pytest.fixture
def usage_rows(db_session: Session, world: dict) -> None:
    _usage(db_session, world["a"], world["admin_a"], 1.0)
    _usage(db_session, world["b"], world["admin_b"], 2.0)
    _usage(db_session, None, None, 4.0)


class TestModelUsageTenantScope:
    def test_tenant_admin_sees_only_own_tenant_usage(
        self, client: TestClient, world: dict, usage_rows: None
    ) -> None:
        res = _as(client, world["admin_a"]).get("/api/admin/usage")
        assert res.status_code == 200, res.text
        body = res.json()
        assert {m["model_id"] for m in body["models"] if m["model_id"].startswith("tsa-")} == {
            "tsa-model-1.0"
        }
        assert body["totals"]["total_cost_usd"] == pytest.approx(1.0)
        assert [u["user_email"] for u in body["users"]] == [world["admin_a"].email]
        assert {r["user_email"] for r in body["recent"]} == {world["admin_a"].email}
        assert world["admin_b"].email not in res.text

    def test_system_admin_sees_deployment_wide_usage(
        self, client: TestClient, world: dict, usage_rows: None, rls_mode: str
    ) -> None:
        res = _as(client, world["sysadmin"]).get("/api/admin/usage")
        assert res.status_code == 200, res.text
        models = {m["model_id"] for m in res.json()["models"] if m["model_id"].startswith("tsa-")}
        if rls_mode == "owner":
            assert models == {"tsa-model-1.0", "tsa-model-2.0", "tsa-model-4.0"}
        else:
            assert {"tsa-model-1.0", "tsa-model-2.0"} <= models

    def test_deployment_fields_still_returned_to_tenant(
        self, client: TestClient, world: dict
    ) -> None:
        body = _as(client, world["admin_a"]).get("/api/admin/usage").json()
        assert "max_monthly_cost_usd_per_user" in body
        assert len(body["active_models"]) == 2

    def test_capability_gate(self, client: TestClient, db_session: Session, world: dict) -> None:
        holder = world["member_a"]
        assert _as(client, holder).get("/api/admin/usage").status_code == 403
        _grant(db_session, holder, ["tenant.user.read"])
        assert _as(client, holder).get("/api/admin/usage").status_code == 403
        _grant(db_session, holder, ["tenant.model_compute.manage"])
        assert _as(client, holder).get("/api/admin/usage").status_code == 200


# ---------------------------------------------------------------------------
# Billing & usage self routes
# ---------------------------------------------------------------------------

SELF_ROUTES = (
    "/api/admin/tenant-usage/self",
    "/api/admin/tenant-quotas/self",
    "/api/admin/cost-attribution/self",
    "/api/admin/billing-reports/self",
)


@pytest.fixture
def metering(db_session: Session, world: dict) -> dict:
    now = datetime.now(timezone.utc)
    projects = {}
    for key in ("a", "b"):
        owner = world[f"admin_{key}"]
        project = Project(
            id=uuid.uuid4(), name=f"tsa-proj-{key}", owner_id=owner.id, tenant_id=world[key].id
        )
        db_session.add(project)
        db_session.flush()
        projects[key] = project
        db_session.add(
            UsageEvent(
                tenant_id=world[key].id,
                project_id=project.id,
                metric="api_calls",
                quantity=7 if key == "a" else 900,
                emitted_at=now,
            )
        )
        db_session.add(
            TenantQuota(
                tenant_id=world[key].id,
                metric="api_calls",
                limit_value=100 if key == "a" else 5000,
                period="monthly",
                enabled=True,
                created_by=world["sysadmin"].id,
            )
        )
    db_session.commit()
    return projects


class TestBillingUsageSelfRoutes:
    def test_tenant_usage_is_own_tenant(self, client: TestClient, world: dict, metering) -> None:
        res = _as(client, world["admin_a"]).get("/api/admin/tenant-usage/self")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["tenant_id"] == str(world["a"].id)
        api = next(m for m in body["metrics"] if m["metric"] == "api_calls")
        assert api["value"] == 7
        assert api["quota"]["limit"] == 100

    def test_quotas_are_own_tenant_and_withhold_operator_id(
        self, client: TestClient, world: dict, metering
    ) -> None:
        res = _as(client, world["admin_a"]).get("/api/admin/tenant-quotas/self")
        assert res.status_code == 200, res.text
        rows = res.json()
        assert [r["quota"]["tenant_id"] for r in rows] == [str(world["a"].id)]
        assert [r["quota"]["limit_value"] for r in rows] == [100]
        assert rows[0]["quota"]["created_by"] is None

    def test_cost_attribution_is_own_tenant(
        self, client: TestClient, world: dict, metering
    ) -> None:
        res = _as(client, world["admin_a"]).get("/api/admin/cost-attribution/self")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["tenant_id"] == str(world["a"].id)
        assert {r["project_name"] for r in body["rows"]} == {"tsa-proj-a"}

    def test_billing_report_is_own_tenant_json_and_csv(
        self, client: TestClient, world: dict, metering
    ) -> None:
        _as(client, world["admin_a"])
        res = client.get("/api/admin/billing-reports/self")
        assert res.status_code == 200, res.text
        rows = res.json()["rows"]
        assert {r["tenant_id"] for r in rows} == {str(world["a"].id)}
        assert [r["value"] for r in rows if r["metric"] == "api_calls"] == [7]
        csv = client.get("/api/admin/billing-reports/self", params={"format": "csv"})
        assert csv.status_code == 200
        assert str(world["b"].id) not in csv.text

    @pytest.mark.parametrize("url", SELF_ROUTES)
    def test_tenant_parameter_is_ignored(
        self, client: TestClient, world: dict, metering, url: str
    ) -> None:
        _as(client, world["admin_a"])
        res = client.get(url, params={"tenant_id": str(world["b"].id)})
        assert res.status_code == 200, res.text
        assert str(world["b"].id) not in res.text
        assert "tsa-proj-b" not in res.text

    @pytest.mark.parametrize("url", SELF_ROUTES)
    def test_other_tenant_header_is_refused(
        self, client: TestClient, world: dict, metering, url: str
    ) -> None:
        _as(client, world["admin_a"])
        res = client.get(url, headers={"X-Tenant-Id": str(world["b"].id)})
        assert res.status_code == 403, res.text
        assert res.json() == {"detail": "Organization access denied"}

    @pytest.mark.parametrize("url", SELF_ROUTES)
    def test_capability_gate(
        self, client: TestClient, db_session: Session, world: dict, url: str
    ) -> None:
        holder = world["member_a"]
        assert _as(client, holder).get(url).status_code == 403
        _grant(db_session, holder, ["tenant.user.read"])
        assert _as(client, holder).get(url).status_code == 403
        _grant(db_session, holder, ["tenant.settings.read"])
        assert _as(client, holder).get(url).status_code == 200

    @pytest.mark.parametrize("url", SELF_ROUTES)
    def test_session_without_a_tenant_is_refused(
        self, client: TestClient, world: dict, url: str
    ) -> None:
        res = _as(client, world["sysadmin"]).get(url)
        assert res.status_code == 400, res.text

    def test_system_routes_stay_system_only(
        self, client: TestClient, world: dict, metering
    ) -> None:
        _as(client, world["admin_a"])
        tid = world["a"].id
        assert client.get(f"/api/admin/tenant-usage/{tid}").status_code == 403
        assert client.get(f"/api/admin/cost-attribution/{tid}").status_code == 403
        assert client.get("/api/admin/billing-reports").status_code == 403
        assert client.get("/api/admin/tenant-quotas").status_code == 403

    def test_quota_writes_stay_system_only(self, client: TestClient, world: dict, metering) -> None:
        _as(client, world["admin_a"])
        body = {
            "tenant_id": str(world["a"].id),
            "metric": "api_calls",
            "limit_value": 1,
            "period": "daily",
        }
        assert client.post("/api/admin/tenant-quotas", json=body).status_code == 403
        quota = client.get("/api/admin/tenant-quotas/self").json()[0]["quota"]
        assert (
            client.patch(
                f"/api/admin/tenant-quotas/{quota['id']}", json={"limit_value": 1}
            ).status_code
            == 403
        )
        assert client.delete(f"/api/admin/tenant-quotas/{quota['id']}").status_code == 403
