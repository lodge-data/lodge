"""backfill lineage from historical pipeline_audit rows

Revision ID: 0046
Revises: 0045
Create Date: 2026-04-18 18:30:00.000000

Data-only migration: walks existing ``pipeline_audit`` rows for the
two reliably-typed signals (entity_extraction create/merge,
drive_sync processed) and emits the corresponding ``asset_edges`` +
``pipeline_run_outputs`` rows. Idempotent via both tables' dedup
keys — safe to re-run and safe to run before or after any live
path starts emitting.
"""

from __future__ import annotations

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

revision: str = "0046"
down_revision: Union[str, None] = "0045"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger(__name__)


def upgrade() -> None:
    from backend.scripts.backfills.backfill_pipeline_audit import backfill_pipeline_audit

    bind = op.get_bind()
    # If the edge / run_output tables haven't been created yet for any
    # reason, skip cleanly rather than crashing a schema migration.
    inspector = sa.inspect(bind)
    if not (inspector.has_table("asset_edges") and inspector.has_table("pipeline_run_outputs")):
        return

    session = Session(bind=bind)
    try:
        counts = backfill_pipeline_audit(session)
        session.commit()
        logger.info(
            "backfill_pipeline_audit: "
            "entity_edges=%d entity_run_outputs=%d "
            "document_run_outputs=%d skipped=%d",
            counts["entity_edges"],
            counts["entity_run_outputs"],
            counts["document_run_outputs"],
            counts["skipped"],
        )
    finally:
        session.close()


def downgrade() -> None:
    # Data migration — no down. Rolling back would require tracking
    # which edges and run_outputs were emitted by THIS migration vs.
    # the live path, which isn't recorded. Leaving the rows in place
    # is safe.
    pass
