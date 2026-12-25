"""Restrict transform operation_kind to 'code'.

The legacy managed transform operation kinds (geocoding, web_enrichment,
ai_agent) and the network_mapping projection operation were deleted from
the backend; ``code`` (sql/python/notebook source transforms) is the only
operation kind the registry, validators, and executors know.

``NOT VALID``: legacy rows may still carry a removed operation_kind (data
teardown is out of scope for this cut). Enforcing on new writes only keeps
the deploy safe while guaranteeing no new legacy-kind row can be written.
The ``managed_provider_cache``/``managed_provider_evidence`` tables and
``network_mappings.source_transform_id`` are intentionally left untouched.

Revision ID: 0348
Revises: 0347
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0348"
down_revision: Union[str, None] = "0347"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_transform_operation_kind", "transforms", type_="check")
    op.execute(
        "ALTER TABLE transforms "
        "ADD CONSTRAINT ck_transform_operation_kind "
        "CHECK (operation_kind IN ('code')) NOT VALID"
    )


def downgrade() -> None:
    op.drop_constraint("ck_transform_operation_kind", "transforms", type_="check")
    op.create_check_constraint(
        "ck_transform_operation_kind",
        "transforms",
        "operation_kind IN ('code', 'geocoding', 'web_enrichment', 'network_mapping', 'ai_agent')",
    )
