"""Project membership for notification transport and inbox fixtures."""

import pytest

from backend.models.projects.members import ProjectMember
from backend.modules.permissions.role_lookup import role_id_for_key


@pytest.fixture(autouse=True)
def notification_reader_membership(db_session, project, normal_user, admin_user):
    """Legacy delivery fixtures represent a current project reader."""
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=project.tenant_id),
            added_by=admin_user.id,
        )
    )
    db_session.commit()
