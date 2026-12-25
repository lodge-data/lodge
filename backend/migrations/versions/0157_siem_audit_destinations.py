"""SIEM-friendly audit destinations (M07).

Extends ``audit_destinations`` with three SIEM-oriented columns:

- ``kind``: payload format profile (``generic`` | ``splunk_hec`` |
  ``elastic_ecs``). Default ``generic`` preserves the existing
  HMAC-signed JSON shape so pre-M07 destinations keep working
  unchanged. Adding a new SIEM ingester is a one-line operator
  config flip rather than a code change.
- ``event_filter``: optional JSON list of event-type prefixes (e.g.
  ``["auth.", "admin.", "dlp."]``). When set, only events whose
  ``event_type`` starts with one of the listed prefixes are
  delivered. NULL/empty means "deliver everything" — matches the
  pre-M07 firehose behaviour.
- ``auth_header_name`` + ``auth_header_value``: optional Bearer-style
  auth (Splunk HEC: ``Authorization: Splunk <token>``; Datadog:
  ``DD-API-KEY``). Value stored Fernet-wrapped at the model layer
  so an audit-table dump never carries plaintext SIEM API keys.

Revision ID: 0157
Revises: 0156
Create Date: 2026-05-02 15:10:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0157"
down_revision: Union[str, None] = "0156"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "audit_destinations",
        sa.Column(
            "kind",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'generic'"),
        ),
    )
    # CHECK constraint enforces the supported set. Adding a new kind
    # in code requires a dedicated migration to widen the constraint,
    # forcing the operator-facing UI, docs, tests, and worker-side
    # dispatcher to land in lockstep.
    op.create_check_constraint(
        "ck_audit_destinations_kind",
        "audit_destinations",
        "kind IN ('generic', 'splunk_hec', 'elastic_ecs')",
    )
    op.add_column(
        "audit_destinations",
        sa.Column(
            "event_filter",
            sa.JSON,
            nullable=True,
        ),
    )
    op.add_column(
        "audit_destinations",
        sa.Column(
            "auth_header_name",
            sa.String(length=64),
            nullable=True,
        ),
    )
    op.add_column(
        "audit_destinations",
        sa.Column(
            "auth_header_value",
            sa.String(length=2048),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_audit_destinations_kind",
        "audit_destinations",
        type_="check",
    )
    op.drop_column("audit_destinations", "auth_header_value")
    op.drop_column("audit_destinations", "auth_header_name")
    op.drop_column("audit_destinations", "event_filter")
    op.drop_column("audit_destinations", "kind")
