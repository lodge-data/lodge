"""Batched persistence for materialized ontology rows."""

from __future__ import annotations

import logging
import resource
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from sqlmodel import Session

from backend.core.clients.pool_headroom import per_thread_pool_headroom
from backend.modules.ontology.identity_resolution.claims.write_locks import (
    acquire_identifier_claim_scope_locks,
    identifier_claim_value_scopes,
)
from backend.modules.ontology.relationship_contributions.service import (
    persist_relationship_contribution_inserts,
)
from backend.modules.ontology.relationship_contributions.tabular_assertions import (
    persist_tabular_relationship_assertion_values,
)
from backend.modules.ontology.tabular_mapping.identifiers.persistence import (
    persist_materialization_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.identifiers.run_dedup import (
    prepare_materialization_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.materialization.entities import (
    persist_new_tabular_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_contribution_writes import (
    persist_entity_tabular_contribution_values,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_flush import (
    entity_flush_progress,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entity_updates import (
    persist_existing_tabular_entity_updates,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    FencedSideWrite,
    StageTimings,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    entity_tabular_contribution_value,
    persist_relationship_contribution_insert_values,
    persist_relationship_insert_values,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    persist_relationship_bundle_values,
)
from backend.modules.ontology.tabular_mapping.materialization.relationships import (
    persist_new_tabular_relationships,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.unchanged_outputs import (
    discard_unchanged_outputs,
)

logger = logging.getLogger(__name__)

#: ru_maxrss is bytes on macOS, kilobytes on Linux.
_MAXRSS_TO_MB = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024


def persist_materialized_row_inserts(
    session: Session,
    result: MaterializedRows,
    *,
    progress_callback: Callable[[str, int | None, int | None], None] | None = None,
    fenced_side_write: FencedSideWrite | None = None,
    persist_bundles: bool = True,
) -> dict[str, float]:
    """Persist a batch, overlapping its independently visible-safe bundle.

    Bundles have no source-entity foreign key and both logical views require
    the matching entity contribution. A side bundle committed before the main
    transaction is therefore invisible; a crash leaves an idempotent orphan
    that the unchanged resume cursor replays. The queued worker supplies the
    side writer, which fences its commit with the exact same run lease.
    """

    bundle_values = result.pending_tabular_relationship_bundle_values
    if not persist_bundles:
        return _persist_materialized_row_inserts(
            session,
            result,
            progress_callback=progress_callback,
            persist_bundles=False,
        )
    if fenced_side_write is None or not bundle_values or not bundle_side_write_fits_pool(session):
        return _persist_materialized_row_inserts(
            session,
            result,
            progress_callback=progress_callback,
            persist_bundles=True,
        )

    def persist_bundle_side_write(side_session: Session) -> None:
        persist_relationship_bundle_values(side_session, bundle_values)

    bundle_started = start_stage()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="tabular-bundle") as executor:
        future = executor.submit(fenced_side_write, persist_bundle_side_write)
        timings = _persist_materialized_row_inserts(
            session,
            result,
            progress_callback=progress_callback,
            persist_bundles=False,
        )
        future.result()
    _record_stage_timing(
        timings,
        "tabular_relationship_bundles",
        bundle_started,
        items=len(bundle_values),
    )
    return timings


def bundle_side_write_fits_pool(session: Session) -> bool:
    """Whether the session's pool can lend the side thread its own connection.

    When it cannot, the bundle persists inline in the main transaction: the
    run lease still fences its commit, and nothing waits on a checkout the
    pool can never serve.
    """

    fits = per_thread_pool_headroom(session) >= 1
    if not fits:
        logger.debug(
            "relationship bundles persist inline in the main transaction: "
            "pool cannot lend the side write a connection"
        )
    return fits


def _persist_materialized_row_inserts(
    session: Session,
    result: MaterializedRows,
    *,
    progress_callback: Callable[[str, int | None, int | None], None] | None,
    persist_bundles: bool,
) -> dict[str, float]:
    with entity_flush_progress(session, progress_callback):
        return _persist_batch(
            session, result, progress_callback=progress_callback, persist_bundles=persist_bundles
        )


def _persist_batch(
    session: Session,
    result: MaterializedRows,
    *,
    progress_callback: Callable[[str, int | None, int | None], None] | None,
    persist_bundles: bool,
) -> dict[str, float]:
    stage_timings_sec = StageTimings()
    # A failed/filtered source row may leave only its resume/scratch marker.
    # There is no graph product to persist in that case; in particular do not
    # acquire the identifier lock or open empty COPY statements.
    if not any(
        (
            result.pending_new_entities,
            result.pending_new_entity_values,
            result.pending_existing_entity_update_values,
            result.pending_tabular_contributions,
            result.pending_new_relationships,
            result.pending_new_relationship_values,
            result.pending_relationship_contributions,
            result.pending_relationship_contribution_values,
            result.pending_tabular_relationship_assertion_values,
            result.pending_tabular_relationship_bundle_values,
            result.pending_tabular_contribution_values,
            result.pending_identifier_claim_values,
            result.pending_reused_identifier_claim_values,
        )
    ):
        return stage_timings_sec
    if result.pending_identifier_claim_values or result.pending_reused_identifier_claim_values:
        stage_started = start_stage()
        pending_count = len(result.pending_reused_identifier_claim_values) + len(
            result.pending_identifier_claim_values
        )
        prepare_materialization_identifier_claims(session, result)
        _record_stage_timing(
            stage_timings_sec,
            "identifier_claim_first_seen",
            stage_started,
            items=pending_count,
        )
    stage_started = start_stage()
    materialization_scopes = {
        (entity.tenant_id, entity.project_id, entity.project_branch_id)
        for entity in result.pending_new_entities
    }
    materialization_scopes.update(
        (
            value["tenant_id"],
            value["project_id"],
            value["project_branch_id"],
        )
        for value in result.pending_new_entity_values
    )
    materialization_scopes.update(
        (
            contribution.tenant_id,
            contribution.project_id,
            contribution.project_branch_id,
        )
        for contribution in result.pending_tabular_contributions
    )
    materialization_scopes.update(
        identifier_claim_value_scopes(result.pending_identifier_claim_values)
    )
    _record_stage_timing(
        stage_timings_sec,
        "build_identifier_claim_scopes",
        stage_started,
        items=(
            len(result.pending_new_entities)
            + len(result.pending_new_entity_values)
            + len(result.pending_tabular_contributions)
        ),
    )
    stage_started = start_stage()
    if materialization_scopes:
        acquire_identifier_claim_scope_locks(session, materialization_scopes)
    _record_stage_timing(
        stage_timings_sec,
        "identifier_claim_scope_locks",
        stage_started,
        items=len(materialization_scopes),
    )
    discard_unchanged_outputs(session, result, stage_timings_sec)
    stage_started = start_stage()
    persist_callback = (
        None
        if progress_callback is None
        else lambda persisted, total: progress_callback(
            "persisting_entity_values", persisted, total
        )
    )
    if result.pending_new_entity_values:
        persist_new_tabular_entities(
            session,
            entities=[],
            values=result.pending_new_entity_values,
            progress_callback=persist_callback,
        )
    if result.pending_new_entities:
        persist_new_tabular_entities(
            session,
            entities=result.pending_new_entities,
            progress_callback=persist_callback,
        )
    _record_stage_timing(
        stage_timings_sec,
        "new_entities",
        stage_started,
        items=len(result.pending_new_entities) + len(result.pending_new_entity_values),
    )
    if result.pending_existing_entity_update_values:
        stage_started = start_stage()
        result.mark_changed_existing_entities(
            persist_existing_tabular_entity_updates(
                session,
                values=result.pending_existing_entity_update_values,
            )
        )
        _record_stage_timing(
            stage_timings_sec,
            "existing_entity_updates",
            stage_started,
            items=len(result.pending_existing_entity_update_values),
        )
    stage_started = start_stage()
    entity_contribution_values: list[dict[str, object]] = []
    relationship_contributions = []
    for contribution in result.pending_tabular_contributions:
        if contribution.entity_id is not None:
            # Serialize directly into the COPY buffer while partitioning. The
            # former path built an entity ORM list, scanned the complete input
            # again for relationships, and then allocated this value list in
            # a third pass.
            entity_contribution_values.append(entity_tabular_contribution_value(contribution))
        if contribution.relationship_id is not None:
            relationship_contributions.append(contribution)
    _record_stage_timing(
        stage_timings_sec,
        "split_tabular_contributions",
        stage_started,
        items=len(result.pending_tabular_contributions),
    )
    if entity_contribution_values:
        stage_started = start_stage()
        report_progress(
            progress_callback,
            "persisting_entity_contributions",
            0,
            len(entity_contribution_values),
        )
        persist_entity_tabular_contribution_values(
            session,
            entity_contribution_values,
        )
        _record_stage_timing(
            stage_timings_sec,
            "entity_tabular_contributions",
            stage_started,
            items=len(entity_contribution_values),
        )
    relationship_count = len(result.pending_new_relationships) + len(
        result.pending_new_relationship_values
    )
    if relationship_count:
        report_progress(progress_callback, "persisting_relationships", 0, relationship_count)
    if result.pending_new_relationships:
        stage_started = start_stage()
        persist_new_tabular_relationships(session, relationships=result.pending_new_relationships)
        _record_stage_timing(
            stage_timings_sec,
            "new_relationships",
            stage_started,
            items=len(result.pending_new_relationships),
        )
    if result.pending_new_relationship_values:
        stage_started = start_stage()
        persist_relationship_insert_values(
            session,
            relationships=result.pending_new_relationship_values,
        )
        _record_stage_timing(
            stage_timings_sec,
            "relationship_insert_values",
            stage_started,
            items=len(result.pending_new_relationship_values),
        )
    if relationship_count:
        report_progress(
            progress_callback, "persisting_relationships", relationship_count, relationship_count
        )
    evidence_count = (
        len(result.pending_relationship_contributions)
        + len(result.pending_relationship_contribution_values)
        + len(relationship_contributions)
    )
    if evidence_count:
        report_progress(progress_callback, "persisting_relationship_evidence", 0, evidence_count)
    if result.pending_relationship_contributions:
        stage_started = start_stage()
        persist_relationship_contribution_inserts(
            session,
            result.pending_relationship_contributions,
        )
        _record_stage_timing(
            stage_timings_sec,
            "relationship_contributions",
            stage_started,
            items=len(result.pending_relationship_contributions),
        )
    if result.pending_relationship_contribution_values:
        stage_started = start_stage()
        persist_relationship_contribution_insert_values(
            session,
            result.pending_relationship_contribution_values,
        )
        _record_stage_timing(
            stage_timings_sec,
            "relationship_contribution_values",
            stage_started,
            items=len(result.pending_relationship_contribution_values),
        )
    if relationship_contributions:
        stage_started = start_stage()
        # The tabular contribution objects are COPY values, not ORM-managed
        # rows.  Flush only when an earlier lane actually left ORM state
        # pending (for example, an existing relationship whose interval was
        # widened).  A clean compiled drain used to pay a no-op flush on every
        # batch, which also triggers SQLAlchemy's unit-of-work bookkeeping.
        if session.new or session.dirty or session.deleted:
            session.flush()
        persist_relationship_contribution_inserts(session, relationship_contributions)
        _record_stage_timing(
            stage_timings_sec,
            "relationship_tabular_contributions",
            stage_started,
            items=len(relationship_contributions),
        )
    if evidence_count:
        report_progress(
            progress_callback, "persisting_relationship_evidence", evidence_count, evidence_count
        )
    if result.pending_tabular_contribution_values:
        stage_started = start_stage()
        report_progress(
            progress_callback,
            "persisting_entity_contributions",
            0,
            len(result.pending_tabular_contribution_values),
        )
        if session.new or session.dirty or session.deleted:
            flush_started = start_stage()
            session.flush()
            _record_stage_timing(
                stage_timings_sec,
                "entity_tabular_contribution_values.flush",
                flush_started,
                items=len(result.pending_tabular_contribution_values),
            )
        persist_entity_tabular_contribution_values(
            session,
            result.pending_tabular_contribution_values,
        )
        _record_stage_timing(
            stage_timings_sec,
            "entity_tabular_contribution_values",
            stage_started,
            items=len(result.pending_tabular_contribution_values),
        )
    if result.pending_tabular_relationship_assertion_values:
        stage_started = start_stage()
        persist_tabular_relationship_assertion_values(
            session,
            result.pending_tabular_relationship_assertion_values,
        )
        _record_stage_timing(
            stage_timings_sec,
            "tabular_relationship_assertions",
            stage_started,
            items=len(result.pending_tabular_relationship_assertion_values),
        )
    if persist_bundles and result.pending_tabular_relationship_bundle_values:
        stage_started = start_stage()
        persist_relationship_bundle_values(
            session,
            result.pending_tabular_relationship_bundle_values,
        )
        _record_stage_timing(
            stage_timings_sec,
            "tabular_relationship_bundles",
            stage_started,
            items=len(result.pending_tabular_relationship_bundle_values),
        )
    if result.pending_identifier_claim_values:
        stage_started = start_stage()
        report_progress(
            progress_callback,
            "persisting_identifier_claims",
            0,
            len(result.pending_identifier_claim_values),
        )
        persist_materialization_identifier_claims(session, result)
        _record_stage_timing(
            stage_timings_sec,
            "identifier_claims",
            stage_started,
            items=len(result.pending_identifier_claim_values),
        )
    return stage_timings_sec


#: High-water RSS at the previous stage boundary, for attributing jumps.
#: Worker processes run one materialization at a time, so a module-level
#: marker is precise enough for telemetry.
_last_stage_max_rss_mb = 0.0


def _record_stage_timing(
    stage_timings_sec: dict[str, float],
    stage_name: str,
    started_at: float,
    *,
    items: int | None = None,
) -> None:
    record_stage_timing(stage_timings_sec, stage_name, started_at, items=items)
    global _last_stage_max_rss_mb
    current_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * _MAXRSS_TO_MB
    if _last_stage_max_rss_mb and current_mb - _last_stage_max_rss_mb > 512:
        logger.warning(
            "materialization insert stage %s grew max RSS by %.0fMB (%.0fMB -> %.0fMB)",
            stage_name,
            current_mb - _last_stage_max_rss_mb,
            _last_stage_max_rss_mb,
            current_mb,
        )
    _last_stage_max_rss_mb = current_mb


__all__ = ["bundle_side_write_fits_pool", "persist_materialized_row_inserts"]
