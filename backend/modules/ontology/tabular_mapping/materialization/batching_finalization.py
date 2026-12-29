"""Finalization callbacks for the bounded row writer."""

from __future__ import annotations

import logging
from typing import Any

from backend.models.base import utcnow
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_staging import (
    finalize_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series import (
    _ensure_stage_tables,
    finalize_time_series_property_ref_stage,
    publish_time_series_source_ref_coverage,
)
from backend.modules.ontology.timeseries.cache_completion import (
    CacheSourceSuperseded,
    record_cache_completion,
    record_cache_superseded,
)
from backend.modules.ontology.timeseries.cache_write import rebuild_cache_for_mapping

logger = logging.getLogger(__name__)


def finalize_time_series_outputs(writer: Any, *, failure_count: int) -> None:
    """Finish checkpointed cache work before constructing terminal outputs.

    Stage timings are not persisted here. That write updates the run row on
    the work connection, and no fence follows until completion's first
    checkpoint, which persists the same cumulative snapshot anyway. Holding
    the row that long made every progress and heartbeat write in between
    wait out its lock timeout: 15 s on every run, however small.
    """
    if failure_count == 0:
        writer.finalize_time_series_refs()
        writer.publish_time_series_coverage()
        writer.build_time_series_cache()


def finalize_time_series_refs(writer: Any) -> None:
    if writer.validation.aggregation != "time_series":
        return
    if (
        writer._time_series_ref_stage is not None
        and writer.session.get_bind().dialect.name == "postgresql"
    ):
        _ensure_stage_tables(
            writer.session,
            properties=writer.validation.time_series_properties,
            stage=writer._time_series_ref_stage,
            stage_timings_sec=writer.stage_timings_sec,
        )
    writer._time(
        "time_series_property_ref_cleanup",
        lambda: finalize_time_series_property_ref_stage(
            writer.session,
            mapping=writer.mapping,
            datatable=writer.datatable,
            run=writer.run,
            validation=writer.validation,
            tenant_id=writer.tenant_id,
            stage=writer._time_series_ref_stage,
            stage_timings_sec=writer.stage_timings_sec,
        ),
    )


def build_time_series_cache(writer: Any) -> None:
    """Build published timelines within the materialization worker lifecycle.

    Worker checkpoints fence and commit completed cache pages. Cancellation,
    lease loss and build failures propagate to its persisted terminal state.
    Transactional callers retain savepoint isolation and propagate failures.
    """

    if writer.validation.aggregation != "time_series":
        return

    checkpoint = getattr(writer, "phase_checkpoint", None)
    progress = getattr(writer, "progress_callback", None)

    def _build() -> None:
        def build(page_checkpoint=None):
            return rebuild_cache_for_mapping(
                writer.session,
                mapping_id=writer.mapping.id,
                tenant_id=writer.tenant_id,
                now=utcnow(),
                checkpoint=page_checkpoint,
                progress=progress,
            )

        if checkpoint is not None:
            # Release parent/run-row locks before progress uses its side session.
            # Every later commit goes through the same worker lease fence.
            checkpoint()
            result = build(lambda *_: checkpoint())
        else:
            # Retain the caller's transaction and propagate failure. A cache
            # savepoint must never turn incomplete materialization into success.
            with writer.session.begin_nested():
                result = build()
        try:
            record_cache_completion(
                writer.session, mapping=writer.mapping, run=writer.run, result=result
            )
        except CacheSourceSuperseded as superseded:
            # A feed that commits faster than a run finishes must not fail
            # every run here and keep none of its outputs.
            # Entity, relationship and reference outputs are exact for the
            # pinned snapshot. The fast-read proof is impossible: readers serve
            # only the live transaction's cache rows, which this build may have
            # written from the newer source. The newer transaction's run,
            # queued by freshness, certifies them.
            record_cache_superseded(writer.run, superseded)
            logger.warning(
                "Time-series cache for mapping %s not certified: source moved to %s",
                writer.mapping.id,
                superseded.live_transaction_id,
            )
            if checkpoint is not None:
                checkpoint()
            return
        if checkpoint is not None:
            # The proof is on the run row. Left uncommitted, it makes the next
            # progress writes wait out their timeout: 10 s on every small run.
            checkpoint()
        logger.info(
            "Time-series cache: %s rows, %s observations, %s refs without rows (mapping %s)",
            result.rows_written,
            result.observations,
            result.refs_without_rows,
            writer.mapping.id,
        )

    writer._time("time_series_cache_build", _build)


def publish_time_series_coverage(writer: Any) -> None:
    if writer.validation.aggregation != "time_series":
        return
    writer._time(
        "time_series_source_ref_coverage",
        lambda: publish_time_series_source_ref_coverage(
            writer.session,
            mapping=writer.mapping,
            run=writer.run,
            tenant_id=writer.tenant_id,
            stage=writer._time_series_ref_stage,
            stage_timings_sec=writer.stage_timings_sec,
        ),
    )
    writer._time_series_ref_stage = None


def finalize_relationship_bundles(writer: Any, result: Any) -> None:
    scratch = writer.scratch
    if result.relationship_ledger_mode != "bundled" or scratch is None:
        return
    writer._time(
        "relationship_bundle_finalize",
        lambda: finalize_relationship_bundle_observations(
            writer.session,
            run_id=writer.run.id,
            generation=scratch.generation,
            tenant_id=writer.tenant_id,
            project_id=writer.mapping.project_id,
            project_branch_id=writer.projection_envelope.project_branch_id,
            mapping_id=writer.mapping.id,
            progress_callback=writer.progress_callback,
        ),
    )
    if writer.phase_checkpoint is not None:
        writer._time("phase_commit.relationship_bundles", writer.phase_checkpoint)


__all__ = [
    "finalize_relationship_bundles",
    "build_time_series_cache",
    "finalize_time_series_refs",
    "publish_time_series_coverage",
]
