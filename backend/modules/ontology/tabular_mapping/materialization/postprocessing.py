"""Refresh derived entity views after tabular graph writes."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import PROPERTY_TYPE_JSON, PROPERTY_TYPES
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.property_values import ensure_property_definitions
from backend.modules.ontology.property_values.service import (
    sync_property_values_for_entity_ids,
    sync_property_values_for_new_entity_ids,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.completion import (
    EntityProfileMaterializationSummary,
    materialize_tabular_entity_profiles,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    PhaseCheckpoint,
    ProgressCallback,
    add_stage_sample,
    record_stage_timing,
    report_chunked,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.state_ignition import (
    declared_initial_state,
    initialize_operational_states,
)

logger = logging.getLogger(__name__)

# One report — and therefore one cancellation probe — at least this often
# during the finalize stages. Sized so a chunk is seconds of work, not
# minutes. Large enough to avoid rebuilding the same set-based INSERT plan for
# every small slice. Profile consolidation is the widest consumer: a real
# 50,000-entity/6.05M-evidence page exhausted 3 GB of free local disk, while
# exact 10,000-entity pages complete in under a minute with bounded scratch.
_FINALIZE_ENTITY_CHUNK = 10_000


def finalize_materialized_entity_views(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    row_result: MaterializedRows,
    run: TabularOntologyMaterializationRun,
    actor_id: uuid.UUID | None,
    profile_materializer: Any,
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float],
    phase_checkpoint: PhaseCheckpoint | None = None,
    persist_stage_timings: Callable[[], None] | None = None,
) -> EntityProfileMaterializationSummary:
    """Build profiles and operational state after cleanup completes."""

    stage_started = start_stage()
    summary = EntityProfileMaterializationSummary(
        profiles_materialized=0,
        profiles_refreshed=0,
        profiles_reused=0,
        missing_entities=0,
    )
    profile_processed = 0
    large_profile_run = bool(
        ((run.execution_options or {}).get("large_run_policy") or {}).get("large_run")
    )
    profile_total = (
        row_result.entity_count if validation.profile_consolidation_mode != "deferred" else 0
    )
    profile_windows = (
        row_result.entity_id_windows(_FINALIZE_ENTITY_CHUNK, distinct=True) if profile_total else ()
    )
    stored_cursor: str | None = None
    for chunk in profile_windows:
        if large_profile_run:
            stored_cursor = (run.execution_options or {}).get("profile_consolidation_cursor")
            if stored_cursor:
                original_size = len(chunk)
                chunk = [entity_id for entity_id in chunk if str(entity_id) > str(stored_cursor)]
                profile_processed += original_size - len(chunk)
                if not chunk:
                    continue
        report_progress(
            progress_callback, "materializing_profiles", profile_processed, profile_total
        )
        page_started = start_stage()

        def record_profile_stage(stage_name: str, started_at: float, items: int | None) -> None:
            add_stage_sample(stage_timings_sec, stage_name, started_at, items=items)

        chunk_summary = materialize_tabular_entity_profiles(
            session,
            materialized_entity_ids=iter(chunk),
            actor_id=actor_id,
            deferred=validation.profile_consolidation_mode == "deferred",
            profile_materializer=profile_materializer,
            large_run=large_profile_run,
            stage_recorder=record_profile_stage,
            stage_timer=start_stage,
        )
        add_stage_sample(
            stage_timings_sec,
            "entity_profiles.page",
            page_started,
            items=len(chunk),
        )
        summary = EntityProfileMaterializationSummary(
            profiles_materialized=summary.profiles_materialized
            + chunk_summary.profiles_materialized,
            profiles_refreshed=summary.profiles_refreshed + chunk_summary.profiles_refreshed,
            profiles_reused=summary.profiles_reused + chunk_summary.profiles_reused,
            missing_entities=summary.missing_entities + chunk_summary.missing_entities,
        )
        profile_processed += len(chunk)
        if large_profile_run:
            run.execution_options = {
                **(run.execution_options or {}),
                "profile_consolidation_cursor": str(chunk[-1]),
            }
            session.add(run)
        if large_profile_run and phase_checkpoint is not None:
            if persist_stage_timings is not None:
                persist_stage_timings()
            phase_checkpoint()
    report_progress(progress_callback, "materializing_profiles", profile_processed, profile_total)
    record_stage_timing(
        stage_timings_sec,
        "entity_profiles",
        stage_started,
        items=profile_processed,
    )

    # The ETL-to-operations seam. An operational object that lands here with
    # no state row is inert: no state_entered rule can fire for it and nothing
    # is watching it, so the only way to start its lifecycle was for an
    # operator to enumerate its id by hand. Runs last so it only ignites
    # objects whose rows and profiles are already durable.
    stage_started = start_stage()
    state_processed = 0
    ignited = 0
    state_total = (
        row_result.entity_count
        if row_result.entity_count
        and declared_initial_state(
            session,
            project_id=mapping.project_id,
            tenant_id=tenant_id,
            entity_type=validation.entity_type,
        )
        is not None
        else 0
    )
    report_progress(progress_callback, "initializing_object_states", 0, state_total)
    state_windows = (
        row_result.entity_id_windows(_FINALIZE_ENTITY_CHUNK, distinct=True) if state_total else ()
    )
    for chunk in state_windows:
        chunk_ignited = initialize_operational_states(
            session,
            project_id=mapping.project_id,
            tenant_id=tenant_id,
            entity_type=validation.entity_type,
            entity_ids=chunk,
        )
        ignited += chunk_ignited
        state_processed += len(chunk)
        report_progress(
            progress_callback,
            "initializing_object_states",
            state_processed,
            state_total,
        )
        # State ignition emits one durable DomainEvent per newly initialized
        # entity.  Fence each bounded page so the deferred bus cannot retain
        # an O(total-entities) event list until the later profile stage ends.
        # The worker callback owns the lease-checked commit and dispatches the
        # page only after its rows, history, and outbox are durable.
        if chunk_ignited and phase_checkpoint is not None:
            phase_started = start_stage()
            phase_checkpoint()
            add_stage_sample(
                stage_timings_sec,
                "phase_commit.object_state_ignition",
                phase_started,
                items=len(chunk),
            )
    record_stage_timing(
        stage_timings_sec,
        "object_state_ignition",
        stage_started,
        items=state_processed,
    )
    report_progress(
        progress_callback,
        "initializing_object_states",
        state_processed,
        state_total,
    )
    if ignited:
        logger.info(
            "materialization ignited %s %s objects into their initial state",
            ignited,
            validation.entity_type,
        )
    if large_profile_run and "profile_consolidation_cursor" in (run.execution_options or {}):
        run.execution_options = {
            key: value
            for key, value in (run.execution_options or {}).items()
            if key != "profile_consolidation_cursor"
        }
        session.add(run)
    return summary


def index_materialized_entity_properties(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    materialized_entity_ids: list[uuid.UUID],
    new_entity_ids: set[uuid.UUID],
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float],
) -> None:
    """Build the derived typed filter index after the primary graph is usable.

    The one place the lane decision lives: entities the run created take the
    set-based new-entity inserts, everything else takes the full diff sync.
    The synchronous materialization path and the detached property-index
    child both call this, so a page of the child's work is indexed exactly as
    the inline path would have indexed it.
    """

    stage_started = start_stage()
    new_ids = [row_id for row_id in materialized_entity_ids if row_id in new_entity_ids]
    existing_ids = [row_id for row_id in materialized_entity_ids if row_id not in new_entity_ids]

    def checkpoint(processed: int, total: int) -> None:
        report_progress(progress_callback, "syncing_property_values", processed, total)

    for chunk in report_chunked(
        progress_callback, "syncing_property_values", new_ids, _FINALIZE_ENTITY_CHUNK
    ):
        # mark_dirty=False: the property-index completion hook
        # (tabular_property_index.py) already marks just this mapping's
        # own properties dirty, more precisely than a whole-project mark.
        sync_property_values_for_new_entity_ids(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_ids=chunk,
            chunk_callback=checkpoint,
            mark_dirty=False,
        )
    for chunk in report_chunked(
        progress_callback, "syncing_property_values", existing_ids, _FINALIZE_ENTITY_CHUNK
    ):
        sync_property_values_for_entity_ids(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_ids=chunk,
            mark_dirty=False,
            chunk_callback=checkpoint,
        )
    record_stage_timing(
        stage_timings_sec,
        "typed_property_values",
        stage_started,
        items=len(materialized_entity_ids),
    )


def ensure_materialized_property_definitions(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
) -> None:
    # First-use canonical definitions for every property this mapping writes,
    # statics and time-series latest values alike. The typed-sidecar sync
    # below silently skips names without a definition, which is how a
    # time-series mapping's properties stayed invisible to facets, property
    # filters, and colour-by ("No filterable properties yet" over 34k
    # athletes with eight properties each).
    ensure_property_definitions(
        session,
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        entries=[
            {"name": item["property"], "type": _definition_value_type(item.get("type"))}
            for item in validation.property_mappings
        ]
        + [
            {
                "name": spec["property"],
                "type": _definition_value_type(spec.get("value_type")),
            }
            for spec in validation.time_series_properties
        ],
        created_by=actor_id,
    )


__all__ = [
    "ensure_materialized_property_definitions",
    "finalize_materialized_entity_views",
    "index_materialized_entity_properties",
]


# The facet catalog's value types (``OntologyPropertyDefinition.value_type``)
# are what the typed sidecar can parse: a datetime column is a date range, and
# a json column has no facet form, so it is cataloged as text. Definitions are
# never mutated once created, so writing an off-vocabulary value_type here
# would permanently give a datetime property a text facet instead of a date
# range.
_DEFINITION_TYPE_BY_MAPPING_TYPE = {"datetime": "date", "json": "string"}
_DEFINITION_TYPES = frozenset(PROPERTY_TYPES) - {PROPERTY_TYPE_JSON}


def _definition_value_type(raw: object) -> str:
    mapped = _DEFINITION_TYPE_BY_MAPPING_TYPE.get(str(raw or "string"), str(raw or "string"))
    return mapped if mapped in _DEFINITION_TYPES else "string"
