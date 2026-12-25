"""Private Studio preferences preserve actor-bound agent evidence."""

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.core.agent.test_ontology_workspace_tools import (
    _control_tool,
    _conversation,
    _ontology_workspace,
    _run,
)


def test_control_update_settings_records_provenance_operation(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _ontology_workspace(db_session, project, admin_user)
    conversation = _conversation(db_session, project, admin_user)
    tool = _control_tool(session_factory, project, admin_user, workspace, conversation)

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope

    with principal_scope(AccessPrincipal("user", str(admin_user.id), system_admin=True)):
        updated = _run(
            tool.execute(
                {"action": "update_settings", "settings_json": {"active_section": "schema"}}
            )
        )
    assert "error" not in updated
    # The project tool action is recorded; private view preferences use their
    # own owner-only store and audit event rather than an asset settings write.
    assert updated["_provenance"]["records"] >= 1
    assert updated["workspace"]["settings_json"] == {"active_section": "schema"}
