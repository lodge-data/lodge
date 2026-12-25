"""A project-scoped API key reaches exactly its allowlisted projects.

The allowlist lives on the key, not on the user, so the interesting
cases are the ones where the *user* would be allowed and the *key* is
what says no — an admin's narrow key, and project listing.
"""

import json
import uuid
from pathlib import Path

import pytest
from sqlmodel import Session

from backend.api.auth.api_key_principal import _key_project_ids
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import (
    get_project_for_owner_access,
    visible_project_ids,
)
from backend.core.authz.builtin_roles import strongest_builtin_role_within
from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.users import User
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit

_PUBLIC_OPERATIONS = [
    (row["method"].upper(), row["path"], row["scopes"])
    for row in json.loads(
        (Path(__file__).resolve().parents[3] / "api" / "public_api_manifest.json").read_text()
    )["operations"]
]
_PUBLIC_MUTATIONS = [
    (method, path, scopes)
    for method, path, scopes in _PUBLIC_OPERATIONS
    if method not in {"GET", "HEAD", "OPTIONS"}
]


def _builtin_role(session, project_id, user, **kwargs):
    """The strongest built-in role the caller's resolved grant amounts to."""
    authz = resolve_project_authz(session, project_id, user, **kwargs)
    return None if authz is None else strongest_builtin_role_within(authz.capabilities)


def _user(session: Session, *, is_admin: bool = False) -> User:
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=f"scope-{uuid.uuid4().hex[:8]}@example.com",
        display_name="scope test",
        hashed_password=hash_password("pw"),
        is_admin=is_admin,
        is_active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _project(session: Session, owner: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        name=f"scope-{uuid.uuid4().hex[:8]}",
        owner_id=owner.id,
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


def _auth(user: User, granted: list[uuid.UUID] | None) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name or user.email,
        is_admin=user.is_admin,
        granted_project_ids=granted,
    )


class TestEffectiveRole:
    def test_unscoped_key_keeps_owner_access(self, db_session: Session) -> None:
        owner = _user(db_session)
        project = _project(db_session, owner)
        assert _builtin_role(db_session, project.id, _auth(owner, None)) == "admin"

    def test_allowlisted_project_still_reachable(self, db_session: Session) -> None:
        owner = _user(db_session)
        project = _project(db_session, owner)
        auth = _auth(owner, [project.id])
        assert _builtin_role(db_session, project.id, auth) == "admin"

    def test_project_outside_allowlist_is_denied(self, db_session: Session) -> None:
        owner = _user(db_session)
        allowed = _project(db_session, owner)
        other = _project(db_session, owner)
        auth = _auth(owner, [allowed.id])
        # Owner of both, but the key only carries one.
        assert _builtin_role(db_session, other.id, auth) is None

    def test_admin_does_not_widen_a_scoped_key(self, db_session: Session) -> None:
        """The narrower grant wins.

        An admin issuing a read-only key for one project must not have
        that key admit every project just because the user row behind
        it is an admin.
        """
        admin = _user(db_session, is_admin=True)
        allowed = _project(db_session, admin)
        other = _project(db_session, admin)
        auth = _auth(admin, [allowed.id])
        assert _builtin_role(db_session, allowed.id, auth) == "admin"
        assert _builtin_role(db_session, other.id, auth) is None

    def test_empty_allowlist_reaches_nothing(self, db_session: Session) -> None:
        """``[]`` is the frozen-key posture and is distinct from NULL."""
        owner = _user(db_session)
        project = _project(db_session, owner)
        assert _builtin_role(db_session, project.id, _auth(owner, [])) is None


class TestOwnerAccessPath:
    def test_owner_access_honours_the_allowlist(self, db_session: Session) -> None:
        owner = _user(db_session)
        allowed = _project(db_session, owner)
        other = _project(db_session, owner)
        auth = _auth(owner, [allowed.id])
        assert get_project_for_owner_access(db_session, allowed.id, auth) is not None
        assert get_project_for_owner_access(db_session, other.id, auth) is None


class TestVisibleProjects:
    def test_listing_narrows_to_the_allowlist(self, db_session: Session) -> None:
        owner = _user(db_session)
        allowed = _project(db_session, owner)
        other = _project(db_session, owner)
        visible = visible_project_ids(db_session, _auth(owner, [allowed.id]))
        assert allowed.id in visible
        assert other.id not in visible

    def test_admin_listing_narrows_too(self, db_session: Session) -> None:
        admin = _user(db_session, is_admin=True)
        allowed = _project(db_session, admin)
        other = _project(db_session, admin)
        visible = visible_project_ids(db_session, _auth(admin, [allowed.id]))
        assert visible == {allowed.id}
        assert other.id not in visible

    def test_unscoped_listing_is_unchanged(self, db_session: Session) -> None:
        owner = _user(db_session)
        first = _project(db_session, owner)
        second = _project(db_session, owner)
        visible = visible_project_ids(db_session, _auth(owner, None))
        assert {first.id, second.id} <= visible


