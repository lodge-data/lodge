"""Public self-serve signup intake and mailbox-verification state."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text
from sqlalchemy import text as sa_text
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class SelfServeSignup(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "self_serve_signups"
    __table_args__ = (
        Index(
            "ix_signup_recovery",
            "updated_at",
            postgresql_where=sa_text("credit_grant_error IS NOT NULL"),
        ),
        Index("uq_self_serve_signups_email", "email", unique=True),
        Index("uq_self_serve_signups_token_hash", "token_hash", unique=True),
        Index(
            "ix_self_serve_signups_use_case_pending",
            "updated_at",
            postgresql_where=sa_text("starting_use_case_status = 'pending'"),
        ),
        Index(
            "ix_self_serve_signups_welcome_unsent",
            "updated_at",
            postgresql_where=sa_text(
                "status = 'provisioned' AND accepted_at IS NULL "
                "AND welcome_email_sent_at IS NULL"
            ),
        ),
        CheckConstraint(
            "plan IS NULL OR plan IN ('free', 'starter', 'growth')",
            name="ck_self_serve_signups_plan",
        ),
        CheckConstraint(
            "billing_interval IS NULL OR billing_interval IN ('month', 'year')",
            name="ck_self_serve_signups_billing_interval",
        ),
        CheckConstraint(
            "referral_status IS NULL OR referral_status IN ('resolved', 'unresolved')",
            name="ck_self_serve_signups_referral_status",
        ),
        Index(
            "ix_self_serve_signups_referral",
            "referral_tenant_id",
            "referral_app_workspace_id",
            postgresql_where=sa_text("referral_status IS NOT NULL"),
        ),
    )

    email: str = Field(max_length=320)
    email_domain: str = Field(max_length=253, index=True)
    display_name: str = Field(max_length=256)
    company: str = Field(max_length=256)
    role: str = Field(max_length=128)
    team_size: str = Field(max_length=32)
    country_code: str = Field(max_length=2)
    intended_workflow: str = Field(sa_column=Column(Text, nullable=False))
    referral_source: Optional[str] = Field(default=None, max_length=128)
    #: The landing page's PostHog anonymous id, so provisioning can join the
    #: visitor's pre-signup session to the user it becomes.
    posthog_distinct_id: Optional[str] = Field(default=None, max_length=64)
    # First-touch attribution the landing page kept from the link that brought
    # the visitor (``self_serve_attribution``). All NULL for a signup with none.
    # ``referral_status`` is ``resolved`` when ``referral_code`` named a
    # published app's badge, and ``unresolved`` for an unknown or malformed
    # code, kept so it can be counted. The app id is not a foreign key: the
    # attribution outlives a deleted app.
    referral_code: Optional[str] = Field(default=None, max_length=64)
    referral_status: Optional[str] = Field(default=None, max_length=16)
    referral_tenant_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True),
    )
    referral_app_workspace_id: Optional[uuid.UUID] = Field(default=None)
    utm_source: Optional[str] = Field(default=None, max_length=128)
    utm_medium: Optional[str] = Field(default=None, max_length=128)
    utm_campaign: Optional[str] = Field(default=None, max_length=128)
    first_touch_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    terms_version: str = Field(max_length=32)
    terms_accepted_at: datetime
    token_hash: str = Field(max_length=64)
    expires_at: datetime = Field(index=True)
    verified_at: Optional[datetime] = Field(default=None, index=True)
    accepted_at: Optional[datetime] = Field(default=None, index=True)
    accepted_by_user_id: Optional[uuid.UUID] = Field(default=None)
    accepted_by_email: Optional[str] = Field(default=None, max_length=320)
    # pending -> provisioned: opening the verification link (or a Google or
    # Microsoft sign-in, which verifies the email itself) creates the Free
    # organization. ``verified`` is a legacy request waiting for an operator,
    # who may accept it as a managed organization: accepted -> provisioning
    # -> provisioned.
    status: str = Field(default="pending", max_length=32, index=True)
    # ``free`` once a self-serve organization is created. Legacy rows keep the
    # paid plan they chose before the Free plan existed, or None.
    plan: Optional[str] = Field(default=None, max_length=16)
    # ``month`` or ``year`` when the person chose Starter or Growth on the
    # pricing page, so signup opens that plan's Checkout; None otherwise.
    billing_interval: Optional[str] = Field(default=None, max_length=8)
    # Optional starting use case chosen at signup; None gives "First project".
    starting_use_case: Optional[str] = Field(default=None, max_length=64)
    # pending -> applying -> applied | failed, once the organization exists.
    starting_use_case_status: Optional[str] = Field(default=None, max_length=16)
    starting_use_case_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    # Why the Free plan's monthly AI credit could not be granted at signup;
    # a sweep retries until it is granted, and operators are alerted once.
    credit_grant_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    credit_alerted: bool = Field(default=False, sa_column_kwargs={"server_default": "false"})
    # When the Free organization's welcome email went out (or was skipped
    # because the organization no longer exists).
    welcome_email_sent_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    tenant_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True),
    )
    user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="SET NULL"), nullable=True),
    )


__all__ = ["SelfServeSignup"]
