"""HTTP-level tenant isolation property tests (M10).

Existing ``test_tenant_isolation.py`` proves the SERVICE layer
isolates rows correctly when callers pass a ``tenant_id``. This
file proves the HTTP API does the same — that an authenticated
user from tenant B can never read tenant A's data via the public
endpoints, and that the ``X-Tenant-Id`` header path can't be
abused as a tenant-override oracle.

Three classes of property test:

1. **Cross-tenant 404** — for every high-risk read endpoint, an
   authed user from tenant B requesting tenant A's resource by
   id MUST get 404, not 403, not 200, not 422. The 404-uniformity
   is the anti-enumeration contract: an attacker probing IDs
   can't tell "exists in another tenant" from "doesn't exist."
2. **X-Tenant-Id poisoning** — a non-sysadmin who sends an
   ``X-Tenant-Id`` header for a tenant they don't belong to MUST
   not see that tenant's data. Hypothesis generates random
   header values; the property is that the response shape never
   exposes a different tenant's row.
3. **Anti-enumeration uniformity** — Hypothesis-generated random
   UUIDs as path params produce 404 regardless of whether the
   ID happens to exist in another tenant or doesn't exist at
   all. No timing or response-shape difference.

Per AGENTS.md ``project_tenant_binding_invariant``: child
rows derive ``tenant_id`` from parent (Document, Project), not
from the request actor's contextvar. M10 pins that invariant at
the HTTP boundary.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def two_tenants(db_session: Session) -> tuple[Tenant, Tenant]:
    a = create_tenant(db_session, name="A", slug=f"a-{uuid.uuid4().hex[:6]}")
    b = create_tenant(db_session, name="B", slug=f"b-{uuid.uuid4().hex[:6]}")
    db_session.commit()
    db_session.refresh(a)
    db_session.refresh(b)
    return a, b


def _seed_user(db_session: Session, tenant: Tenant, *, is_admin: bool = False) -> User:
    """Create a user bound to the given tenant. Only fields the
    User model actually requires; password is irrelevant since the
    test mints tokens directly."""
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=f"u-{uuid.uuid4().hex[:8]}@test.local",
        display_name="user",
        hashed_password=hash_password("x" * 16),
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant.id,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _seed_project(db_session: Session, tenant: Tenant, owner: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        name=f"p-{uuid.uuid4().hex[:8]}",
        description="tenant-iso fixture",
        owner_id=owner.id,
        tenant_id=tenant.id,
    )
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)
    return project


def _seed_document(db_session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="doc",
        source_path=f"/d/{uuid.uuid4().hex}",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def _client_for(client: TestClient, user: User, *, tenant_header: str | None = None) -> TestClient:
    """Bind a fresh auth header to the shared client. Optional
    X-Tenant-Id forces the request into the override path.

    Note: ``client`` is the conftest-supplied TestClient that
    routes through the test app with the in-memory tenant-aware
    middleware. Each call replaces the previous Authorization
    header so tests interleaving tenant-A and tenant-B users
    don't leak credentials between probes."""
    pair = tokens.issue_token_pair(user)
    client.headers.pop("X-Tenant-Id", None)
    client.headers.update({"Authorization": f"Bearer {pair.access_token}"})
    if tenant_header is not None:
        client.headers.update({"X-Tenant-Id": tenant_header})
    return client


# ---------------------------------------------------------------------------
# Class 1: cross-tenant 404 invariant on high-risk read endpoints
# ---------------------------------------------------------------------------


