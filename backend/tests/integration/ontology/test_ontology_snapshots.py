"""Integration tests for ontology library snapshots."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.admin_ontology.snapshots import (
    router as ontology_snapshots_router,
)
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology import (
    capture_snapshot as _capture_snapshot,
)
from backend.modules.ontology import (
    create_relationship_type as _create_relationship_type,
)
from backend.modules.ontology import (
    create_type_definition as _create_type_definition,
)
from backend.modules.ontology import (
    delete_snapshot,
    deprecate_type_definition,
    get_snapshot,
)
from backend.modules.ontology import (
    list_snapshots as _list_snapshots,
)

pytestmark = pytest.mark.integration


def create_type_definition(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _create_type_definition(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def create_relationship_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _create_relationship_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def capture_snapshot(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _capture_snapshot(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def list_snapshots(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs,
):
    return _list_snapshots(
        session,
        tenant_id=tenant_id,
        project_id=project_id or tenant_id,
        **kwargs,
    )


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(ontology_snapshots_router, prefix="/api")
    from backend.api.auth import get_current_user, require_admin

    def _stub_admin() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[require_admin] = _stub_admin

    # Project-role gated now, so the same stub covers the

    # authenticated-user dependency these routes actually use.

    app.dependency_overrides[get_current_user] = _stub_admin
    return app


class TestCaptureSnapshot:
    def test_captures_full_library_state(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        person = create_type_definition(
            db_session,
            tenant_id=tenant,
            name="person",
            display_name="Person",
            properties=[{"name": "role", "type": "string", "temporal": False}],
        )
        org = create_type_definition(
            db_session, tenant_id=tenant, name="organization", display_name="Org"
        )
        works_at = create_relationship_type(
            db_session,
            tenant_id=tenant,
            name="works_at",
            display_name="Works At",
            from_entity_type="person",
            to_entity_type="organization",
            cardinality="many_to_one",
        )
        db_session.commit()
        del person, org, works_at  # unused after seed
        snap = capture_snapshot(db_session, tenant_id=tenant, label="v1")
        db_session.commit()
        assert snap.entity_type_count == 2
        assert snap.relationship_type_count == 1
        # Snapshot payload contains both types.
        names = {e["name"] for e in snap.snapshot["entity_types"]}
        assert names == {"person", "organization"}
        rel_names = {r["name"] for r in snap.snapshot["relationship_types"]}
        assert rel_names == {"works_at"}

    def test_includes_deprecated_types(self, db_session: Session, project: Project) -> None:
        # Snapshot is the FULL state, not just active. A snapshot
        # taken before a deprecation rollout can be diffed
        # afterward to verify the changes landed.
        tenant = project.id
        retired = create_type_definition(
            db_session, tenant_id=tenant, name="legacy", display_name="L"
        )
        db_session.commit()
        deprecate_type_definition(db_session, retired.id)
        db_session.commit()
        snap = capture_snapshot(db_session, tenant_id=tenant)
        db_session.commit()
        assert snap.entity_type_count == 1
        legacy_entry = snap.snapshot["entity_types"][0]
        assert legacy_entry["name"] == "legacy"
        assert legacy_entry["deprecated_at"] is not None

    def test_empty_library_captures_zero_counts(
        self, db_session: Session, project: Project
    ) -> None:
        # A tenant with no library types still captures
        # successfully with zero counts — a "before any types
        # were defined" baseline.
        tenant = project.id
        snap = capture_snapshot(db_session, tenant_id=tenant, label="empty")
        db_session.commit()
        assert snap.entity_type_count == 0
        assert snap.relationship_type_count == 0
        assert snap.snapshot["entity_types"] == []
        assert snap.snapshot["relationship_types"] == []

    def test_cross_project_isolation(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # Project A's snapshot captures only its types; project B's
        # types don't leak.
        a = project.id
        other_project = Project(id=uuid.uuid4(), name="Other Project", owner_id=admin_user.id)
        db_session.add(other_project)
        db_session.flush()
        b = other_project.id
        create_type_definition(db_session, tenant_id=a, name="a_type", display_name="A")
        create_type_definition(db_session, tenant_id=b, name="b_type", display_name="B")
        db_session.commit()
        snap = capture_snapshot(db_session, tenant_id=a)
        db_session.commit()
        names = {e["name"] for e in snap.snapshot["entity_types"]}
        assert names == {"a_type"}

    def test_same_tenant_project_namespace_isolated(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # Project scope isolates ontology even when tenant scope is the same.
        real = project.id
        other_project = Project(id=uuid.uuid4(), name="Other Project", owner_id=admin_user.id)
        db_session.add(other_project)
        db_session.flush()
        create_type_definition(
            db_session,
            tenant_id=None,
            project_id=other_project.id,
            name="default_thing",
            display_name="D",
        )
        create_type_definition(db_session, tenant_id=real, name="real_thing", display_name="R")
        db_session.commit()
        other_snap = capture_snapshot(
            db_session,
            tenant_id=None,
            project_id=other_project.id,
        )
        real_snap = capture_snapshot(db_session, tenant_id=real)
        db_session.commit()
        other_names = {e["name"] for e in other_snap.snapshot["entity_types"]}
        real_names = {e["name"] for e in real_snap.snapshot["entity_types"]}
        assert other_names == {"default_thing"}
        assert real_names == {"real_thing"}


class TestListAndGet:
    def test_list_orders_newest_first(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        create_type_definition(db_session, tenant_id=tenant, name="t", display_name="T")
        db_session.commit()
        first = capture_snapshot(db_session, tenant_id=tenant, label="first")
        db_session.commit()
        second = capture_snapshot(db_session, tenant_id=tenant, label="second")
        db_session.commit()
        rows = list_snapshots(db_session, tenant_id=tenant)
        assert [r.id for r in rows] == [second.id, first.id]

    def test_list_clamps_limit(self, db_session: Session, project: Project) -> None:
        # The service helper clamps limit to [1, 200]. Pinned via
        # behavior — passing absurd values doesn't crash.
        tenant = project.id
        capture_snapshot(db_session, tenant_id=tenant)
        db_session.commit()
        # Negative clamped to 1.
        rows = list_snapshots(db_session, tenant_id=tenant, limit=-5)
        assert len(rows) == 1
        # Huge value clamped to 200.
        rows = list_snapshots(db_session, tenant_id=tenant, limit=10_000)
        assert len(rows) == 1  # only one snapshot exists

    def test_get_by_id(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        snap = capture_snapshot(db_session, tenant_id=tenant)
        db_session.commit()
        fetched = get_snapshot(db_session, snap.id)
        assert fetched is not None
        assert fetched.id == snap.id

    def test_get_unknown_returns_none(self, db_session: Session, project: Project) -> None:
        assert get_snapshot(db_session, uuid.uuid4()) is None


class TestDelete:
    def test_delete_removes_row(self, db_session: Session, project: Project) -> None:
        tenant = project.id
        snap = capture_snapshot(db_session, tenant_id=tenant)
        db_session.commit()
        deleted = delete_snapshot(db_session, snap.id)
        db_session.commit()
        assert deleted is True
        assert get_snapshot(db_session, snap.id) is None

    def test_delete_unknown_returns_false(self, db_session: Session, project: Project) -> None:
        assert delete_snapshot(db_session, uuid.uuid4()) is False


class TestEndpoint:
    def test_create_201(self, db_session: Session, admin_user: User, project: Project) -> None:
        # Seed a type so the snapshot has something to capture.
        create_type_definition(
            db_session,
            tenant_id=None,
            project_id=project.id,
            name="person",
            display_name="Person",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology-snapshots",
            json={"label": "test-cap", "project_id": str(project.id)},
        )
        assert res.status_code == 201
        body = res.json()
        assert body["label"] == "test-cap"
        assert body["entity_type_count"] == 1
        assert body["snapshot"]["entity_types"][0]["name"] == "person"

    def test_create_no_label_201(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.post(
            "/api/admin/ontology-snapshots",
            json={"project_id": str(project.id)},
        )
        assert res.status_code == 201
        assert res.json()["label"] is None

    def test_list_returns_summaries(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        client.post(
            "/api/admin/ontology-snapshots",
            json={"label": "a", "project_id": str(project.id)},
        )
        client.post(
            "/api/admin/ontology-snapshots",
            json={"label": "b", "project_id": str(project.id)},
        )
        res = client.get(
            "/api/admin/ontology-snapshots",
            params={"project_id": str(project.id)},
        )
        assert res.status_code == 200
        rows = res.json()
        assert len(rows) == 2
        # Summaries don't include the full snapshot payload.
        assert "snapshot" not in rows[0]

    def test_get_returns_full_payload(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        created = client.post(
            "/api/admin/ontology-snapshots",
            json={"label": "v1", "project_id": str(project.id)},
        ).json()
        res = client.get(
            f"/api/admin/ontology-snapshots/{created['id']}",
            params={"project_id": str(project.id)},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["id"] == created["id"]
        assert "snapshot" in body
        assert "entity_types" in body["snapshot"]

    def test_get_unknown_404(self, db_session: Session, admin_user: User, project: Project) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            f"/api/admin/ontology-snapshots/{uuid.uuid4()}",
            params={"project_id": str(project.id)},
        )
        assert res.status_code == 404

    def test_cross_tenant_get_returns_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        # Tenant A's snapshot can't be read by tenant B (no
        # X-Tenant-Id header → NULL contextvar). Anti-enumeration
        # via 404 (not 403).
        tenant_a = project.id
        a_snap = capture_snapshot(db_session, tenant_id=tenant_a, label="a")
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            f"/api/admin/ontology-snapshots/{a_snap.id}",
            params={"project_id": str(project.id)},
        )
        assert res.status_code == 404

    def test_cross_tenant_delete_returns_404(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        tenant_a = project.id
        a_snap = capture_snapshot(db_session, tenant_id=tenant_a)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.delete(
            f"/api/admin/ontology-snapshots/{a_snap.id}",
            params={"project_id": str(project.id)},
        )
        assert res.status_code == 404
        # Snapshot still exists.
        assert get_snapshot(db_session, a_snap.id) is not None

    def test_delete_204(self, db_session: Session, admin_user: User, project: Project) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        created = client.post(
            "/api/admin/ontology-snapshots",
            json={"project_id": str(project.id)},
        ).json()
        res = client.delete(
            f"/api/admin/ontology-snapshots/{created['id']}",
            params={"project_id": str(project.id)},
        )
        assert res.status_code == 204
        # Re-fetch returns 404.
        assert (
            client.get(
                f"/api/admin/ontology-snapshots/{created['id']}",
                params={"project_id": str(project.id)},
            ).status_code
            == 404
        )

    def test_limit_param_validation(
        self, db_session: Session, admin_user: User, project: Project
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        # Pydantic ge=1 / le=200 constraints catch out-of-range
        # at the wire boundary.
        res = client.get(
            "/api/admin/ontology-snapshots",
            params={"limit": 500, "project_id": str(project.id)},
        )
        assert res.status_code == 422
        res = client.get(
            "/api/admin/ontology-snapshots",
            params={"limit": 0, "project_id": str(project.id)},
        )
        assert res.status_code == 422
