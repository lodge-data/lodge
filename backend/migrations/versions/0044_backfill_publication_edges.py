"""backfill asset_edges for existing publications

Revision ID: 0044
Revises: 0043
Create Date: 2026-04-18 17:45:00.000000

Data-only migration: walks every existing ``published_datasets`` row
and emits the matching lineage edges. Idempotent via the ``asset_edges``
dedup key, so re-running (or running a second time after new
publications have been recorded by the live path) is a no-op on
rows that already have their edge.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: Union[str, None] = "0043"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger(__name__)


def upgrade() -> None:
    bind = op.get_bind()
    # Guard: if the ``asset_edges`` table hasn't been created yet
    # (shouldn't happen — 0042 precedes this), skip cleanly rather
    # than crashing.
    inspector = sa.inspect(bind)
    if not inspector.has_table("asset_edges") or not inspector.has_table("published_datasets"):
        return

    source_edges = 0
    derived_edges = 0
    skipped = 0
    publications = bind.execute(
        sa.text(
            """
            SELECT id, source_type, source_id, published_by, label, parent_publication_id
            FROM published_datasets
            """
        )
    ).mappings()
    for publication in publications:
        source_kind = _source_kind_for(bind, publication["source_type"], publication["source_id"])
        if source_kind is not None and publication["source_id"] is not None:
            _insert_edge(
                bind,
                upstream_kind=source_kind,
                upstream_id=publication["source_id"],
                downstream_kind="published_dataset",
                downstream_id=publication["id"],
                edge_type="publishes",
                created_by=publication["published_by"],
                edge_metadata={"publication_label": publication["label"]},
            )
            source_edges += 1
        else:
            skipped += 1

        if publication["parent_publication_id"] is not None and _publication_exists(
            bind,
            publication["parent_publication_id"],
        ):
            _insert_edge(
                bind,
                upstream_kind="published_dataset",
                upstream_id=publication["parent_publication_id"],
                downstream_kind="published_dataset",
                downstream_id=publication["id"],
                edge_type="derived_from",
                created_by=publication["published_by"],
            )
            derived_edges += 1

    logger.info(
        "backfill_publication_edges: source_edges=%d derived_edges=%d skipped=%d",
        source_edges,
        derived_edges,
        skipped,
    )


def _source_kind_for(bind, source_type: str, source_id) -> str | None:
    if source_id is None:
        return None
    if source_type == "qualitative":
        return "qualitative_workspace"
    if source_type == "data_analysis":
        return "data_analysis_notebook"
    if source_type == "network":
        exists = bind.execute(
            sa.text("SELECT 1 FROM network_workspaces WHERE id = :source_id"),
            {"source_id": source_id},
        ).first()
        return "network_workspace" if exists is not None else "network_mapping"
    return None


def _publication_exists(bind, publication_id) -> bool:
    return (
        bind.execute(
            sa.text("SELECT 1 FROM published_datasets WHERE id = :publication_id"),
            {"publication_id": publication_id},
        ).first()
        is not None
    )


def _insert_edge(
    bind,
    *,
    upstream_kind: str,
    upstream_id,
    downstream_kind: str,
    downstream_id,
    edge_type: str,
    created_by,
    edge_metadata: dict | None = None,
) -> None:
    bind.execute(
        sa.text(
            """
            INSERT INTO asset_edges (
                id,
                upstream_kind,
                upstream_id,
                downstream_kind,
                downstream_id,
                edge_type,
                edge_metadata,
                created_by
            )
            VALUES (
                :id,
                :upstream_kind,
                :upstream_id,
                :downstream_kind,
                :downstream_id,
                :edge_type,
                CAST(:edge_metadata AS JSONB),
                :created_by
            )
            ON CONFLICT ON CONSTRAINT uq_asset_edge_endpoints_type DO NOTHING
            """
        ),
        {
            "id": uuid.uuid4(),
            "upstream_kind": upstream_kind,
            "upstream_id": upstream_id,
            "downstream_kind": downstream_kind,
            "downstream_id": downstream_id,
            "edge_type": edge_type,
            "edge_metadata": json.dumps(edge_metadata) if edge_metadata else None,
            "created_by": created_by,
        },
    )


def downgrade() -> None:
    # Data migration — no down. Reverting would require knowing which
    # edges were emitted by THIS migration vs. the live publish path,
    # which we don't track. Leaving edges in place is safe.
    pass
