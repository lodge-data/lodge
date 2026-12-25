"""What a verified tenant custom domain opens, per path.

A landing maps one path on a domain (``/`` or ``/<slug>``) either to an App
Workspace whose app is published with ``organization`` access (``opens`` is
``app``), or to the organization's Apps page (``apps_page``), which lists each
visitor's own apps. Visiting an app landing opens the app's current hosted
link. The app workspace, not the link, is stored: republishing keeps the
landing working, and a revoked or no longer organization-only publication
simply stops resolving.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class TenantDomainLanding(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "tenant_domain_landings"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("domain_id", "path", name="uq_tenant_domain_landings_path"),
        CheckConstraint("opens IN ('app', 'apps_page')", name="ck_tenant_domain_landings_opens"),
        CheckConstraint(
            "(opens = 'app') = (app_workspace_id IS NOT NULL)",
            name="ck_tenant_domain_landings_target",
        ),
    )

    tenant_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    domain_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tenant_custom_domains.id", ondelete="CASCADE"), nullable=False, index=True
        )
    )
    #: ``/`` or ``/<slug>``: lowercase letters, digits and hyphens.
    path: str = Field(sa_column=Column(Text, nullable=False))
    #: ``app`` opens ``app_workspace_id``; ``apps_page`` opens the Apps page.
    opens: str = Field(default="app", sa_column=Column(Text, nullable=False, server_default="app"))
    app_workspace_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("app_workspaces.id", ondelete="CASCADE"), nullable=True, index=True
        ),
    )


LANDING_OPENS_APP = "app"
LANDING_OPENS_APPS_PAGE = "apps_page"

__all__ = ["LANDING_OPENS_APP", "LANDING_OPENS_APPS_PAGE", "TenantDomainLanding"]