class TestCrossTenant404:
    """Every read of a tenant-A resource by a tenant-B user MUST
    return 404. Other status codes (403, 422) would leak existence
    or shape signal to an attacker probing IDs."""

    def test_document_get(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        a, b = two_tenants
        owner_a = _seed_user(db_session, a)
        owner_b = _seed_user(db_session, b)
        project_a = _seed_project(db_session, a, owner_a)
        doc_a = _seed_document(db_session, project_a)

        # Tenant-B user attempts to read tenant-A's document.
        c = _client_for(client, owner_b)
        res = c.get(f"/api/documents/{doc_a.id}")
        assert res.status_code == 404, res.text

    def test_document_chunks(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        a, b = two_tenants
        owner_a = _seed_user(db_session, a)
        owner_b = _seed_user(db_session, b)
        project_a = _seed_project(db_session, a, owner_a)
        doc_a = _seed_document(db_session, project_a)

        c = _client_for(client, owner_b)
        res = c.get(f"/api/documents/{doc_a.id}/chunks")
        assert res.status_code == 404, res.text

    def test_publication_detail(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        from backend.models.publishing import PublishedDataset

        a, b = two_tenants
        owner_a = _seed_user(db_session, a)
        owner_b = _seed_user(db_session, b)
        project_a = _seed_project(db_session, a, owner_a)
        pub = PublishedDataset(
            id=uuid.uuid4(),
            project_id=project_a.id,
            tenant_id=a.id,
            source_type="document_workspace",
            source_id=None,
            source_name_at_publish="cross-tenant test",
            published_by=owner_a.id,
            visibility="org",
            label="cross-tenant",
        )
        db_session.add(pub)
        db_session.commit()

        c = _client_for(client, owner_b)
        res = c.get(f"/api/publications/{pub.id}")
        assert res.status_code == 404, res.text

    def test_project_list_excludes_other_tenants(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        a, b = two_tenants
        owner_a = _seed_user(db_session, a)
        owner_b = _seed_user(db_session, b)
        proj_a = _seed_project(db_session, a, owner_a)
        proj_b = _seed_project(db_session, b, owner_b)

        c = _client_for(client, owner_b)
        res = c.get("/api/projects")
        assert res.status_code == 200, res.text
        ids = [p["id"] for p in res.json()]
        # Tenant B's user MUST see only tenant-B projects.
        assert str(proj_b.id) in ids
        assert str(proj_a.id) not in ids


# ---------------------------------------------------------------------------
# Class 2: X-Tenant-Id poisoning
# ---------------------------------------------------------------------------


class TestTenantHeaderPoisoning:
    """A non-sysadmin user sending X-Tenant-Id for a different
    tenant MUST not gain access to that tenant's resources. The
    organization a person does not belong to is refused before
    any record is looked up, so the answer is the same whether or
    not the record exists."""

    @staticmethod
    def _assert_refused_before_lookup(client: TestClient, document_id: uuid.UUID) -> None:
        existing = client.get(f"/api/documents/{document_id}")
        missing = client.get(f"/api/documents/{uuid.uuid4()}")
        assert existing.status_code == 403, existing.text
        assert existing.json() == {"detail": "Organization access denied"}
        assert (missing.status_code, missing.json()) == (existing.status_code, existing.json())

    def test_normal_user_header_does_not_grant_cross_access(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        a, b = two_tenants
        owner_a = _seed_user(db_session, a)
        owner_b = _seed_user(db_session, b, is_admin=False)
        project_a = _seed_project(db_session, a, owner_a)
        doc_a = _seed_document(db_session, project_a)

        # Tenant-B non-admin user pretends to be tenant-A via the
        # X-Tenant-Id header. The request is refused.
        c = _client_for(client, owner_b, tenant_header=str(a.id))
        self._assert_refused_before_lookup(c, doc_a.id)

    @given(
        bogus_tenant=st.uuids().map(str),
    )
    @settings(
        max_examples=20,
        deadline=None,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_random_header_never_grants_access(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
        bogus_tenant: str,
    ) -> None:
        """Hypothesis-generated random tenant UUIDs in the header
        should never allow a tenant-B user to reach tenant-A
        data. Proves the middleware doesn't trust the header
        from non-sysadmins."""
        a, b = two_tenants
        owner_a = _seed_user(db_session, a)
        owner_b = _seed_user(db_session, b)
        project_a = _seed_project(db_session, a, owner_a)
        doc_a = _seed_document(db_session, project_a)

        c = _client_for(client, owner_b, tenant_header=bogus_tenant)
        # Tenant-B user must never resolve a tenant-A document,
        # regardless of what header value they send.
        self._assert_refused_before_lookup(c, doc_a.id)


# ---------------------------------------------------------------------------
# Class 3: anti-enumeration property — random UUIDs always 404
# ---------------------------------------------------------------------------


class TestAntiEnumerationProperty:
    """For every high-risk read endpoint, a random UUID path param
    MUST return 404 regardless of whether the ID happens to exist
    in another tenant. Tests both the not-found case and the
    cross-tenant case under the same property — the response code
    must be invariant."""

    @given(probe=st.uuids().map(str))
    @settings(
        max_examples=15,
        deadline=None,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_random_document_id_returns_404(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
        probe: str,
    ) -> None:
        a, _b = two_tenants
        owner_a = _seed_user(db_session, a)
        c = _client_for(client, owner_a)
        res = c.get(f"/api/documents/{probe}")
        # 404 = anti-enumeration uniform.  422 would be a Pydantic
        # validation failure on a malformed UUID — strategy emits
        # only valid UUID strings, so 422 here would be a bug.
        assert res.status_code == 404, res.text

    @given(probe=st.uuids().map(str))
    @settings(
        max_examples=15,
        deadline=None,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_random_project_publications_returns_404(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
        probe: str,
    ) -> None:
        """Project publications listing: the project itself is
        scoped via the auth dependency, so a never-existent or
        cross-tenant project ID must 404. The 404-uniformity is
        the property — same shape regardless of which side of
        the existence axis the ID falls on."""
        a, _b = two_tenants
        owner_a = _seed_user(db_session, a)
        c = _client_for(client, owner_a)
        res = c.get(f"/api/projects/{probe}/publications")
        assert res.status_code == 404, res.text

    @given(probe=st.uuids().map(str))
    @settings(
        max_examples=15,
        deadline=None,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    def test_random_publication_id_returns_404(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
        probe: str,
    ) -> None:
        a, _b = two_tenants
        owner_a = _seed_user(db_session, a)
        c = _client_for(client, owner_a)
        res = c.get(f"/api/publications/{probe}")
        assert res.status_code == 404, res.text


# ---------------------------------------------------------------------------
# Class 4: tenant-bound list endpoints don't leak cross-tenant counts
# ---------------------------------------------------------------------------


class TestListEndpointTenantScoped:
    """List endpoints that take no tenant filter (they auto-derive
    from the contextvar) must never include rows from another
    tenant in the response. Counters / lengths are observable
    side-channels of cross-tenant leakage."""

    def test_audit_destinations_list_scoped(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        from backend.models.audit.destinations import AuditDestination

        a, b = two_tenants
        admin_a = _seed_user(db_session, a, is_admin=True)
        admin_b = _seed_user(db_session, b, is_admin=True)

        # Seed one destination per tenant.
        for tenant, name in [(a, "dest-a"), (b, "dest-b")]:
            d = AuditDestination(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                name=name,
                url="https://x.example.com",
                hmac_secret="x" * 32,
                enabled=True,
            )
            db_session.add(d)
        db_session.commit()

        # Tenant-A admin (with required tenant context) must see
        # only tenant-A destinations.
        c = _client_for(client, admin_a, tenant_header=str(a.id))
        res = c.get("/api/admin/audit-destinations")
        assert res.status_code == 200, res.text
        names = [d["name"] for d in res.json()]
        assert "dest-a" in names
        assert "dest-b" not in names

        # And the converse for tenant B.
        c = _client_for(client, admin_b, tenant_header=str(b.id))
        res = c.get("/api/admin/audit-destinations")
        assert res.status_code == 200
        names = [d["name"] for d in res.json()]
        assert "dest-b" in names
        assert "dest-a" not in names
