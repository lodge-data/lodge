"""View-as: sessions, their audit and saved personas.

Creates ``access_personas``, ``access_view_sessions`` and
``access_view_events`` with tenant row security installed like every other
tenant table. All three are project authorization control plane on Main, so
none has a branch column.

Revision ID: 0802
Revises: 0801
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0802"
down_revision = "0801"
branch_labels = None
depends_on = None

_TABLES = ("access_personas", "access_view_sessions", "access_view_events")
_SUBJECT_KINDS = "'user','guest','hypothetical_member','hypothetical_guest'"


def _subject_columns(*, role_fk: bool) -> list[sa.Column]:
    """A persona's role is a reference delete_role counts; a session's is a record."""
    jsonb = postgresql.JSONB(astext_type=sa.Text())
    role = (sa.ForeignKey("role_definitions.id", ondelete="RESTRICT"),) if role_fk else ()
    return [
        sa.Column("subject_kind", sa.String(length=24), nullable=False),
        sa.Column("subject_id", sa.String(length=200), nullable=True),
        sa.Column("role_id", sa.Uuid(), *role, nullable=True),
        sa.Column("entity_ids", jsonb, nullable=False, server_default="[]"),
        sa.Column("group_ids", jsonb, nullable=False, server_default="[]"),
        sa.Column("claims", jsonb, nullable=False, server_default="{}"),
        sa.Column(
            "publication_id",
            sa.Uuid(),
            sa.ForeignKey("public_app_publications.id", ondelete="SET NULL"),
            nullable=True,
        ),
    ]


def _owned_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    ]


def _user(column: str, ondelete: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        column, sa.Uuid(), sa.ForeignKey("users.id", ondelete=ondelete), nullable=nullable
    )


def _at(column: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(column, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "access_personas",
        *_owned_columns(),
        *_subject_columns(role_fk=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        _user("created_by_user_id", "RESTRICT"),
        _at("created_at"),
        _at("updated_at"),
        sa.CheckConstraint(f"subject_kind IN ({_SUBJECT_KINDS})", name="ck_access_persona_kind"),
    )
    op.create_index(
        "ux_access_personas_name", "access_personas", ["project_id", "name"], unique=True
    )

    op.create_table(
        "access_view_sessions",
        *_owned_columns(),
        *_subject_columns(role_fk=False),
        _user("admin_user_id", "RESTRICT"),
        sa.Column(
            "persona_id",
            sa.Uuid(),
            sa.ForeignKey("access_personas.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("label", sa.String(length=300), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("withheld", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        _at("started_at"),
        _at("expires_at"),
        _at("ended_at", nullable=True),
        sa.CheckConstraint(f"subject_kind IN ({_SUBJECT_KINDS})", name="ck_access_view_kind"),
        sa.CheckConstraint(
            "status IN ('preparing','ready','failed','ended')", name="ck_access_view_status"
        ),
    )
    op.create_index(
        "ix_access_view_sessions_project", "access_view_sessions", ["project_id", "started_at"]
    )
    op.create_index(
        "ux_access_view_sessions_token", "access_view_sessions", ["token_hash"], unique=True
    )

    op.create_table(
        "access_view_events",
        *_owned_columns(),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("access_view_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("path", sa.String(length=500), nullable=False),
        sa.Column("refused", sa.Boolean(), nullable=False),
        _at("at"),
        sa.Column(
            "detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"
        ),
    )
    op.create_index("ix_access_view_events_session", "access_view_events", ["session_id", "at"])

    for table in _TABLES:
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])
    for column in ("role_id", "publication_id"):
        op.create_index(f"ix_access_personas_{column}", "access_personas", [column])
        op.create_index(f"ix_access_view_sessions_{column}", "access_view_sessions", [column])
    op.create_index(
        "ix_access_personas_created_by_user_id", "access_personas", ["created_by_user_id"]
    )
    for column in ("admin_user_id", "persona_id"):
        op.create_index(f"ix_access_view_sessions_{column}", "access_view_sessions", [column])
    op.create_index("ix_access_view_events_project_id", "access_view_events", ["project_id"])

    for table in tenant_tables(op.get_bind()):
        if table.name in _TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_table(table)
