"""Emit lineage edges + run outputs for historical pipeline runs.

Pipelines predate PR 3.3's worker instrumentation, so the only record
of "this run produced this asset" lives in ``pipeline_audit`` rows.
This helper walks those rows for the two signals that are reliably
typed and emits the matching ``asset_edges`` + ``pipeline_run_outputs``.
Idempotent via both tables' dedup keys, so re-running is safe.

Reliable signals today:

- ``pipeline_type='entity_extraction'`` with ``action IN ('create',
  'merge')`` — ``item_id`` is the entity UUID; ``details.document_id``
  is the source document. Emits ``document → entity`` edge + run
  output.
- ``pipeline_type='drive_sync'`` with ``action='processed'`` —
  ``details.document_id`` is the document written by the sync.
  Emits a run output (no upstream edge — the sync ingests from
  external sources we don't model as assets).

Speculative signals we deliberately skip:

- ``skipped`` / ``failed`` — item didn't produce an asset.
- ``relationship`` — between two entities but schema doesn't include
  the peer's id reliably.
- ``dedup_merge`` — entity-to-entity collapse; source of truth is the
  dedup logic, not the audit row.

Run via the Alembic 0046 data migration on upgrade, or manually:

    python -m backend.scripts.backfills.backfill_pipeline_audit
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Iterable

from sqlmodel import Session, col, select

from backend.models.pipelines.pipeline_runs import PipelineAuditEntry, PipelineRun
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge, record_run_output

logger = logging.getLogger(__name__)

_ENTITY_CREATE_ACTIONS = {"create", "merge"}


def backfill_pipeline_audit(session: Session) -> dict[str, int]:
    """Walk ``pipeline_audit`` rows and emit missing lineage data.

    Returns counters suitable for logging.
    """
    counts = {
        "entity_edges": 0,
        "entity_run_outputs": 0,
        "document_run_outputs": 0,
        "skipped": 0,
    }
    _backfill_entity_extraction(session, counts)
    _backfill_drive_sync(session, counts)
    return counts


def _iter_audit(
    session: Session,
    *,
    pipeline_type: str,
    actions: Iterable[str],
) -> Iterable[tuple[PipelineAuditEntry, PipelineRun]]:
    stmt = (
        select(PipelineAuditEntry, PipelineRun)
        .join(PipelineRun, col(PipelineAuditEntry.run_id) == col(PipelineRun.id))
        .where(col(PipelineRun.pipeline_type) == pipeline_type)
        .where(col(PipelineAuditEntry.action).in_(list(actions)))
    )
    for pair in session.execute(stmt).all():
        yield pair.PipelineAuditEntry, pair.PipelineRun


def _backfill_entity_extraction(session: Session, counts: dict[str, int]) -> None:
    for entry, run in _iter_audit(
        session,
        pipeline_type="entity_extraction",
        actions=_ENTITY_CREATE_ACTIONS,
    ):
        entity_id = _coerce_uuid(entry.item_id)
        if entity_id is None:
            counts["skipped"] += 1
            continue
        details = entry.details or {}
        doc_id = _coerce_uuid(details.get("document_id"))
        # Always record the run → entity output, even without a doc id.
        record_run_output(
            session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.ENTITY,
            asset_id=entity_id,
            tenant_id=run.tenant_id,
        )
        counts["entity_run_outputs"] += 1
        if doc_id is not None:
            record_edge(
                session,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=doc_id,
                downstream_kind=AssetKind.ENTITY,
                downstream_id=entity_id,
                edge_type="produces",
                tenant_id=run.tenant_id,
                edge_metadata={"action": entry.action},
            )
            counts["entity_edges"] += 1


def _backfill_drive_sync(session: Session, counts: dict[str, int]) -> None:
    for entry, run in _iter_audit(
        session,
        pipeline_type="drive_sync",
        actions=("processed",),
    ):
        details = entry.details or {}
        doc_id = _coerce_uuid(details.get("document_id"))
        if doc_id is None:
            counts["skipped"] += 1
            continue
        record_run_output(
            session,
            pipeline_run_id=run.id,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc_id,
            tenant_id=run.tenant_id,
        )
        counts["document_run_outputs"] += 1


def _coerce_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        parsed: uuid.UUID = value
    else:
        try:
            parsed = uuid.UUID(str(value))
        except (ValueError, AttributeError):
            return None
    # Treat the nil UUID as a sentinel value — occasionally producers
    # serialize a "no-id" placeholder as 00000000-… and we don't want
    # to emit edges pointing at a fictional asset.
    if parsed.int == 0:
        return None
    return parsed


if __name__ == "__main__":  # pragma: no cover
    import sys

    from backend.core.db.session import get_session

    logging.basicConfig(level=logging.INFO)
    with get_session() as s:
        result = backfill_pipeline_audit(s)
        s.commit()
    print(result)
    sys.exit(0)
