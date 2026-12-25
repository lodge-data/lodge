"""Bounded persistence for row-derived materialization state."""

from __future__ import annotations

import json
import logging
import resource
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from time import process_time
from typing import TYPE_CHECKING, Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.assets.edges import EmitterEnvelope
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.relationship_contributions.service import (
    flush_relationship_contribution_updates,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.batching_finalization import (
    build_time_series_cache as _build_time_series_cache,
)
from backend.modules.ontology.tabular_mapping.materialization.batching_finalization import (
    finalize_relationship_bundles as _finalize_relationship_bundles,
)
from backend.modules.ontology.tabular_mapping.materialization.batching_finalization import (
    finalize_time_series_refs as _finalize_time_series_refs,
)
from backend.modules.ontology.tabular_mapping.materialization.batching_finalization import (
    publish_time_series_coverage as _publish_time_series_coverage,
)
from backend.modules.ontology.tabular_mapping.materialization.inserts import (
    persist_materialized_row_inserts,
)
from backend.modules.ontology.tabular_mapping.materialization.postprocessing import (
    ensure_materialized_property_definitions,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    FencedSideWrite,
    PhaseCheckpoint,
    ProgressCallback,
    add_stage_sample,
    add_stage_timing,
    record_nested_stage_timings,
    report_progress,
    stage_timings_payload,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.property_batching import (
    drain_set_based_property_provenance,
    record_property_provenance_summary,
)
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    write_tabular_entity_lineage,
    write_tabular_entity_lineage_from_contributions,
    write_tabular_property_provenance,
    write_tabular_property_provenance_set_based,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_batching import (
    drain_relationship_batch as _drain_relationship_batch,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_staging import (
    stage_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.relationships import (
    _bulk_update_relationship_projection_columns,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_RELATIONSHIP_KEY,
    RunScratch,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.time_series import (
    TimeSeriesRefStage,
    prepare_time_series_property_ref_stage,
    write_time_series_property_refs_batch,
)

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.affected_scope import (
        AffectedRowScope,
    )
    from backend.modules.ontology.tabular_mapping.materialization.resume import (
        RowCursorRecorder,
    )

logger = logging.getLogger(__name__)

#: ru_maxrss is bytes on macOS, kilobytes on Linux.
_MAXRSS_TO_MB = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024


def _max_rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * _MAXRSS_TO_MB


#: Rows buffered between drains; kept large enough to amortize fenced commits
#: while retaining only slim value dicts.
DEFAULT_ROW_WRITE_BATCH_SIZE = 10_000

# Relationship aggregation has already persisted the entity rows in its first
# pass.  Its second pass buffers only compact bundle observations and run-key
# facts, so a larger window removes fixed lease/COPY/commit costs without
# retaining the source table or any ORM objects in the worker.
RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE = 100_000


@dataclass
class MaterializedRowBatchWriter:
    """Persist and release heavyweight row state at a fixed cadence."""

    session: Session
    mapping: TabularOntologyMapping
    datatable: DataTable
    run: TabularOntologyMaterializationRun
    validation: MappingValidation
    tenant_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    projection_envelope: ProjectionEnvelope
    relationship_projection_envelope: ProjectionEnvelope
    property_provenance_emitter: dict[str, Any]
    stage_timings_sec: dict[str, float]
    rows_total: int
    progress_callback: ProgressCallback | None = None
    phase_checkpoint: PhaseCheckpoint | None = None
    fenced_side_write: FencedSideWrite | None = None
    # Present only when the run is resume-capable AND fenced phase commits
    # exist: the cursor row must commit atomically with the batch it
    # describes, or it could claim rows whose outputs rolled back.
    cursor_recorder: RowCursorRecorder | None = None
    lineage_emitter: EmitterEnvelope = field(default_factory=EmitterEnvelope)
    defer_entity_lineage: bool = False
    set_based_property_provenance: bool = False
    scratch: RunScratch | None = None
    affected_scope: AffectedRowScope | None = None
    _time_series_ref_stage: TimeSeriesRefStage | None = field(default=None, init=False)
    _reported_time_series_start: bool = False
    _reported_property_provenance_start: bool = False
    _durable_rows: int = 0

    def prepare(self) -> None:
        ensure_materialized_property_definitions(
            self.session,
            mapping=self.mapping,
            validation=self.validation,
            tenant_id=self.tenant_id,
            actor_id=self.actor_id,
        )
        if self.validation.aggregation == "time_series":
            self._time_series_ref_stage = prepare_time_series_property_ref_stage(
                self.session,
                mapping=self.mapping,
                tenant_id=self.tenant_id,
                scratch=self.scratch,
                validation=self.validation,
                stage_timings_sec=self.stage_timings_sec,
                affected_scope=self.affected_scope,
            )

    def finalize_time_series_refs(self) -> None:
        _finalize_time_series_refs(self)

    def publish_time_series_coverage(self) -> None:
        _publish_time_series_coverage(self)

    def build_time_series_cache(self) -> None:
        _build_time_series_cache(self)

    def finalize_relationship_bundles(self, result: MaterializedRows) -> None:
        """Publish complete run-scoped bundles after every drain is durable."""
        _finalize_relationship_bundles(self, result)
        if result.relationship_ledger_mode == "bundled" and self.scratch is not None:
            result.relationship_count = self.scratch.count_keys(KIND_RELATIONSHIP_KEY)

    def drain(self, result: MaterializedRows) -> None:
        """Persist one complete batch, checkpoint it, then release its buffers."""

        if not result.has_pending_writes():
            return

        report_progress(
            self.progress_callback,
            "persisting_entities",
            self._durable_rows,
            self.rows_total,
        )
        batch_items = len(result.materialized_entities)
        started = start_stage()
        cpu_started = process_time()
        scratch = self.scratch
        stage_bundles = (
            result.relationship_ledger_mode == "bundled"
            and scratch is not None
            and bool(result.pending_tabular_relationship_bundle_values)
        )
        property_contribution_ids = (
            [item["id"] for item in result.pending_tabular_contribution_values]
            + [item.id for item in result.pending_tabular_contributions]
            + [item[0].id for item in result.pending_entity_property_provenance]
        )
        if stage_bundles:
            assert scratch is not None
            self._time(
                "relationship_bundle_scratch_write",
                lambda: stage_relationship_bundle_observations(
                    self.session,
                    result.pending_tabular_relationship_bundle_values,
                    run_id=self.run.id,
                    generation=scratch.generation,
                ),
                items=len(result.pending_tabular_relationship_bundle_values),
            )
        result.verify_unchanged_outputs = not bool(
            (self.run.execution_options or {}).get("force_rebuild")
        )
        nested_timings = persist_materialized_row_inserts(
            self.session,
            result,
            progress_callback=self.progress_callback,
            fenced_side_write=self.fenced_side_write,
            persist_bundles=not stage_bundles,
        )
        self._add_elapsed(
            "persist_row_inserts",
            started,
            cpu_started=cpu_started,
            items=batch_items,
        )
        record_nested_stage_timings(self.stage_timings_sec, "persist_row_inserts", nested_timings)

        if result.pending_relationship_contribution_updates:
            self._time(
                "relationship_contribution_updates",
                lambda: flush_relationship_contribution_updates(
                    self.session,
                    result.pending_relationship_contribution_updates,
                ),
                items=len(result.pending_relationship_contribution_updates),
            )
        if not self.defer_entity_lineage:
            if result.pending_run_entities:
                self._time(
                    "entity_lineage_write",
                    lambda: write_tabular_entity_lineage_from_contributions(
                        self.session,
                        run=self.run,
                        entity_type=self.validation.entity_type,
                        emitter=self.lineage_emitter,
                        contribution_ids=[
                            row["contribution_id"] for row in result.pending_run_entities
                        ],
                    ),
                    items=len(result.pending_run_entities),
                )
            if result.pending_entity_lineage:
                self._time(
                    "entity_lineage_write",
                    lambda: write_tabular_entity_lineage(
                        self.session,
                        pending=result.pending_entity_lineage,
                    ),
                    items=len(result.pending_entity_lineage),
                )
        new_relationship_ids = {
            relationship.id for relationship in result.pending_new_relationships
        } | {
            value["id"]
            for value in result.pending_new_relationship_values
            if value.get("id") is not None
        }
        if result.relationship_ledger_mode == "bundled":
            new_relationship_ids.update(
                relationship_id
                for bundle in result.pending_tabular_relationship_bundle_values
                for relationship_id in bundle["relationship_ids"]
            )
        result.mark_new_relationship_ids(new_relationship_ids)
        existing_relationship_ids = result.pending_relationship_ids - new_relationship_ids
        if existing_relationship_ids:
            self._time(
                "relationship_projection_columns",
                lambda: _bulk_update_relationship_projection_columns(
                    self.session,
                    tenant_id=self.tenant_id,
                    relationship_ids=existing_relationship_ids,
                    projection_envelope=self.relationship_projection_envelope,
                ),
                items=len(existing_relationship_ids),
            )

        property_write_summary = None
        property_provenance_items = len(result.pending_entity_property_provenance) + len(
            result.pending_relationship_property_provenance
        )
        if (
            self.set_based_property_provenance
            and self.validation.property_provenance_mode == "property"
            and property_contribution_ids
        ):
            if not self._reported_property_provenance_start:
                report_progress(
                    self.progress_callback,
                    "writing_property_provenance",
                    0,
                    self.rows_total,
                )
                self._reported_property_provenance_start = True
            property_write_summary = drain_set_based_property_provenance(
                self.session,
                mapping=self.mapping,
                datatable=self.datatable,
                run=self.run,
                validation=self.validation,
                tenant_id=self.tenant_id,
                projection_envelope=self.projection_envelope,
                relationship_projection_envelope=self.relationship_projection_envelope,
                emitter=self.property_provenance_emitter,
                contribution_ids=property_contribution_ids,
                result=result,
                timed=self._time,
                set_based_writer=write_tabular_property_provenance_set_based,
            )
            report_progress(
                self.progress_callback,
                "writing_property_provenance",
                min(result.row_count, self.rows_total),
                self.rows_total,
            )
        elif self.validation.property_provenance_mode == "property" and property_provenance_items:
            if not self._reported_property_provenance_start:
                report_progress(
                    self.progress_callback,
                    "writing_property_provenance",
                    0,
                    self.rows_total,
                )
                self._reported_property_provenance_start = True
            self._time(
                "property_provenance_write",
                lambda: write_tabular_property_provenance(
                    self.session,
                    mapping=self.mapping,
                    datatable=self.datatable,
                    run=self.run,
                    validation=self.validation,
                    tenant_id=self.tenant_id,
                    entity_projection_envelope=self.projection_envelope,
                    relationship_projection_envelope=self.relationship_projection_envelope,
                    property_provenance_emitter=self.property_provenance_emitter,
                    pending_entity_property_provenance=(result.pending_entity_property_provenance),
                    pending_relationship_property_provenance=(
                        result.pending_relationship_property_provenance
                    ),
                ),
                items=property_provenance_items,
            )
            report_progress(
                self.progress_callback,
                "writing_property_provenance",
                min(result.row_count, self.rows_total),
                self.rows_total,
            )

        if self.validation.aggregation == "time_series" and not self._reported_time_series_start:
            report_progress(
                self.progress_callback,
                "writing_time_series_refs",
                0,
                self.rows_total,
            )
            self._reported_time_series_start = True
        if self.validation.aggregation == "time_series" and result.materialized_entities:
            self._time(
                "time_series_property_refs",
                lambda: write_time_series_property_refs_batch(
                    self.session,
                    mapping=self.mapping,
                    datatable=self.datatable,
                    run=self.run,
                    validation=self.validation,
                    tenant_id=self.tenant_id,
                    materialized_entities=result.materialized_entities,
                    stage=self._time_series_ref_stage,
                    stage_timings_sec=self.stage_timings_sec,
                ),
                items=len(result.materialized_entities),
            )
        if self.validation.aggregation == "time_series":
            report_progress(
                self.progress_callback,
                "writing_time_series_refs",
                min(result.row_count, self.rows_total),
                self.rows_total,
            )

        scratch_items = result.pending_scratch_item_count()
        if scratch_items:
            self._time("run_scratch_write", result.flush_scratch, items=scratch_items)
        if property_write_summary is not None:
            record_property_provenance_summary(self.session, self.run, property_write_summary)
        self._persist_stage_timings()
        if self.phase_checkpoint is not None:
            recorder = self.cursor_recorder
            if recorder is not None:
                self._time("resume_cursor_write", lambda: recorder.record(result))
            self._time("phase_commit.row_outputs", self.phase_checkpoint)
        self._durable_rows = min(result.row_count, self.rows_total)
        report_progress(
            self.progress_callback,
            "persisting_entities",
            self._durable_rows,
            self.rows_total,
        )
        result.clear_pending_writes()

    def drain_relationship_batch(self, result: MaterializedRows) -> None:
        """Durably stage one aggregate relationship window."""

        _drain_relationship_batch(self, result)

    def _persist_stage_timings(self) -> None:
        """Persist cumulative timings on the work connection before its fenced commit.

        Keep best-effort telemetry in a savepoint so errors cannot abort output
        writes. A separate session would contend for the worker's bounded pool.
        """

        lease_token = self.run.lease_token
        if lease_token is None:
            # Synchronous callers do not own a durable-run lease. There is no
            # fence to satisfy and the terminal run row receives the final
            # timing payload through the normal completion path.
            return
        timing_payload = stage_timings_payload(self.stage_timings_sec)
        timing_payload["at"] = utcnow().isoformat()
        payload = json.dumps(timing_payload)
        try:
            # A database error aborts a PostgreSQL transaction even when
            # Python catches it. Keep best-effort telemetry inside a
            # savepoint so its failure cannot poison the materialization.
            with self.session.begin_nested():
                self.session.execute(
                    text(
                        "UPDATE tabular_ontology_materialization_runs "
                        "SET execution_options = jsonb_set("
                        "coalesce(execution_options, '{}'::jsonb), "
                        "'{stage_timings}', cast(:payload as jsonb)) "
                        "WHERE id = :run_id AND lease_token = :lease_token"
                    ),
                    {
                        "payload": payload,
                        "run_id": self.run.id,
                        "lease_token": lease_token,
                    },
                )
        except Exception:  # noqa: BLE001 - telemetry must never fail the batch
            # Telemetry loss must not fail the materialization batch.
            logger.warning("run %s stage timing write failed", self.run.id, exc_info=True)

    def persist_stage_timings(self) -> None:
        """Persist the current cumulative timing snapshot before a phase commit."""

        self._persist_stage_timings()

    def _time(
        self,
        name: str,
        operation: Callable[[], Any],
        *,
        items: int | None = None,
    ) -> None:
        started = start_stage()
        cpu_started = process_time()
        rss_before_mb = _max_rss_mb()
        operation()
        self._add_elapsed(name, started, cpu_started=cpu_started, items=items)
        # Attribute large high-water memory jumps to the drain step.
        rss_after_mb = _max_rss_mb()
        if rss_after_mb - rss_before_mb > 512:
            logger.warning(
                "materialization drain step %s grew max RSS by %.0fMB (%.0fMB -> %.0fMB)",
                name,
                rss_after_mb - rss_before_mb,
                rss_before_mb,
                rss_after_mb,
            )

    def _add_elapsed(
        self,
        name: str,
        started: float,
        *,
        cpu_started: float | None = None,
        items: int | None = None,
    ) -> None:
        add_stage_sample(
            self.stage_timings_sec,
            name,
            started,
            cpu_started_at=cpu_started,
            items=items,
        )

    def _add_seconds(
        self,
        name: str,
        elapsed: float,
        *,
        cpu_seconds: float | None = None,
        items: int | None = None,
    ) -> None:
        add_stage_timing(
            self.stage_timings_sec,
            name,
            elapsed,
            cpu_seconds=cpu_seconds,
            items=items,
        )


__all__ = [
    "DEFAULT_ROW_WRITE_BATCH_SIZE",
    "RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE",
    "MaterializedRowBatchWriter",
]
