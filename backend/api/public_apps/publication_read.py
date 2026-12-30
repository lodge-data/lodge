"""What a hosted app's publication looks like to the people who may see it.

Managers read its link, sources, released evidence and theme; anyone who may
read the app sees the same answer without the link and the manager-only lists.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend.api.auth.tenant_capabilities import has_tenant_capability
from backend.api.public_apps.publication_evidence import (
    PublicAppEvidenceDocumentRead,
    evidence_reads,
)
from backend.api.public_apps.publication_sources import (
    PublicAppSourceRead,
    source_reads,
    viewer_source_project_ids,
)
from backend.core.auth.base import AuthUser
from backend.models.tables.source_writeback_review import WritebackReview
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.public_apps import publication_link_token
from backend.modules.public_apps.badge import badge_view
from backend.modules.public_apps.content import (
    ThemeMode,
    stored_default_appearance,
    stored_favicon,
    stored_logo,
    stored_theme_mode,
)
from backend.modules.public_apps.sources import hosted_owner
from backend.modules.public_apps.subdomains import public_app_subdomain_base, subdomain_url


class PublicAppPublicationRead(BaseModel):
    id: uuid.UUID
    revision: int
    published_at: datetime
    published_by: Optional[uuid.UUID]
    #: The link token, for callers who may manage the publication. ``None`` for
    #: anyone else, and when the deployment secret it was derived from changed
    #: (revoke and publish again for a new link).
    token: Optional[str]
    #: The source projects and where each approval stands. Empty for anyone who may
    #: not manage the publication.
    sources: list[PublicAppSourceRead] = Field(default_factory=list)
    #: The approved sources the app reads right now that the caller reads too: what
    #: the App Workspace preview lets the app read as the caller.
    viewer_source_project_ids: list[uuid.UUID] = Field(default_factory=list)
    #: The documents the app releases to its viewers as evidence. Empty for anyone
    #: who may not manage the publication.
    evidence_documents: list[PublicAppEvidenceDocumentRead] = Field(default_factory=list)
    read_entity_types: Optional[list[str]] = Field(
        default=None,
        description=(
            "The entity types the app reads. When anyone with the link may open the app, its "
            "visitors are answered for these types only. Null when the app reads in a way that "
            "cannot be limited to types, so its link gives out every record in the project, and "
            "for callers who may not manage the publication."
        ),
    )
    theme_mode: ThemeMode = Field(
        description=(
            "'system' when each viewer chooses light or dark in Lodge's colors; 'light' or "
            "'dark' when the publisher pinned the app to that mode and its colors."
        )
    )
    default_appearance: ThemeMode = Field(
        description=(
            "What a viewer who has not switched sees first when theme_mode is 'system': "
            "'system' follows their device, 'light' or 'dark' opens in that mode. Always "
            "'system' for a pinned theme."
        )
    )
    logo: Optional[str] = Field(
        default=None,
        description="The brand logo on the sign-in page, as a data: URL, or null for none.",
    )
    favicon: Optional[str] = Field(
        default=None,
        description="The browser tab favicon as a data: URL, or null for Lodge's default.",
    )
    badge_shown: bool = Field(
        default=True,
        description=(
            "Whether the app shows the Built with Lodge badge and, on its sign-in screen, "
            "the line inviting visitors to build their own app with Lodge."
        ),
    )
    badge_utm_source: Optional[str] = Field(
        default=None,
        description="The utm_source the badge link carries, or null for 'built_with_lodge'.",
    )
    badge_utm_campaign: Optional[str] = Field(
        default=None,
        description="The utm_campaign the badge link carries, or null for the app's id.",
    )
    subdomain_slug: Optional[str] = Field(
        default=None,
        description="Self-serve subdomain label under subdomain_base, or null if unset.",
    )
    subdomain_url: Optional[str] = Field(
        default=None,
        description="Full https://<slug>.<base> address when a subdomain is configured.",
    )
    subdomain_base: Optional[str] = Field(
        default=None,
        description=(
            "Base domain for self-serve app subdomains (e.g. 'lodge.ac'), or null if disabled."
        ),
    )


class PublicAppPublicationState(BaseModel):
    writeback_warnings: list[str] = Field(default_factory=list)
    writeback_review: Optional[WritebackReview] = None
    publication: Optional[PublicAppPublicationRead]
    #: Whether the caller may publish, republish and revoke this app.
    can_manage: bool
    #: Base domain for self-serve app subdomains (e.g. 'lodge.ac'), for managers even
    #: before the first publish so the initial publish flow can offer a subdomain picker.
    subdomain_base: Optional[str] = Field(
        default=None,
        description=(
            "Base domain for self-serve app subdomains (e.g. 'lodge.ac'), or null if disabled."
        ),
    )
    #: Whether the caller can open organization Custom Domains settings.
    can_manage_custom_domains: bool = Field(
        default=False,
        description="Whether the caller may open organization Custom Domains settings.",
    )


def publication_read(
    session: Any, row: PublicAppPublication, user: AuthUser, *, with_token: bool
) -> PublicAppPublicationRead:
    badge = badge_view(session, row.app_workspace_id)
    return PublicAppPublicationRead(
        id=row.id,
        revision=row.revision,
        published_at=row.published_at,
        published_by=row.published_by,
        token=publication_link_token(row) if with_token else None,
        sources=source_reads(session, hosted_owner(row), user) if with_token else [],
        viewer_source_project_ids=viewer_source_project_ids(session, hosted_owner(row), user),
        evidence_documents=(evidence_reads(session, hosted_owner(row), user) if with_token else []),
        read_entity_types=row.read_entity_types if with_token else None,
        theme_mode=stored_theme_mode(row.theme),
        default_appearance=stored_default_appearance(row.theme),
        logo=stored_logo(row.theme),
        favicon=stored_favicon(row.theme),
        badge_shown=badge.shown,
        badge_utm_source=badge.utm_source,
        badge_utm_campaign=badge.utm_campaign,
        subdomain_slug=row.subdomain_slug if with_token else None,
        subdomain_url=subdomain_url(row.subdomain_slug) if with_token else None,
        subdomain_base=public_app_subdomain_base() if with_token else None,
    )


def publication_state(
    session: Any,
    *,
    tenant_id: Optional[uuid.UUID],
    row: Optional[PublicAppPublication],
    user: AuthUser,
    can_manage: bool,
    writeback_warnings: Optional[list[str]] = None,
    writeback_review: Optional[WritebackReview] = None,
) -> PublicAppPublicationState:
    return PublicAppPublicationState(
        publication=publication_read(session, row, user, with_token=can_manage)
        if row is not None
        else None,
        can_manage=can_manage,
        subdomain_base=public_app_subdomain_base() if can_manage else None,
        can_manage_custom_domains=bool(
            can_manage
            and (
                user.is_admin
                or has_tenant_capability(user, "tenant.settings.read", tenant_id=tenant_id)
            )
        ),
        writeback_warnings=writeback_warnings or [],
        writeback_review=writeback_review,
    )


__all__ = [
    "PublicAppPublicationRead",
    "PublicAppPublicationState",
    "publication_read",
    "publication_state",
]