class TestIssuanceAndRotationCarryTheAllowlist:
    """The grant has to survive issuance and rotation.

    Rotation is the dangerous one: dropping ``project_ids`` there hands
    back a *broader* credential than the one that leaked, turning routine
    credential hygiene into privilege escalation.
    """

    def test_issue_persists_the_allowlist(self, db_session: Session) -> None:
        from backend.models.access.api_keys import ApiKey
        from backend.modules.api_keys import issue_api_key

        owner = _user(db_session)
        project = _project(db_session, owner)
        issued = issue_api_key(
            db_session,
            name="scoped",
            created_by=owner.id,
            user_id=owner.id,
            scopes=["read:entities"],
            project_ids=[project.id],
        )
        db_session.commit()
        row = db_session.get(ApiKey, issued.id)
        assert row is not None
        assert [uuid.UUID(str(p)) for p in row.project_ids or []] == [project.id]
        assert row.scopes == ["read:entities"]

    def test_issue_defaults_to_unrestricted(self, db_session: Session) -> None:
        from backend.models.access.api_keys import ApiKey
        from backend.modules.api_keys import issue_api_key

        owner = _user(db_session)
        issued = issue_api_key(db_session, name="wide", created_by=owner.id, user_id=owner.id)
        db_session.commit()
        row = db_session.get(ApiKey, issued.id)
        assert row is not None and row.project_ids is None

    def test_rotation_does_not_widen_a_scoped_key(self, db_session: Session) -> None:
        from backend.models.access.api_keys import ApiKey
        from backend.modules.api_keys import issue_api_key, rotate_api_key

        owner = _user(db_session)
        project = _project(db_session, owner)
        issued = issue_api_key(
            db_session,
            name="scoped",
            created_by=owner.id,
            user_id=owner.id,
            project_ids=[project.id],
        )
        db_session.commit()
        successor = rotate_api_key(db_session, key_id=issued.id, actor_id=owner.id)
        db_session.commit()
        row = db_session.get(ApiKey, successor.id)
        assert row is not None
        assert row.project_ids is not None, "rotation widened a scoped key"
        assert [uuid.UUID(str(p)) for p in row.project_ids] == [project.id]


