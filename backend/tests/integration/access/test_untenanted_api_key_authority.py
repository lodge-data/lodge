"""A platform administrator's API key keeps its authority inside tenant-scoped work."""

from __future__ import annotations

import uuid

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.access.api_keys import ApiKey
from backend.modules.api_keys.merge_grant import keys_without_scope
from backend.tests.support.guest_access import owner_role


def _key(session, user, *, tenant_id, scopes=("read:entities",), successor_id=None) -> str:
    with owner_role(session):
        key = ApiKey(
            tenant_id=tenant_id,
            user_id=user.id,
            created_by=user.id,
            name="Authority key",
            key_prefix="test",
            key_hash=uuid.uuid4().hex * 2,
            scopes=list(scopes),
            successor_id=successor_id,
        )
        session.add(key)
        session.flush()
        key_id = str(key.id)
        session.expunge(key)
    return key_id


def _refused(session, project, key_id, scope="read:entities"):
    with tenant_scope(project.tenant_id):
        refused = keys_without_scope(
            session, [key_id], scope, project_id=project.id, tenant_id=project.tenant_id
        )
        assert get_tenant_id() == project.tenant_id
    return refused


def _platform_admin(session, user):
    with owner_role(session):
        user.tenant_id = None
        user.is_admin = True
        session.add(user)
        session.flush()


def test_platform_administrator_key_is_found_in_tenant_work(db_session, project, admin_user):
    _platform_admin(db_session, admin_user)
    key_id = _key(db_session, admin_user, tenant_id=None)
    rotated = _key(
        db_session, admin_user, tenant_id=None, scopes=(), successor_id=uuid.UUID(key_id)
    )

    assert _refused(db_session, project, key_id) == []
    assert _refused(db_session, project, rotated) == []
    assert _refused(db_session, project, key_id, "write:entities") == [key_id]


def test_untenanted_key_of_someone_outside_the_tenant_is_refused(db_session, project, admin_user):
    _platform_admin(db_session, admin_user)
    key_id = _key(db_session, admin_user, tenant_id=None)
    with owner_role(db_session):
        admin_user.is_admin = False
        db_session.add(admin_user)
        db_session.flush()

    assert _refused(db_session, project, key_id) == [key_id]


def test_missing_key_is_refused(db_session, project):
    key_id = str(uuid.uuid4())
    assert _refused(db_session, project, key_id) == [key_id]
