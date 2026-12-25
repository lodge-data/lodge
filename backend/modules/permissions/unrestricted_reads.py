"""Admission for readers that cannot redact or filter individual records.

Raw SQL, unfiltered tools and prompt-wide corpus summaries require full
visibility. A caller with narrower visibility must use the governed read path.
"""

import uuid

from sqlmodel import Session

from backend.core.authz.resolver import ProjectAuthz
from backend.models.projects.projects import Project


def caller_sees_every_tuple(session: Session, project: Project, caller) -> bool:
    """Whether ``caller``'s own governed connection sees every tuple of ``project``.

    Every read, property and non-read operation requirement of the project is
    an interned access tuple, so a caller who can see all of them is restricted
    by none of them, the agent operation included.
    """
    from backend.core.auth.base import AuthUser
    from backend.core.auth.database_principal import database_principal
    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.permissions.data_access.record_admission import (
        UngovernedSession,
        assert_governed,
    )
    from backend.modules.permissions.data_access.shared_reads import unrestricted_project_access

    if not isinstance(caller, AuthUser) or not caller.user_id:
        return False
    with (
        tenant_scope(project.tenant_id),
        principal_scope(database_principal(caller)),
    ):
        try:
            # A connection the policies do not apply to would answer true for
            # everyone; only the person's own connection can be admitted.
            assert_governed(session)
        except UngovernedSession:
            return False
        return unrestricted_project_access(session, project.id)


def unrestricted_project_read(
    session: Session,
    *,
    project_id: uuid.UUID,
    caller,
    authz: ProjectAuthz,
    ontology: bool = True,
    assets: bool = True,
) -> bool:
    """True when the caller holds the read capabilities and sees every tuple."""
    project = session.get(Project, project_id)
    if project is None or authz.project_id != project_id:
        return False
    if ontology and "ontology.data.read" not in authz.capabilities:
        return False
    if assets and not {"asset.read.metadata", "asset.read.content"} <= authz.capabilities:
        return False
    return caller_sees_every_tuple(session, project, caller)
