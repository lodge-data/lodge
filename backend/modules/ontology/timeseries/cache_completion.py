"""Durable proof that every published time-series reference has a fast read."""

from __future__ import annotations

from dataclasses import asdict

from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.timeseries.cache_write import CacheBuildResult

CACHE_COMPLETION = "time_series_cache_completion"
#: Recorded instead of ``CACHE_COMPLETION`` on a run whose source moved to a
#: newer transaction before it could be certified (``CacheSourceSuperseded``).
CACHE_SUPERSEDED = "time_series_cache_superseded"


class CacheSourceSuperseded(ValueError):
    """The source table moved to a newer transaction while the run materialized.

    Fast reads serve only cache rows of the table's live transaction, so no
    proof can be recorded for the run's pinned snapshot. The run's other
    outputs remain exact for that snapshot; the materialization path completes
    without the proof and freshness queues the newer transaction.
    """

    def __init__(self, live_transaction_id: object) -> None:
        super().__init__("Time-series cache input changed during materialization")
        self.live_transaction_id = live_transaction_id


def cache_completion_current(
    mapping: TabularOntologyMapping, run: TabularOntologyMaterializationRun | None
) -> bool:
    if (mapping.mapping_config or {}).get("aggregation") != "time_series":
        return True
    if run is None:
        return False
    proof = (run.execution_options or {}).get(CACHE_COMPLETION)
    return bool(
        isinstance(proof, dict)
        and proof.get("version") == 1
        and proof.get("mapping_id") == str(mapping.id)
        and proof.get("mapping_fingerprint") == mapping_content_fingerprint(mapping)
        and proof.get("source_transaction_id") == str(run.source_transaction_id)
        and proof.get("schema_fingerprint") == run.schema_fingerprint
        and proof.get("complete") is True
    )


def record_cache_completion(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    run: TabularOntologyMaterializationRun,
    result: CacheBuildResult,
) -> None:
    result.require_complete()
    if result.refs_checked and result.source_transaction_id is None:
        raise ValueError("Time-series fast reads require an immutable source transaction")
    if (run.mapping_id, run.datatable_id, run.project_id, run.tenant_id) != (
        mapping.id,
        mapping.datatable_id,
        mapping.project_id,
        mapping.tenant_id,
    ) or run.project_branch_id != mapping.project_branch_id:
        raise ValueError("Time-series cache completion is outside the materialization scope")
    # Select the column, bypassing the identity map retained across worker commits.
    current_transaction = session.exec(
        select(DataTable.live_transaction_id).where(DataTable.id == mapping.datatable_id)
    ).one()
    if current_transaction != run.source_transaction_id or (
        result.refs_checked and result.source_transaction_id != run.source_transaction_id
    ):
        raise CacheSourceSuperseded(current_transaction)
    run.execution_options = {
        **(run.execution_options or {}),
        CACHE_COMPLETION: {
            **asdict(result),
            "version": 1,
            "complete": True,
            "mapping_id": str(mapping.id),
            "mapping_fingerprint": mapping_content_fingerprint(mapping),
            "source_transaction_id": str(run.source_transaction_id),
            "schema_fingerprint": run.schema_fingerprint,
            "verified_at": utcnow().isoformat(),
        },
    }
    session.add(run)


def record_cache_superseded(
    run: TabularOntologyMaterializationRun, superseded: CacheSourceSuperseded
) -> None:
    live = superseded.live_transaction_id
    run.execution_options = {
        **(run.execution_options or {}),
        CACHE_SUPERSEDED: {
            "live_transaction_id": str(live) if live is not None else None,
            "recorded_at": utcnow().isoformat(),
        },
    }
