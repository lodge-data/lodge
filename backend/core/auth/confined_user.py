"""A trusted user's existing authority, confined to one project."""

from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.projects.projects import Project


def project_user_principal(user: User, project: Project) -> AuthUser:
    """Confine a verified actor without borrowing the project owner's authority.

    Callers authenticate and validate the account before entering this boundary.
    Project authorization still resolves the user's live memberships and tenant
    roles. Global admin and HTTP access remain unavailable to the delegate.
    """
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=False,
        key_owner_is_admin=bool(user.is_admin),
        delegated_project_authority=True,
        tenant_id=project.tenant_id,
        granted_scopes=[],
        granted_project_ids=[project.id],
    )
