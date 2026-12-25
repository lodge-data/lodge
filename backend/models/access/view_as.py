"""View-as: an access administrator sees a project exactly as someone else would.

A session names who is being viewed (the subject) and is read only. The
subject is a real person, a guest, or a hypothetical person described by a
role, linked records and groups. A hypothetical never becomes a user, member,
guest or grant row. While a session runs, its own id stands in as the
principal id, and the records it may open are written to
``principal_visible_tuples`` under that id by the governance worker, so the
database policies decide visibility exactly as they do for everyone else.

Every session and every request made in it is recorded. Personas are saved
subjects a project's administrators switch between and compare. A persona can
carry expectations ("never opens an invoice"), and the persona check keeps the
records each persona opened when an administrator last accepted them, so a
change nobody approved is raised (see ``view_as.checks``).

Sessions, events, personas and check state are project authorization control
plane, written and read on Main only (see ``MAIN_ONLY_PROJECT_TABLES``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

# A real person, a real guest, and a hypothetical member or outside viewer.
SUBJECT_KINDS = ("user", "guest", "hypothetical_member", "hypothetical_guest")
SESSION_STATUSES = ("preparing", "ready", "failed", "ended")
CHECK_STATUSES = ("passing", "failing")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(value) for value in values)})"


class _Subject(SQLModel):
    """Who is being viewed. Shared by sessions and personas."""

    subject_kind: str = Field(max_length=24)
    # The real person's or guest's id.
    subject_id: Optional[str] = Field(default=None, max_length=200)
    # A hypothetical member's role in the project. A session keeps it as a
    # record, so deleting the role never erases the audit; a persona
    # references it (see ``AccessPersona.role_id``). Mixin fields name their
    # type instead of a Column, so each table builds columns of its own.
    role_id: Optional[uuid.UUID] = Field(default=None, nullable=True, index=True)
    entity_ids: list[str] = Field(
        default_factory=list,
        sa_type=JSONB,
        sa_column_kwargs={"nullable": False, "server_default": "[]"},
    )
    group_ids: list[str] = Field(
        default_factory=list,
        sa_type=JSONB,
        sa_column_kwargs={"nullable": False, "server_default": "[]"},
    )
    # Claims a hypothetical person would have verified at sign-in.
    claims: dict[str, Any] = Field(
        default_factory=dict,
        sa_type=JSONB,
        sa_column_kwargs={"nullable": False, "server_default": "{}"},
    )
    # The published app an outside viewer reads through. Deleting the
    # publication leaves the persona or session, which then names no app.
    publication_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="public_app_publications.id",
        ondelete="SET NULL",
        nullable=True,
        index=True,
    )


class AccessPersona(UUIDMixin, TenantMixin, _Subject, table=True):
    """A saved subject administrators switch between and compare."""

    __tablename__ = "access_personas"
    __table_args__ = (
        CheckConstraint(_in_list("subject_kind", SUBJECT_KINDS), name="ck_access_persona_kind"),
        Index("ux_access_personas_name", "project_id", "name", unique=True),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    # A role a persona uses cannot be deleted: delete_role counts personas.
    role_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="role_definitions.id",
        ondelete="RESTRICT",
        nullable=True,
        index=True,
    )
    name: str = Field(max_length=120)
    # What this persona must or must not open, per kind of record:
    # [{"group": "entity:invoice", "expect": "none" | "some" | "all" | "at_most",
    #   "max": int (only with "at_most")}]. Checked on every persona check.
    expectations: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False, server_default="[]")
    )
    created_by_user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    )
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    updated_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )


class AccessCheckState(UUIDMixin, TenantMixin, SQLModel, table=True):
    """The persona check of one project: what each persona was accepted to open, and the last run.

    ``baseline`` holds, per persona and kind of record, what an administrator
    or an approved access change last accepted. ``observed`` is the same shape
    for the latest run, so accepting a drift copies it without recomputing.
    """

    __tablename__ = "access_check_states"
    __table_args__ = (
        CheckConstraint(_in_list("status", CHECK_STATUSES), name="ck_access_check_status"),
        Index("ux_access_check_states_project", "project_id", unique=True),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    status: str = Field(
        default="passing", max_length=16, sa_column_kwargs={"server_default": "passing"}
    )
    # {persona_id: {group_key: {"coverage", "ids", "count", "total", "accepted_at", "because"}}}
    baseline: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    observed: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    # What the last run found: violations, unexplained drift, explained drift, counts.
    result: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )
    # sha256 of the last run's violations and unexplained drift, and of the
    # last one administrators were told about, so one problem alerts once.
    fingerprint: Optional[str] = Field(default=None, max_length=64)
    alerted_fingerprint: Optional[str] = Field(default=None, max_length=64)
    checked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    # Why the last run started: "schedule", "deploy", "access_changed", "manual" or "confirm".
    trigger: Optional[str] = Field(default=None, max_length=24)
    # The release the last run checked, so a deploy runs the check again.
    git_sha: Optional[str] = Field(default=None, max_length=64)
    # Set when access work finished for the project and the check has not run since.
    dirty_since: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    job_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    # When the earliest problem seen once is due to be checked again, or None.
    confirm_due_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class AccessViewSession(UUIDMixin, TenantMixin, _Subject, table=True):
    """One administrator viewing a project as someone else, read only."""

    __tablename__ = "access_view_sessions"
    __table_args__ = (
        CheckConstraint(_in_list("subject_kind", SUBJECT_KINDS), name="ck_access_view_kind"),
        CheckConstraint(_in_list("status", SESSION_STATUSES), name="ck_access_view_status"),
        Index("ix_access_view_sessions_project", "project_id", "started_at"),
        Index("ux_access_view_sessions_token", "token_hash", unique=True),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    admin_user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    )
    persona_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("access_personas.id", ondelete="SET NULL"), nullable=True, index=True
        ),
    )
    # How the subject is named on the banner, fixed when the session starts.
    label: str = Field(max_length=300)
    # sha256 of the secret the browser presents; the secret itself is never stored.
    token_hash: str = Field(max_length=64)
    status: str = Field(default="preparing", max_length=16)
    error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    # Marked records the subject could open that the administrator is not
    # cleared for, so are left out of the view (see ``visibility``).
    withheld: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    # The governance job writing a hypothetical subject's visibility.
    job_id: Optional[uuid.UUID] = Field(default=None, nullable=True)
    started_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    ended_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class AccessViewEvent(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One request made while viewing as someone, or one refused write."""

    __tablename__ = "access_view_events"
    __table_args__ = (Index("ix_access_view_events_session", "session_id", "at"),)

    session_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("access_view_sessions.id", ondelete="CASCADE"), nullable=False)
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    method: str = Field(max_length=8)
    path: str = Field(max_length=500)
    refused: bool = Field(default=False)
    at: datetime = Field(
        default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    detail: dict[str, Any] = Field(
        default_factory=dict, sa_column=Column(JSONB, nullable=False, server_default="{}")
    )


__all__ = [
    "CHECK_STATUSES",
    "SESSION_STATUSES",
    "SUBJECT_KINDS",
    "AccessCheckState",
    "AccessPersona",
    "AccessViewEvent",
    "AccessViewSession",
]
