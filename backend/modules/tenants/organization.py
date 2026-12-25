"""Shared steps for provisioning a new organization: its name and slug, first admin and project.

Card signup (``self_serve``) and Microsoft Marketplace fulfillment
(``billing.marketplace``) both create an organization this way.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy import func
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions.members import add_member
from backend.modules.permissions.tenant_roles import sync_tenant_admin_grant

FREE_PROJECT_NAME = "First project"
FREE_PROJECT_DESCRIPTION = (
    "Build a governed operational workflow from the Lodge tutorial data or your own sources."
)

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def unique_tenant_name(session: Session, name: str, *, suffix_id: uuid.UUID) -> str:
    """``name``, made unique among live tenants with ``suffix_id`` when another has it."""
    taken = session.exec(
        select(Tenant.id).where(func.lower(Tenant.name) == name.lower(), Tenant.status != "deleted")
    ).first()
    return f"{name} ({str(suffix_id)[:8]})" if taken else name


def tenant_slug(name: str, *, fallback: str, suffix_id: uuid.UUID) -> str:
    """A unique slug: ``name`` slugified to 48 characters, then ``-`` and ``suffix_id``'s prefix."""
    base = _SLUG_RE.sub("-", name.lower()).strip("-") or fallback
    base = base[:48].strip("-") or "organization"
    return f"{base}-{str(suffix_id)[:8]}"


def seed_first_admin_and_project(session: Session, tenant: Tenant, user: User) -> Project:
    """Make ``user`` ``tenant``'s administrator and give it a first project it administers.

    Sets ``is_admin`` and its tenant grant together. Does not commit.
    """
    user.is_admin = True
    session.add(user)
    session.flush()
    sync_tenant_admin_grant(session, user)
    project = Project(
        name=FREE_PROJECT_NAME,
        description=FREE_PROJECT_DESCRIPTION,
        owner_id=user.id,
        tenant_id=tenant.id,
    )
    session.add(project)
    session.flush()
    add_member(
        session,
        project_id=project.id,
        user_id=user.id,
        role="admin",
        added_by=user.id,
        tenant_id=tenant.id,
    )
    return project


__all__ = [
    "FREE_PROJECT_DESCRIPTION",
    "FREE_PROJECT_NAME",
    "seed_first_admin_and_project",
    "tenant_slug",
    "unique_tenant_name",
]
