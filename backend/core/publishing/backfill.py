"""Emit lineage edges for pre-existing publications.

Run once after lineage-edge emission is enabled to fill the
``asset_edges`` rows that newer publish() calls now write
automatically. Idempotent — can be re-run safely (the edge dedup key
skips rows already in place).

Called from an Alembic data migration so staging + production run it
without an ops step. Also callable as a CLI for local backfills:

    python -m backend.scripts.backfill_publication_edges
"""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.core.publishing.service import resolve_source_kind
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge


def backfill_publication_edges(session: Session) -> dict[str, int]:
    """Walk every ``PublishedDataset`` and emit missing lineage edges.

    Returns a counters dict: ``{"source_edges": N, "derived_edges": M,
    "skipped_unknown_source_type": K}``. Useful for logging + tests.
    """
    counts = {"source_edges": 0, "derived_edges": 0, "skipped": 0}
    rows = list(session.scalars(select(PublishedDataset)).all())
    for row in rows:
        counts_for_row = _backfill_one(session, row)
        counts["source_edges"] += counts_for_row["source_edges"]
        counts["derived_edges"] += counts_for_row["derived_edges"]
        counts["skipped"] += counts_for_row["skipped"]
    return counts


def _backfill_one(session: Session, row: PublishedDataset) -> dict[str, int]:
    """Emit both lineage edges for a single publication.

    ``publishes`` edge requires a resolvable ``source_kind`` + a
    ``source_id``; unknown source types are counted as ``skipped``.
    The ``derived_from`` edge is independent — its endpoints are both
    ``published_datasets``, so it fires even when the ``publishes``
    edge can't be emitted.
    """
    out = {"source_edges": 0, "derived_edges": 0, "skipped": 0}
    project = session.get(Project, row.project_id)
    tenant_id = row.tenant_id if row.tenant_id is not None else (
        project.tenant_id if project is not None else None
    )
    if tenant_id is None:
        out["skipped"] = 1
        return out

    source_kind = (
        resolve_source_kind(session, row.source_type, row.source_id)
        if row.source_id is not None
        else None
    )
    if source_kind is not None and row.source_id is not None:
        record_edge(
            session,
            upstream_kind=source_kind,
            upstream_id=row.source_id,
            downstream_kind=AssetKind.PUBLISHED_DATASET,
            downstream_id=row.id,
            edge_type="publishes",
            created_by=row.published_by,
            tenant_id=tenant_id,
            edge_metadata={"publication_label": row.label},
        )
        out["source_edges"] = 1
    else:
        out["skipped"] = 1

    if row.parent_publication_id is not None:
        # Parent must exist; defensive guard against stale rows where
        # the parent was hard-deleted before the FK was in place.
        parent_exists = session.scalar(
            select(col(PublishedDataset.id)).where(
                col(PublishedDataset.id) == row.parent_publication_id
            )
        )
        if parent_exists is not None:
            record_edge(
                session,
                upstream_kind=AssetKind.PUBLISHED_DATASET,
                upstream_id=row.parent_publication_id,
                downstream_kind=AssetKind.PUBLISHED_DATASET,
                downstream_id=row.id,
                edge_type="derived_from",
                created_by=row.published_by,
                tenant_id=tenant_id,
            )
            out["derived_edges"] = 1
    return out
