"""GraphQL gateway tests.

Covers:
  - me query returns the calling user's identity
  - tenants query: admin sees all, non-admin sees only their home tenant
  - projects query is tenant-scoped for non-admins
  - project(id) on a foreign tenant returns null (not 403)
  - documents(project_id) returns [] for foreign-tenant projects
  - unauthenticated requests fail at the auth layer (401)
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.local import hash_password
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.assets.types import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)

pytestmark = pytest.mark.integration


_PASSWORD = "test-pw-1234"


def _post_gql(client: TestClient, query: str, variables: dict | None = None) -> dict:
    res = client.post(
        "/api/graphql",
        json={"query": query, "variables": variables or {}},
    )
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture
def tenant_a(db_session: Session) -> Tenant:
    t = Tenant(
        id=uuid.uuid4(),
        name="K12 Org A",
        slug=f"k12a-{uuid.uuid4().hex[:6]}",
        status="active",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture
def tenant_b(db_session: Session) -> Tenant:
    t = Tenant(
        id=uuid.uuid4(),
        name="K12 Org B",
        slug=f"k12b-{uuid.uuid4().hex[:6]}",
        status="active",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture
def user_a(db_session: Session, tenant_a: Tenant) -> User:
    u = User(
        id=uuid.uuid4(),
        email=f"alice-{uuid.uuid4().hex[:6]}@k12.test",
        display_name="Alice",
        hashed_password=hash_password(_PASSWORD),
        is_active=True,
        is_admin=False,
        tenant_id=tenant_a.id,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


@pytest.fixture
def viewer_a(db_session: Session, tenant_a: Tenant) -> User:
    u = User(
        id=uuid.uuid4(),
        email=f"viewer-{uuid.uuid4().hex[:6]}@k12.test",
        display_name="Viewer",
        hashed_password=hash_password(_PASSWORD),
        is_active=True,
        is_admin=False,
        tenant_id=tenant_a.id,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


@pytest.fixture
def project_a(db_session: Session, tenant_a: Tenant, user_a: User) -> Project:
    p = Project(
        id=uuid.uuid4(),
        name="Project A",
        description="K12 alpha",
        owner_id=user_a.id,
        tenant_id=tenant_a.id,
    )
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)
    return p


@pytest.fixture
def project_b(db_session: Session, tenant_b: Tenant) -> Project:
    # Project.owner_id is NOT NULL — seed a throwaway user inside
    # tenant_b so the FK + tenant scope are coherent.
    other_user = User(
        id=uuid.uuid4(),
        email=f"bob-{uuid.uuid4().hex[:6]}@k12.test",
        display_name="Bob",
        hashed_password=hash_password(_PASSWORD),
        is_active=True,
        is_admin=False,
        tenant_id=tenant_b.id,
    )
    db_session.add(other_user)
    db_session.commit()
    p = Project(
        id=uuid.uuid4(),
        name="Project B (foreign)",
        description="Lives in tenant B",
        owner_id=other_user.id,
        tenant_id=tenant_b.id,
    )
    db_session.add(p)
    db_session.commit()
    db_session.refresh(p)
    return p


def _client_for(client: TestClient, user: User) -> TestClient:
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(user)
    client.headers.update({"Authorization": f"Bearer {pair.access_token}"})
    return client


class TestUnauth:
    def test_unauthenticated_returns_401(self, client: TestClient) -> None:
        client.headers.pop("Authorization", None)
        res = client.post(
            "/api/graphql",
            json={"query": "{ me { userId email } }"},
        )
        # FastAPI's auth dep returns 401 for missing credentials.
        assert res.status_code == 401


class TestMe:
    def test_me_returns_caller_identity(self, client: TestClient, user_a: User) -> None:
        c = _client_for(client, user_a)
        body = _post_gql(c, "{ me { userId email displayName isAdmin } }")
        assert body["data"]["me"]["email"] == user_a.email
        assert body["data"]["me"]["isAdmin"] is False
        assert body["data"]["me"]["userId"] == str(user_a.id)


class TestTenants:
    def test_non_admin_sees_only_their_tenant(
        self,
        client: TestClient,
        user_a: User,
        tenant_a: Tenant,
        tenant_b: Tenant,
    ) -> None:
        c = _client_for(client, user_a)
        body = _post_gql(c, "{ tenants { id name slug } }")
        ids = {t["id"] for t in body["data"]["tenants"]}
        assert ids == {str(tenant_a.id)}
        # Tenant B is not visible to a non-admin user from A.
        assert str(tenant_b.id) not in ids

    def test_admin_sees_all_tenants(
        self,
        admin_client: TestClient,
        tenant_a: Tenant,
        tenant_b: Tenant,
    ) -> None:
        body = _post_gql(admin_client, "{ tenants { id slug } }")
        ids = {t["id"] for t in body["data"]["tenants"]}
        assert {str(tenant_a.id), str(tenant_b.id)}.issubset(ids)


class TestProjects:
    def test_projects_tenant_scoped_for_non_admin(
        self,
        client: TestClient,
        user_a: User,
        project_a: Project,
        project_b: Project,
    ) -> None:
        c = _client_for(client, user_a)
        body = _post_gql(c, "{ projects { id name } }")
        ids = {p["id"] for p in body["data"]["projects"]}
        assert str(project_a.id) in ids
        # Project B lives in tenant B — must NOT appear.
        assert str(project_b.id) not in ids

    def test_projects_excludes_same_tenant_without_project_membership(
        self,
        client: TestClient,
        viewer_a: User,
        project_a: Project,
    ) -> None:
        c = _client_for(client, viewer_a)
        body = _post_gql(c, "{ projects { id name } }")
        ids = {p["id"] for p in body["data"]["projects"]}
        assert str(project_a.id) not in ids

    def test_project_by_id_cross_tenant_returns_null(
        self,
        client: TestClient,
        user_a: User,
        project_b: Project,
    ) -> None:
        c = _client_for(client, user_a)
        body = _post_gql(
            c,
            "query Q($id: ID!) { project(id: $id) { id name } }",
            variables={"id": str(project_b.id)},
        )
        assert body["data"]["project"] is None

    def test_project_by_id_same_tenant_returns_node(
        self,
        client: TestClient,
        user_a: User,
        project_a: Project,
    ) -> None:
        c = _client_for(client, user_a)
        body = _post_gql(
            c,
            "query Q($id: ID!) { project(id: $id) { id name description } }",
            variables={"id": str(project_a.id)},
        )
        node = body["data"]["project"]
        assert node["id"] == str(project_a.id)
        assert node["name"] == project_a.name

    def test_project_by_id_same_tenant_without_membership_returns_null(
        self,
        client: TestClient,
        viewer_a: User,
        project_a: Project,
    ) -> None:
        c = _client_for(client, viewer_a)
        body = _post_gql(
            c,
            "query Q($id: ID!) { project(id: $id) { id name } }",
            variables={"id": str(project_a.id)},
        )
        assert body["data"]["project"] is None


class TestDocuments:
    def test_documents_same_tenant_without_project_access_returns_empty(
        self,
        client: TestClient,
        db_session: Session,
        viewer_a: User,
        project_a: Project,
    ) -> None:
        doc = Document(
            project_id=project_a.id,
            tenant_id=project_a.tenant_id,
            title="Hidden same-tenant doc",
            source_path="/hidden",
            chunk_count=0,
        )
        db_session.add(doc)
        db_session.commit()

        c = _client_for(client, viewer_a)
        body = _post_gql(
            c,
            "query Q($pid: ID!) { documents(projectId: $pid) { id title } }",
            variables={"pid": str(project_a.id)},
        )
        assert body["data"]["documents"] == []

    def test_documents_for_foreign_tenant_returns_empty(
        self,
        client: TestClient,
        user_a: User,
        project_b: Project,
    ) -> None:
        c = _client_for(client, user_a)
        body = _post_gql(
            c,
            "query Q($pid: ID!) { documents(projectId: $pid) { id } }",
            variables={"pid": str(project_b.id)},
        )
        # Cross-tenant project lookup returns [] — no leak that the
        # project exists in another tenant.
        assert body["data"]["documents"] == []


class TestEntities:
    def test_entities_return_only_readable_records_and_values(
        self,
        client: TestClient,
        db_session: Session,
        viewer_a: User,
        project_a: Project,
    ) -> None:
        add_member(
            db_session,
            project_id=project_a.id,
            user_id=viewer_a.id,
            role="viewer",
        )
        person = Entity(
            id=uuid.uuid4(),
            project_id=project_a.id,
            tenant_id=project_a.tenant_id,
            entity_type="person",
            canonical_name="Student Person",
            aliases=["Student Person"],
            properties={"public_role": "participant", "student_id": "S-123"},
            mention_count=1,
            context_summary="",
        )
        hidden = Entity(
            id=uuid.uuid4(),
            project_id=project_a.id,
            tenant_id=project_a.tenant_id,
            entity_type="person",
            canonical_name="Staff Only Person",
            mention_count=1,
            context_summary="",
        )
        db_session.add_all([person, hidden])
        db_session.commit()
        person_id, hidden_id = person.id, hidden.id
        defined = define_dimension(db_session, project_a, "records", ["registrar"])
        restrict_entity(db_session, defined, hidden.id, "registrar")
        requirement = AccessRequirements(
            frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["registrar"]}))})
        )
        with owner_role(db_session):
            set_rule_properties(
                db_session,
                project_a.id,
                AssetKind.ENTITY,
                person.id,
                uuid.uuid4(),
                {"student_id": requirement},
            )
        db_session.commit()
        query = """
            query Q($pid: ID!) {
              entities(projectId: $pid) {
                id
                canonicalName
                properties
              }
            }
            """

        c = _client_for(client, viewer_a)
        nodes = _post_gql(c, query, variables={"pid": str(project_a.id)})["data"]["entities"]
        assert [node["id"] for node in nodes] == [str(person_id)]
        assert nodes[0]["properties"] == {"public_role": "participant"}

        grant_principal(db_session, defined, AccessPrincipal("user", str(viewer_a.id)), "registrar")
        db_session.commit()
        nodes = _post_gql(c, query, variables={"pid": str(project_a.id)})["data"]["entities"]
        by_id = {node["id"]: node for node in nodes}
        assert set(by_id) == {str(person_id), str(hidden_id)}
        assert by_id[str(person_id)]["properties"] == {
            "public_role": "participant",
            "student_id": "S-123",
        }

    def test_documents_for_unknown_project_returns_empty(
        self, client: TestClient, user_a: User
    ) -> None:
        c = _client_for(client, user_a)
        body = _post_gql(
            c,
            "query Q($pid: ID!) { documents(projectId: $pid) { id } }",
            variables={"pid": str(uuid.uuid4())},
        )
        assert body["data"]["documents"] == []


class TestQueryValidation:
    def test_limit_out_of_range_returns_error(self, client: TestClient, user_a: User) -> None:
        c = _client_for(client, user_a)
        res = c.post(
            "/api/graphql",
            json={"query": "{ projects(limit: 9999) { id } }"},
        )
        body = res.json()
        # Strawberry surfaces the resolver's ValueError as a graphql
        # error in the errors array; data is null.
        assert body.get("errors") is not None
        assert any("limit" in (e.get("message") or "") for e in body["errors"])


# noqa: F401 — exhaust the json import so ruff doesn't flag it
_ = json
