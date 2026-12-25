import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, DateTime, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Session, SQLModel, col, select

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class UserBase(SQLModel):
    email: str = Field(index=True, unique=True, max_length=320)
    display_name: str = Field(max_length=256)
    is_active: bool = Field(default=True)
    is_admin: bool = Field(default=False)


class User(UUIDMixin, TimestampMixin, TenantMixin, UserBase, table=True):
    __tablename__ = "users"
    notification_preferences: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    auth_provider: str = Field(default="local", max_length=32)
    external_id: Optional[str] = Field(default=None, max_length=512, index=True)
    hashed_password: Optional[str] = Field(default=None, max_length=512)
    force_password_change: bool = Field(default=False)
    # Set when the user proves mailbox ownership by consuming a
    # password-setup token that was DELIVERED BY EMAIL (see
    # backend.core.auth.password_setup). NULL = never proven; links
    # copied to a clipboard by an admin prove nothing about the inbox.
    email_verified_at: Optional[datetime] = Field(default=None)
    # US-person certification for ITAR/EAR-classified
    # project data. Default False = not certified. Operators flip
    # this flag after reviewing the user's documentation (passport,
    # green card, etc.). The export-controls gate in
    # :mod:`backend.modules.compliance.export_controls` uses this
    # bit to decide whether to block access to ITAR/EAR-classified
    # project assets.
    us_person_certified: bool = Field(default=False)
    # Per-user theme preference. NULL = no preference,
    # frontend falls back to the tenant ``default_theme`` then
    # to ``"system"``. Value set is pinned by
    # :mod:`backend.modules.tenants.themes`; a VARCHAR column
    # (not a Postgres enum) so palette additions ship without
    # a follow-on migration.
    theme_preference: Optional[str] = Field(default=None, max_length=16)
    # Per-user locale preference (BCP-47, e.g. "en",
    # "en-US", "pt-BR"). NULL = no preference, frontend falls
    # back to the tenant ``default_locale`` then to ``"en"``.
    # Supported set lives in
    # :mod:`backend.modules.tenants.locales` so additional locales
    # like es / pt / fr can be added without a migration.
    locale_preference: Optional[str] = Field(default=None, max_length=16)
    # Opt-out for ``@mention`` notifications. ``True``
    # (default) preserves the original behavior — mentioned users get
    # an in_app notification. ``False`` filters the user out of
    # :func:`backend.modules.comments.mentions.resolve_tokens_to_users`
    # so no DomainEvent fan-out / Notification row gets created.
    # Global flag (not per-project) — v1 use case is "I don't want
    # @mention pings at all"; per-project muting can layer on later
    # via a separate table without changing this column's semantics.
    mention_notifications_enabled: bool = Field(default=True)
    # When the product tour first started on its own for this person.
    # NULL = never; the first project open claims it, so the automatic
    # tour shows once per account, not once per browser.
    tour_seen_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class UserCreate(SQLModel):
    email: str
    display_name: str
    password: Optional[str] = None
    issue_setup_link: bool = False
    # System-admin-only explicit tenant binding; tenant-scoped admins
    # always create users in their own tenant (the field is rejected).
    tenant_id: Optional[uuid.UUID] = None


class UserRead(SQLModel):
    id: uuid.UUID
    email: str
    display_name: str
    is_active: bool
    is_admin: bool
    tenant_id: Optional[uuid.UUID] = None
    # ``"local"`` for password users, ``"oidc"`` for SSO users. Surfaces
    # to the admin UI so it can hide actions that don't apply to one or
    # the other (e.g. password reset for OIDC users, manual is_admin
    # toggle when LODGE_OIDC_ADMIN_GROUPS is configured).
    auth_provider: str = "local"
    force_password_change: bool = False
    us_person_certified: bool = False


class UserUpdate(SQLModel):
    display_name: Optional[str] = None
    is_active: Optional[bool] = None
    is_admin: Optional[bool] = None
    us_person_certified: Optional[bool] = None
    # System-admin-only reassignment (see update route for the guards).
    tenant_id: Optional[uuid.UUID] = None


class TenantMembership(UUIDMixin, TimestampMixin, table=True):
    __tablename__ = "tenant_memberships"
    # The composite index also supports lookup by user alone.
    __table_args__ = (UniqueConstraint("user_id", "tenant_id", name="uq_tenant_membership"),)
    user_id: uuid.UUID = Field(foreign_key="users.id", ondelete="CASCADE")
    tenant_id: uuid.UUID = Field(foreign_key="tenants.id", ondelete="CASCADE", index=True)
    is_active: bool = True


def member_ids(tenant_id: uuid.UUID) -> Any:
    return select(TenantMembership.user_id).where(
        TenantMembership.tenant_id == tenant_id, col(TenantMembership.is_active).is_(True)
    )


def belongs_to(session: Session, user: User, tenant_id: uuid.UUID | None) -> bool:
    if tenant_id is None:
        return user.tenant_id is None
    return (
        session.exec(member_ids(tenant_id).where(TenantMembership.user_id == user.id)).first()
        is not None
    )