class TestScopedKeyMutationBoundary:
    @staticmethod
    def _request(method: str, path: str = "/api/unknown"):
        return type("R", (), {"method": method, "url": type("U", (), {"path": path})()})()

    @pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS", "get"])
    def test_unreviewed_reads_are_denied(self, method: str) -> None:
        from backend.api.auth.api_key_access import enforce_api_key_operation_boundary

        user = AuthUser(
            user_id=str(uuid.uuid4()),
            email="k@example.com",
            display_name="k",
            granted_project_ids=[uuid.uuid4()],
        )
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as error:
            enforce_api_key_operation_boundary(user, self._request(method))
        assert error.value.status_code == 403

    @pytest.mark.parametrize("method", ["POST", "PATCH", "PUT", "DELETE"])
    def test_unlisted_writes_are_rejected(self, method: str) -> None:
        from fastapi import HTTPException

        from backend.api.auth.api_key_access import enforce_api_key_operation_boundary

        user = AuthUser(
            user_id=str(uuid.uuid4()),
            email="k@example.com",
            display_name="k",
            granted_project_ids=[uuid.uuid4()],
        )
        with pytest.raises(HTTPException) as excinfo:
            enforce_api_key_operation_boundary(user, self._request(method))
        assert excinfo.value.status_code == 403

    @pytest.mark.parametrize(
        "path",
        [
            "/api/ontology/dependencies",
            "/api/ontology/entities/page",
            "/api/ontology/entities/batch",
            "/api/ontology/entities/relationships/batch",
            "/api/ontology/relationships/traverse",
            "/api/ontology/entities/timeseries-snapshot/batch",
        ],
    )
    def test_sdk_batch_reads_are_admitted(self, path: str) -> None:
        from backend.api.auth.api_key_access import enforce_api_key_operation_boundary

        user = AuthUser(
            user_id=str(uuid.uuid4()),
            email="k@example.com",
            display_name="k",
            granted_scopes=["read:entities"],
            granted_project_ids=[uuid.uuid4()],
        )
        request = type(
            "R",
            (),
            {"method": "POST", "url": type("U", (), {"path": path})()},
        )()
        enforce_api_key_operation_boundary(user, request)

    def test_unlisted_post_is_rejected_even_for_ontology(self) -> None:
        from fastapi import HTTPException

        from backend.api.auth.api_key_access import enforce_api_key_operation_boundary

        user = AuthUser(
            user_id=str(uuid.uuid4()),
            email="k@example.com",
            display_name="k",
            granted_project_ids=[uuid.uuid4()],
        )
        request = type(
            "R",
            (),
            {
                "method": "POST",
                "url": type("U", (), {"path": "/api/ontology/entities/merge"})(),
            },
        )()
        with pytest.raises(HTTPException) as excinfo:
            enforce_api_key_operation_boundary(user, request)
        assert excinfo.value.status_code == 403

    def test_unscoped_key_cannot_use_unreviewed_operations(self) -> None:
        """Tenant-wide keys also require an explicitly reviewed operation."""
        from backend.api.auth.api_key_access import enforce_api_key_operation_boundary

        user = AuthUser(
            user_id=str(uuid.uuid4()),
            email="k@example.com",
            display_name="k",
            granted_project_ids=None,
        )
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as error:
            enforce_api_key_operation_boundary(user, self._request("POST"))
        assert error.value.status_code == 403

    @pytest.mark.parametrize(
        ("method", "path", "scopes"),
        [
            ("POST", "/api/admin/pipelines/branches", ["write:branches"]),
            (
                "PATCH",
                "/api/admin/pipelines/branches/00000000-0000-4000-8000-000000000001/changes/00000000-0000-4000-8000-000000000002",
                ["write:branches"],
            ),
            (
                "POST",
                "/api/projects/00000000-0000-4000-8000-000000000001/files/upload",
                ["write:documents"],
            ),
            ("POST", "/api/ontology/entities", ["write:entities"]),
            ("POST", "/api/ontology/operation-runs", ["write:entities"]),
            (
                "POST",
                "/api/ontology/operation-runs/00000000-0000-4000-8000-000000000001/execute",
                ["write:entities"],
            ),
            (
                "POST",
                "/api/admin/entity-resolution-runs",
                ["read:resolution", "write:resolution"],
            ),
            (
                "PATCH",
                "/api/app-workspaces/00000000-0000-4000-8000-000000000001",
                ["read:apps", "write:apps"],
            ),
        ],
    )
    def test_allowlisted_write_requires_its_scopes(
        self, method: str, path: str, scopes: list[str]
    ) -> None:
        from fastapi import HTTPException

        from backend.api.auth.api_key_access import enforce_api_key_operation_boundary

        denied = AuthUser(
            user_id=str(uuid.uuid4()),
            email="k@example.com",
            display_name="k",
            granted_project_ids=[uuid.uuid4()],
            granted_scopes=[],
        )
        with pytest.raises(HTTPException) as excinfo:
            enforce_api_key_operation_boundary(denied, self._request(method, path))
        assert excinfo.value.detail == f"API key is missing required scopes: {scopes}."

        admitted = denied.model_copy(update={"granted_scopes": scopes})
        enforce_api_key_operation_boundary(admitted, self._request(method, path))

    @pytest.mark.parametrize(("method", "path", "scopes"), _PUBLIC_OPERATIONS)
    def test_every_published_operation_enforces_declared_scopes(
        self, method: str, path: str, scopes: list[str]
    ) -> None:
        from fastapi import HTTPException

        from backend.api.auth.api_key_access import enforce_api_key_operation_boundary

        user = AuthUser(
            user_id=str(uuid.uuid4()),
            email="k@example.com",
            display_name="k",
            granted_project_ids=None,
            granted_scopes=[],
        )
        request = self._request(method, path)
        if scopes:
            with pytest.raises(HTTPException) as excinfo:
                enforce_api_key_operation_boundary(user, request)
            assert excinfo.value.status_code == 403
        else:
            enforce_api_key_operation_boundary(user, request)

    @pytest.mark.parametrize(("method", "path", "scopes"), _PUBLIC_MUTATIONS)
    def test_every_published_mutation_is_reachable_with_declared_scopes(
        self, method: str, path: str, scopes: list[str]
    ) -> None:
        from backend.api.auth.api_key_access import enforce_api_key_operation_boundary

        user = AuthUser(
            user_id=str(uuid.uuid4()),
            email="k@example.com",
            display_name="k",
            granted_project_ids=[uuid.uuid4()],
            granted_scopes=scopes,
        )
        enforce_api_key_operation_boundary(user, self._request(method, path))


class TestKeyProjectIdCoercion:
    """JSONB round-trips as strings; the allowlist compares against UUIDs."""

    def test_none_stays_unrestricted(self) -> None:
        assert _key_project_ids(type("K", (), {"project_ids": None})()) is None

    def test_strings_become_uuids(self) -> None:
        ident = uuid.uuid4()
        row = type("K", (), {"project_ids": [str(ident)]})()
        assert _key_project_ids(row) == [ident]

    def test_malformed_entries_are_dropped_not_raised(self) -> None:
        """A corrupt row must narrow the key, never widen it or 500."""
        ident = uuid.uuid4()
        row = type("K", (), {"project_ids": [str(ident), "not-a-uuid", None]})()
        assert _key_project_ids(row) == [ident]

    def test_empty_list_is_preserved(self) -> None:
        row = type("K", (), {"project_ids": []})()
        assert _key_project_ids(row) == []
