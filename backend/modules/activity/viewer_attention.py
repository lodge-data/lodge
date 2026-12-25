"""A project's attention list read under the viewer's own capabilities."""

from __future__ import annotations

from datetime import timedelta

from sqlmodel import Session

from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.core.authz.tenant_capabilities import has_tenant_capability
from backend.models.projects.projects import Project
from backend.modules.activity.attention import AttentionItem, project_attention


def viewer_attention_items(
    session: Session, project: Project, user: AuthUser, authz: ProjectAuthz
) -> list[AttentionItem]:
    """The viewer's attention list, read under their own capabilities."""
    return project_attention(
        session,
        project,
        user,
        authz,
        can_view_managed_pipelines=has_tenant_capability(
            user, "tenant.pipeline.manage", tenant_id=project.tenant_id
        ),
        can_view_mappings=has_tenant_capability(
            user, "tenant.ontology.manage", tenant_id=project.tenant_id
        ),
        stale_after=timedelta(days=settings.run_attention_stale_after_days),
    )


__all__ = ["viewer_attention_items"]
