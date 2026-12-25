"""The "Built with Lodge" badge of one hosted app.

A published app shows a small Lodge badge that links to Lodge signup. The link
carries the app's referral code, so a signup it brings is attributed to the
organization and app that sent it. The code is not a secret and grants
nothing: it is random, so it says nothing about the tenant or the app to
whoever reads the link, and only Lodge can resolve it. The app's managers may
hide the badge.

Main-only control plane, like the publication it decorates. One row per app
workspace, kept across revoke and republish so an app's code never changes.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

#: ``lr_`` and 16 lowercase hex digits (64 random bits).
REFERRAL_CODE_PATTERN = r"^lr_[0-9a-f]{16}$"
#: A badge link's campaign tag: a short lowercase slug, such as ``free-tool``.
CAMPAIGN_TAG_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"


class PublicAppBadge(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "public_app_badges"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("app_workspace_id", name="uq_public_app_badges_workspace"),
        UniqueConstraint("referral_code", name="uq_public_app_badges_referral_code"),
        CheckConstraint(
            f"referral_code ~ '{REFERRAL_CODE_PATTERN}'",
            name="ck_public_app_badges_referral_code",
        ),
        CheckConstraint(
            f"utm_source ~ '{CAMPAIGN_TAG_PATTERN}'", name="ck_public_app_badges_utm_source"
        ),
        CheckConstraint(
            f"utm_campaign ~ '{CAMPAIGN_TAG_PATTERN}'", name="ck_public_app_badges_utm_campaign"
        ),
    )

    app_workspace_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("app_workspaces.id", ondelete="CASCADE"), nullable=False)
    )
    referral_code: str = Field(sa_column=Column(Text, nullable=False))
    #: Whether the app shows the badge and the "build your own" line.
    shown: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, server_default="true"),
    )
    #: The badge link's ``utm_source``; null links with ``built_with_lodge``.
    utm_source: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    #: The badge link's ``utm_campaign``; null links with the app's id.
    utm_campaign: str | None = Field(default=None, sa_column=Column(Text, nullable=True))


__all__ = ["CAMPAIGN_TAG_PATTERN", "REFERRAL_CODE_PATTERN", "PublicAppBadge"]
