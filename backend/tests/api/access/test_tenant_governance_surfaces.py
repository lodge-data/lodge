"""Tenant confinement of the governance and asset-footprint admin surfaces.

Compliance Flags (FERPA, IRB, export controls, US-person certification),
Security Review, Storage and Asset Health are reachable by a tenant
administrator, so every route body must confine rows to the caller's tenant.
For each surface these tests prove, over HTTP:

- a tenant-A admin gets 404 (or sees nothing) for tenant-B rows,
- a tenant-A admin still fully works on tenant-A rows,
- a system admin keeps the cross-tenant view,
- a holder of exactly the named capability works and a caller without it gets 403.

Every test runs twice. ``policed`` is the production shape (runtime role under
row-level security); ``owner`` bypasses row-level security so the
application-level filters are proved on their own.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

import backend.core.auth.tokens as tokens
from backend.core.auth.local import hash_password
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.audit.destinations import AuditDestination
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tenants.tenants import Tenant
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
    if user is None:
        client.headers.pop("Authorization", None)
    else:
        client.headers["Authorization"] = f"Bearer {tokens.issue_token_pair(user).access_token}"
    return client


def _project(session: Session, tenant: Tenant | None, owner: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        name=f"p-{uuid.uuid4().hex[:8]}",
        owner_id=owner.id,
        tenant_id=tenant.id if tenant is not None else None,
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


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
        TenantRoleGrant(
            tenant_id=user.tenant_id,
            user_id=user.id,
            group_id=None,
            role_id=role.id,
        )
    )
    session.commit()


@pytest.fixture
def world(db_session: Session, two_tenants: tuple[Tenant, Tenant]) -> dict[str, Any]:
    a, b = two_tenants
    admin_a = _user(db_session, a, is_admin=True, label="admin-a")
    admin_b = _user(db_session, b, is_admin=True, label="admin-b")
    world = {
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
    # Detach the fixtures with their loaded attributes: later commits (grants,
    # seeded rows) must not expire them, since tests read their ids freely.
    for row in world.values():
        db_session.refresh(row)
    db_session.expunge_all()
    return world


# ---------------------------------------------------------------------------
# 1. Compliance Flags: per-project and per-user writes
# ---------------------------------------------------------------------------

_IRB_BODY = {
    "protocol_number": "IRB-1",
    "review_type": "Exempt",
    "approval_date": "2024-01-01",
    "expiration_date": "2099-01-01",
    "consent_basis": "WaiverOfConsent",
}


def _compliance_calls(project_id: uuid.UUID, user_id: uuid.UUID) -> list[tuple[str, str, Any]]:
    base = f"/api/admin/projects/{project_id}"
    return [
        ("patch", f"{base}/ferpa", {"ferpa_protected": True}),
        ("get", f"{base}/export-controls", None),
        ("put", f"{base}/export-controls", {"classification": "ITAR"}),
        ("delete", f"{base}/export-controls", None),
        ("get", f"{base}/irb", None),
        ("put", f"{base}/irb", _IRB_BODY),
        ("delete", f"{base}/irb", None),
        ("patch", f"/api/admin/users/{user_id}/us-person-certified", {"us_person_certified": True}),
    ]


def _call(client: TestClient, method: str, url: str, body: Any):
    if body is None:
        return getattr(client, method)(url)
    return getattr(client, method)(url, json=body)


class TestComplianceFlagsTenantIsolation:
    def test_foreign_project_and_user_are_404_on_every_route(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        for method, url, body in _compliance_calls(world["project_b"].id, world["user_b"].id):
            res = _call(client, method, url, body)
            assert res.status_code == 404, (method, url, res.status_code, res.text)

        db_session.expire_all()
        project_b = db_session.get(Project, world["project_b"].id)
        assert project_b is not None
        assert project_b.ferpa_protected is False
        assert project_b.irb_metadata is None
        assert project_b.export_controls is None
        user_b = db_session.get(User, world["user_b"].id)
        assert user_b is not None
        assert user_b.us_person_certified is False

    def test_missing_project_is_indistinguishable_from_foreign(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        for method, url, body in _compliance_calls(uuid.uuid4(), uuid.uuid4()):
            assert _call(client, method, url, body).status_code == 404, (method, url)

    def test_own_project_and_user_still_work(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        base = f"/api/admin/projects/{world['project_a'].id}"
        assert client.patch(f"{base}/ferpa", json={"ferpa_protected": True}).status_code == 200
        assert (
            client.put(f"{base}/export-controls", json={"classification": "EAR"}).status_code == 200
        )
        got = client.get(f"{base}/export-controls")
        assert got.status_code == 200
        assert got.json()["classification"] == "EAR"
        assert client.put(f"{base}/irb", json=_IRB_BODY).status_code == 200
        assert client.get(f"{base}/irb").status_code == 200
        assert client.delete(f"{base}/irb").status_code == 204
        assert client.delete(f"{base}/export-controls").status_code == 204
        res = client.patch(
            f"/api/admin/users/{world['user_a'].id}/us-person-certified",
            json={"us_person_certified": True},
        )
        assert res.status_code == 200, res.text
        db_session.expire_all()
        user_a = db_session.get(User, world["user_a"].id)
        assert user_a is not None
        assert user_a.us_person_certified is True

    def test_deployment_level_project_is_404_for_a_tenant_admin(
        self, client: TestClient, db_session: Session, world: dict[str, Any], rls_mode: str
    ) -> None:
        if rls_mode == "policed":
            pytest.skip("a NULL-tenant project is not insertable under row-level security")
        orphan = _project(db_session, None, world["sysadmin"])
        _as(client, world["admin_a"])
        for method, url, body in _compliance_calls(orphan.id, world["sysadmin"].id):
            assert _call(client, method, url, body).status_code == 404, (method, url)

    def test_system_admin_reaches_every_tenant(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["sysadmin"])
        for project in (world["project_a"], world["project_b"]):
            res = client.patch(
                f"/api/admin/projects/{project.id}/ferpa", json={"ferpa_protected": True}
            )
            assert res.status_code == 200, res.text
        for user in (world["user_a"], world["user_b"]):
            res = client.patch(
                f"/api/admin/users/{user.id}/us-person-certified",
                json={"us_person_certified": True},
            )
            assert res.status_code == 200, res.text

    def test_grant_holder_works_on_own_tenant_and_not_on_others(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _grant(db_session, world["user_a"], ["tenant.governance.manage"])
        _as(client, world["user_a"])
        own = f"/api/admin/projects/{world['project_a'].id}/ferpa"
        assert client.patch(own, json={"ferpa_protected": True}).status_code == 200
        foreign = f"/api/admin/projects/{world['project_b'].id}/ferpa"
        assert client.patch(foreign, json={"ferpa_protected": True}).status_code == 404

    def test_caller_without_the_grant_is_403(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["user_a"])
        res = client.patch(
            f"/api/admin/projects/{world['project_a'].id}/ferpa",
            json={"ferpa_protected": True},
        )
        assert res.status_code == 403


# ---------------------------------------------------------------------------
# 2. Security Review
# ---------------------------------------------------------------------------


def _destination(session: Session, tenant: Tenant | None, name: str) -> AuditDestination:
    row = AuditDestination(
        id=uuid.uuid4(),
        tenant_id=tenant.id if tenant is not None else None,
        name=name,
        url="https://siem.example.com",
        hmac_secret="x" * 32,
        enabled=True,
    )
    session.add(row)
    session.commit()
    return row


def _review_destination_names(body: dict[str, Any]) -> set[str]:
    category = next(c for c in body["categories"] if c["label"] == "audit_destinations")
    return {item["name"] for item in category["items"]}


class TestSecurityReviewTenantIsolation:
    def test_tenant_admin_sees_only_own_tenant(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _destination(db_session, world["a"], "dest-a")
        _destination(db_session, world["b"], "dest-b")
        _as(client, world["admin_a"])
        res = client.get("/api/admin/security-review")
        assert res.status_code == 200, res.text
        assert _review_destination_names(res.json()) == {"dest-a"}
        assert res.json()["tenant_id"] == str(world["a"].id)

    def test_deployment_level_rows_are_hidden_from_a_tenant_admin(
        self, client: TestClient, db_session: Session, world: dict[str, Any], rls_mode: str
    ) -> None:
        if rls_mode == "policed":
            pytest.skip("a NULL-tenant row is not insertable under row-level security")
        _destination(db_session, None, "dest-deployment")
        _destination(db_session, world["a"], "dest-a")
        _as(client, world["admin_a"])
        assert _review_destination_names(client.get("/api/admin/security-review").json()) == {
            "dest-a"
        }
        _as(client, world["sysadmin"])
        names = _review_destination_names(client.get("/api/admin/security-review").json())
        assert {"dest-deployment", "dest-a"} <= names

    def test_system_admin_sees_every_tenant(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _destination(db_session, world["a"], "dest-a")
        _destination(db_session, world["b"], "dest-b")
        _as(client, world["sysadmin"])
        res = client.get("/api/admin/security-review")
        assert res.status_code == 200
        assert {"dest-a", "dest-b"} <= _review_destination_names(res.json())
        assert res.json()["tenant_id"] is None

    def test_grant_holder_works_and_ungranted_caller_is_403(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        _destination(db_session, world["a"], "dest-a")
        _destination(db_session, world["b"], "dest-b")
        _as(client, world["user_a"])
        assert client.get("/api/admin/security-review").status_code == 403
        _grant(db_session, world["user_a"], ["tenant.governance.manage"])
        res = client.get("/api/admin/security-review")
        assert res.status_code == 200, res.text
        assert _review_destination_names(res.json()) == {"dest-a"}


# ---------------------------------------------------------------------------
# 3. Storage
# ---------------------------------------------------------------------------


def _table(session: Session, project: Project, rows: int) -> DataTable:
    row = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"t-{uuid.uuid4().hex[:6]}",
        pg_table_name=f"t_{uuid.uuid4().hex[:10]}",
        columns=[],
        row_count=rows,
    )
    session.add(row)
    session.commit()
    return row


def _doc(session: Session, project: Project, chunks: int) -> Document:
    row = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=f"d-{uuid.uuid4().hex[:6]}",
        source_path=f"/seed/{uuid.uuid4().hex[:6]}",
        chunk_count=chunks,
    )
    session.add(row)
    session.commit()
    return row


class TestStorageTenantIsolation:
    def _seed(self, session: Session, world: dict[str, Any]) -> None:
        _table(session, world["project_a"], 11)
        _doc(session, world["project_a"], 3)
        _table(session, world["project_b"], 700)
        _doc(session, world["project_b"], 90)

    def test_tenant_admin_sees_only_own_projects_and_no_deployment_fields(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        self._seed(db_session, world)
        _as(client, world["admin_a"])
        res = client.get("/api/admin/storage-footprint")
        assert res.status_code == 200, res.text
        body = res.json()
        assert {r["project_id"] for r in body["rows"]} == {str(world["project_a"].id)}
        row = body["rows"][0]
        assert (row["datatable_rows"], row["document_chunks"]) == (11, 3)
        assert body["object_storage_backend"] is None
        assert body["object_storage_encryption_configured"] is None

    def test_system_admin_sees_every_project_and_deployment_fields(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        self._seed(db_session, world)
        _as(client, world["sysadmin"])
        body = client.get("/api/admin/storage-footprint").json()
        ids = {r["project_id"] for r in body["rows"]}
        assert {str(world["project_a"].id), str(world["project_b"].id)} <= ids
        assert isinstance(body["object_storage_backend"], str)
        assert isinstance(body["object_storage_encryption_configured"], bool)

    def test_grant_holder_works_and_ungranted_caller_is_403(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        self._seed(db_session, world)
        _as(client, world["user_a"])
        assert client.get("/api/admin/storage-footprint").status_code == 403
        _grant(db_session, world["user_a"], ["tenant.asset.manage"])
        body = client.get("/api/admin/storage-footprint").json()
        assert {r["project_id"] for r in body["rows"]} == {str(world["project_a"].id)}
        assert body["object_storage_backend"] is None


# ---------------------------------------------------------------------------
# 4. Asset Health
# ---------------------------------------------------------------------------


class TestAssetHealthTenantIsolation:
    def _seed(self, session: Session, world: dict[str, Any]) -> None:
        _doc(session, world["project_a"], 1)
        _doc(session, world["project_b"], 1)

    def test_tenant_admin_sees_only_own_tenant_in_summary_and_exceptions(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        self._seed(db_session, world)
        _as(client, world["admin_a"])
        summary = client.get("/api/admin/asset-health")
        assert summary.status_code == 200, summary.text
        project_ids = {r["project_id"] for r in summary.json()["rows"]}
        assert project_ids == {str(world["project_a"].id)}
        exceptions = client.get("/api/admin/asset-health/exceptions")
        assert exceptions.status_code == 200, exceptions.text
        assert {r["project_id"] for r in exceptions.json()["rows"]} == {str(world["project_a"].id)}

    def test_deployment_level_assets_are_hidden_from_a_tenant_admin(
        self, client: TestClient, db_session: Session, world: dict[str, Any], rls_mode: str
    ) -> None:
        if rls_mode == "policed":
            pytest.skip("a NULL-tenant asset is not insertable under row-level security")
        orphan_project = _project(db_session, None, world["sysadmin"])
        _doc(db_session, orphan_project, 1)
        self._seed(db_session, world)
        _as(client, world["admin_a"])
        ids = {r["project_id"] for r in client.get("/api/admin/asset-health").json()["rows"]}
        assert ids == {str(world["project_a"].id)}
        _as(client, world["sysadmin"])
        ids = {r["project_id"] for r in client.get("/api/admin/asset-health").json()["rows"]}
        assert {str(orphan_project.id), str(world["project_a"].id)} <= ids

    def test_system_admin_sees_every_tenant(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        self._seed(db_session, world)
        _as(client, world["sysadmin"])
        ids = {r["project_id"] for r in client.get("/api/admin/asset-health").json()["rows"]}
        assert {str(world["project_a"].id), str(world["project_b"].id)} <= ids

    def test_compute_run_routes_stay_system_admin_only(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        _as(client, world["admin_a"])
        assert client.get("/api/admin/asset-health/compute-runs/latest").status_code == 403
        assert client.post("/api/admin/asset-health/compute-runs").status_code == 403
        assert (
            client.post(f"/api/admin/asset-health/compute-runs/{uuid.uuid4()}/cancel").status_code
            == 403
        )

    def test_grant_holder_works_and_ungranted_caller_is_403(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        self._seed(db_session, world)
        _as(client, world["user_a"])
        assert client.get("/api/admin/asset-health").status_code == 403
        assert client.get("/api/admin/asset-health/exceptions").status_code == 403
        _grant(db_session, world["user_a"], ["tenant.asset.manage"])
        ids = {r["project_id"] for r in client.get("/api/admin/asset-health").json()["rows"]}
        assert ids == {str(world["project_a"].id)}


# ---------------------------------------------------------------------------
# De-identify: the source document must be in the caller's tenant
# ---------------------------------------------------------------------------


def _deidentified_copies(session: Session, source: Document) -> int:
    session.expire_all()
    return len(
        session.exec(
            select(Document).where(Document.title == f"[deidentified] {source.title}")
        ).all()
    )


class TestDeidentifyTenantIsolation:
    def test_foreign_document_is_404_and_not_copied(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        foreign = _doc(db_session, world["project_b"], 1)
        _as(client, world["admin_a"])

        res = client.post(f"/api/admin/documents/{foreign.id}/deidentify")

        assert res.status_code == 404, res.text
        assert res.json()["detail"] == "Document not found"
        assert _deidentified_copies(db_session, foreign) == 0

    def test_own_document_and_system_admin_still_work(
        self, client: TestClient, db_session: Session, world: dict[str, Any]
    ) -> None:
        own = _doc(db_session, world["project_a"], 1)
        foreign = _doc(db_session, world["project_b"], 1)

        assert _as(client, world["admin_a"]).post(
            f"/api/admin/documents/{own.id}/deidentify"
        ).status_code in (200, 201)
        assert _as(client, world["sysadmin"]).post(
            f"/api/admin/documents/{foreign.id}/deidentify"
        ).status_code in (200, 201)


# ---------------------------------------------------------------------------
# Incident bundles: exact tenant scope, fail closed without one
# ---------------------------------------------------------------------------

_BUNDLE = {"started_at": "2026-01-01T00:00:00+00:00", "ended_at": "2026-01-02T00:00:00+00:00"}


class TestIncidentBundleTenantScope:
    def test_tenant_admin_bundle_is_their_tenant_only(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        res = _as(client, world["admin_a"]).post("/api/admin/incident-bundles", json=_BUNDLE)

        assert res.status_code == 201, res.text
        assert res.json()["tenant_scope"] == str(world["a"].id)

    def test_system_admin_bundle_spans_tenants(
        self, client: TestClient, world: dict[str, Any]
    ) -> None:
        res = _as(client, world["sysadmin"]).post("/api/admin/incident-bundles", json=_BUNDLE)

        assert res.status_code == 201, res.text
        assert res.json()["tenant_scope"] is None

    def test_grant_holder_without_a_tenant_is_refused_not_given_every_tenant(
        self, client: TestClient, db_session: Session, world: dict[str, Any], rls_mode: str
    ) -> None:
        if rls_mode == "policed":
            pytest.skip("a NULL-tenant grant is not insertable under row-level security")
        holder = _user(db_session, None, is_admin=False, label="no-tenant")
        _grant(db_session, holder, ["tenant.governance.manage"])

        res = _as(client, holder).post("/api/admin/incident-bundles", json=_BUNDLE)

        assert res.status_code == 403, res.text
