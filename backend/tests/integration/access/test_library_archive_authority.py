"""Final archive publication re-resolves current role and user authority."""

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES, PROJECT_SCOPED_CAPABILITIES
from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.projects.members import ProjectMember
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.permissions.role_definitions import create_role, update_role
from backend.tests.api.operations.test_operation_input_snapshot_read import _executed_run
from backend.tests.integration.network.test_library_archive_conversation import (
    _archive as conversation_archive,
)
from backend.tests.integration.network.test_library_archive_conversation import (
    _conversation,
)
from backend.tests.integration.network.test_library_archive_conversation import (
    archive_actor as archive_actor,
)
from backend.tests.integration.network.test_library_archive_model_studio import _archive as model_archive
from backend.tests.integration.network.test_library_archive_operation import _archive as operation_archive

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("capability", ["agent.use", "model.read"])
def test_primed_role_withdrawal_prevents_publication_without_rolling_back_caller_work(
    db_session, project, admin_user, normal_user, archive_actor, monkeypatch, capability
):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="archive-authority-" + uuid.uuid4().hex,
        name="Archive reader",
        capabilities=["project.read", "asset.read.content", "agent.use", "model.read"],
        actor_capabilities=PROJECT_SCOPED_CAPABILITIES,
    )
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            role_id=role.id,
        )
    )
    source = _conversation(db_session, project, normal_user)
    unrelated = _conversation(db_session, project, normal_user)
    db_session.commit()
    source_id, unrelated_id, role_id = source.id, unrelated.id, role.id
    actor = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
    )
    original_rows = ArchiveWriter.rows
    changed = False
    final_member = "/goals.json" if capability == "agent.use" else "/models.json"

    def rows(writer, path, values, *, array=True):
        nonlocal changed
        original_rows(writer, path, values, array=array)
        if path.endswith(final_member):
            with (
                principal_scope(AccessPrincipal("user", archive_actor.user_id)),
                authz_memo_scope(),
                Session(db_session.get_bind()) as administrator,
            ):
                updated = update_role(
                    administrator,
                    role_id,
                    tenant_id=project.tenant_id,
                    capabilities={"project.read", "asset.read.content", "agent.use", "model.read"}
                    - {capability},
                    actor_capabilities=PROJECT_SCOPED_CAPABILITIES,
                )
                assert updated is not None
                administrator.commit()
                changed = True

    monkeypatch.setattr(ArchiveWriter, "rows", rows)
    with principal_scope(AccessPrincipal("user", actor.user_id)), authz_memo_scope():
        cached_role = db_session.get(RoleDefinition, role_id)
        authz = resolve_project_authz(db_session, project.id, actor)
        assert cached_role is not None and authz is not None and authz.can(capability)
        unrelated.title = "Caller change must survive final-admission refusal"
        db_session.add(unrelated)
        db_session.flush()
        with pytest.raises(HTTPException) as refused:
            if capability == "agent.use":
                conversation_archive(db_session, project, source, actor)
            else:
                model_archive(db_session, project, actor)
        assert changed and refused.value.status_code in (403, 404)
        # A separate identity map must not overwrite or roll back caller work.
        assert capability in cached_role.capabilities
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Conversation, unrelated_id).title == (
        "Caller change must survive final-admission refusal"
    )
    assert db_session.get(Conversation, source_id) is not None


def test_primed_administrator_demotion_refuses_final_publication(
    db_session, project, admin_user, normal_user, archive_actor, monkeypatch
):
    normal_user.tenant_id = project.tenant_id
    admin_user.tenant_id = project.tenant_id
    project.owner_id = normal_user.id
    db_session.add_all([normal_user, admin_user, project])
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="archive-fallback-" + uuid.uuid4().hex,
        name="Project reader without chat",
        capabilities=["project.read", "asset.read.content"],
        actor_capabilities=PROJECT_SCOPED_CAPABILITIES,
    )
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=admin_user.id,
            role_id=role.id,
        )
    )
    source = _conversation(db_session, project, admin_user)
    db_session.commit()
    actor = archive_actor.model_copy(update={"tenant_id": project.tenant_id})
    original_rows = ArchiveWriter.rows
    changed = False

    def rows(writer, path, values, *, array=True):
        nonlocal changed
        original_rows(writer, path, values, array=array)
        if path.endswith("/goals.json"):
            with authz_memo_scope(), Session(db_session.get_bind()) as administrator:
                account = administrator.get(User, admin_user.id)
                assert account is not None and account.is_admin
                account.is_admin = False
                administrator.add(account)
                administrator.commit()
                changed = True

    monkeypatch.setattr(ArchiveWriter, "rows", rows)
    with authz_memo_scope():
        authz = resolve_project_authz(db_session, project.id, actor)
        assert authz is not None and authz.can("agent.use")
        with pytest.raises(HTTPException) as refused:
            conversation_archive(db_session, project, source, actor)
    assert changed and refused.value.status_code in (403, 404)
    assert archive_actor.is_admin


def test_operation_type_authority_is_fresh_even_when_run_read_remains_allowed(
    db_session, project, admin_user, normal_user, archive_actor, monkeypatch
):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    capabilities = BUILTIN_ROLE_CAPABILITIES["viewer"]
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="archive-operation-" + uuid.uuid4().hex,
        name="Operation archive reader",
        capabilities=capabilities,
        actor_capabilities=PROJECT_SCOPED_CAPABILITIES,
    )
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            role_id=role.id,
        )
    )
    source, _ = _executed_run(db_session, project, admin_user, monkeypatch)
    role_id = role.id
    actor = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
    )
    original_rows = ArchiveWriter.rows
    changed = False

    def rows(writer, path, values, *, array=True):
        nonlocal changed
        original_rows(writer, path, values, array=array)
        if path.endswith("/events.json"):
            with (
                principal_scope(AccessPrincipal("user", archive_actor.user_id)),
                authz_memo_scope(),
                Session(db_session.get_bind()) as administrator,
            ):
                updated = update_role(
                    administrator,
                    role_id,
                    tenant_id=project.tenant_id,
                    capabilities=capabilities - {"operation.type.read"},
                    actor_capabilities=PROJECT_SCOPED_CAPABILITIES,
                )
                assert updated is not None
                administrator.commit()
                current = resolve_project_authz(administrator, project.id, actor)
                assert current is not None and current.can("operation.run.read")
                assert not current.can("operation.type.read")
                changed = True

    monkeypatch.setattr(ArchiveWriter, "rows", rows)
    with principal_scope(AccessPrincipal("user", actor.user_id)), authz_memo_scope():
        primed = resolve_project_authz(db_session, project.id, actor)
        assert primed is not None and primed.can("operation.type.read")
        with pytest.raises(HTTPException) as refused:
            operation_archive(db_session, project, source, actor)
    assert changed and refused.value.status_code in (403, 404)
