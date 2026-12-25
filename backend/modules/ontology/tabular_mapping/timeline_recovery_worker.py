"""Source-verified timeline recovery through the normal fenced worker lifecycle."""

import json
import tempfile
from datetime import datetime
from pathlib import Path
from time import monotonic
from uuid import UUID

from sqlmodel import select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition as Definition,
)
from backend.modules.metering.request_lease import detach_lease, open_lease, settle_lease
from backend.modules.ontology.projection.materialization_baseline import _as_utc
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.bounded_recovery_worker import _publish_recovery
from backend.modules.ontology.tabular_mapping.materialization.projection import (
    start_tabular_materialization_projection,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_binding import (
    verify_timeline_entity,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_cache_fence import (
    TimelineCacheFence,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_coverage import (
    verify_timeline_coverage,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_pack import (
    TimelinePackBudget,
    verify_and_pack_timeline_source,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_revision import (
    timeline_output_revision,
    timeline_output_revisions,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_shadows import (
    collect_timeline_shadows,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_source import (
    iter_timeline_evidence_batches,
    iter_timeline_source_batches,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_spool import (
    timeline_digest_spool,
)
from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    reserve_scratch,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import require_scope
from backend.modules.ontology.tabular_mapping.property_index_work import certify_index_work
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)
from backend.modules.ontology.timeseries.cache_completion import record_cache_completion
from backend.modules.ontology.timeseries.cache_source import identity_key
from backend.modules.ontology.timeseries.cache_write import CacheBuildResult


def recover_timeline(
    session,
    *,
    run,
    mapping,
    datatable,
    phase_checkpoint,
    progress_callback,
    terminal_state,
    context,
    policy,
    actor_id,
):
    """Verify bounded inputs, repair absent matrices, and publish only after final fences."""
    if (
        run.status != "running"
        or run.lease_token is None
        or phase_checkpoint is None
        or progress_callback is None
        or terminal_state is None
        or policy.mode == "disabled"
    ):
        raise ValueError("Timeline recovery requires an authorized leased cancellable worker")
    plan = run.execution_options["bounded_recovery"]
    if plan.get("version") != 2 or plan.get("kind") != "source_timeline":
        raise ValueError("Unsupported source recovery plan")
    source_ids = [UUID(value) for value in plan["source_ids"]]
    if not 0 < len(source_ids) == plan["source_count"] <= 4000 or len(set(source_ids)) != len(
        source_ids
    ):
        raise ValueError("Source recovery plan has invalid identity coverage")
    current = ("recovery.source_timeline", 0, len(source_ids))
    next_check = 0.0
    final_deadline = None

    def check():
        nonlocal next_check
        if final_deadline is not None and monotonic() > final_deadline:
            raise ValueError("Timeline final revision fence exceeded its transaction time bound")
        if monotonic() >= next_check:
            progress_callback(*current)
            next_check = monotonic() + 1.0

    def report(stage, count, total):
        nonlocal current, next_check
        current = (stage, count, total)
        progress_callback(*current)
        next_check = monotonic() + 1.0

    def inputs(*, lock=False):
        check()
        session.refresh(mapping, with_for_update=lock)
        session.refresh(datatable, with_for_update=lock)
        require_scope(mapping, datatable)
        if (
            mapping_content_fingerprint(mapping) != plan["mapping_fingerprint"]
            or str(datatable.live_transaction_id) != plan["source_transaction_id"]
            or mapping.schema_fingerprint != plan["schema_fingerprint"]
            or run.source_transaction_id != datatable.live_transaction_id
        ):
            raise ValueError("Source recovery inputs changed")

    inputs()
    validation = validate_tabular_ontology_mapping(
        session,
        datatable=datatable,
        tenant_id=run.tenant_id,
        mapping_config=mapping.mapping_config,
        allow_stale_schema=False,
    )
    if validation.aggregation != "time_series" or validation.relationship_mappings:
        raise ValueError("Source recovery supports entity-only timeline mappings")
    definitions = session.exec(
        select(Definition)
        .where(
            Definition.mapping_id == mapping.id,
            Definition.project_id == mapping.project_id,
            Definition.tenant_id == mapping.tenant_id,
            Definition.definition_fingerprint == plan["definition_fingerprint"],
            owned_by_clause(Definition, owner_of(mapping, session=session)),
        )
        .limit(1025)
    ).all()
    if not 0 < len(definitions) <= 1024:
        raise ValueError("Source recovery definitions exceed their bound")
    projection, envelope, _ = start_tabular_materialization_projection(
        session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation_entity_type=validation.entity_type,
        tenant_id=run.tenant_id,
        actor_id=actor_id,
        context=context,
        projection_policy_id=policy.policy_id,
        projection_trigger_kind="manual",
        projection_stage_statuses=None,
        projection_metadata={"recovery_kind": "source_verified_timeline"},
    )
    phase_checkpoint()
    repair = plan["repair"]
    saved = run.execution_options["timeline_repair_progress"]
    repaired = set(saved["source_ids"])
    allowed = set(repair["source_ids"])
    budget = TimelinePackBudget(
        repair["max_matrices"], repair["max_cells"], len(repaired), saved["cells"]
    )
    bindings, revisions = [], {}
    source_audit = {}
    with tempfile.TemporaryDirectory(prefix="lodge-timeline-recovery-") as temporary:
        root = Path(temporary)
        reservation = reserve_scratch(
            root.parent,
            scratch=root,
            desired_bytes=1024**3,
            minimum_bytes=1024**3,
            free_reserve_bytes=256 * 1024**2,
        )
        try:
            with timeline_digest_spool(
                root / "proof", max_rows=4_000_000, max_bytes=256 * 1024**2, check_cancel=check
            ) as spool:
                cache_fence = TimelineCacheFence(spool.db, check)
                batches = iter_timeline_source_batches(
                    session,
                    table=datatable,
                    transaction_id=run.source_transaction_id,
                    columns=[column["name"] for column in datatable.columns],
                    row_predicates=validation.row_predicates,
                    check_cancel=check,
                    audit=source_audit,
                    limits=RecoveryReadLimit(**plan["source_read"]),
                    local_file=root / "source.parquet",
                    max_local_bytes=64 * 1024**2,
                )
                observed = iter_timeline_evidence_batches(
                    batches,
                    table=datatable,
                    definitions=definitions,
                    identity_columns=validation.identity_columns,
                    spool=spool,
                    source_audit=source_audit,
                    check_cancel=check,
                )
                storage_token = open_lease()
                try:
                    collected = collect_timeline_shadows(
                        observed,
                        definitions=definitions,
                        identity_columns=validation.identity_columns,
                        spool=spool,
                        scratch_dir=root,
                        max_identities=plan["source_count"],
                        check_cancel=check,
                    )
                finally:
                    settle_lease(detach_lease(storage_token))
                if collected["identities"] != len(source_ids):
                    raise ValueError("Complete source identity count differs from admission")
                inputs()
                phase_checkpoint()
                for index, source_id in enumerate(source_ids):
                    inputs()
                    report("recovery.verify_timeline_outputs", index, len(source_ids))
                    binding = verify_timeline_entity(
                        session,
                        mapping=mapping,
                        table=datatable,
                        source_id=source_id,
                        pins=plan,
                        spool=spool,
                        validation=validation,
                        projection_envelope=envelope,
                        check_cancel=check,
                    )
                    cache_generation_guard = cache_fence.begin_source(
                        session, mapping=mapping, binding=binding
                    )
                    # A zero remaining budget permits verification but prevents any
                    # insert outside the original admitted set or a second repair.
                    permitted = str(source_id) in allowed and str(source_id) not in repaired
                    source_budget = budget if permitted else TimelinePackBudget(0, 1)
                    cache = verify_and_pack_timeline_source(
                        session,
                        budget=source_budget,
                        spool=spool,
                        check_cancel=check,
                        mapping=mapping,
                        table=datatable,
                        source_id=source_id,
                        expected_transaction=run.source_transaction_id,
                        expected_fingerprint=plan["definition_fingerprint"],
                        cache_generation_guard=cache_generation_guard,
                    )
                    if not cache["matrix_inserted"]:
                        matrix_revision = next(
                            row for row in cache["revisions"] if row["kind"] == "matrix"
                        )
                        if _as_utc(datetime.fromisoformat(matrix_revision["updated_at"])) < _as_utc(
                            datetime.fromisoformat(cache["source_updated_at"])
                        ):
                            raise ValueError("Verified matrix is stale for current fast readers")
                    revisions[source_id] = timeline_output_revision(
                        session,
                        mapping=mapping,
                        binding=binding,
                        check_cancel=check,
                        cache_fence=cache_fence,
                    )
                    spool.release_verified_evidence(
                        json.dumps(
                            identity_key(
                                binding["identity_filter"], sorted(validation.identity_columns)
                            ),
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                    )
                    binding.pop("payload")
                    bindings.append(binding)
                    if cache["matrix_inserted"]:
                        repaired.add(str(source_id))
                    run.execution_options = {
                        **run.execution_options,
                        "timeline_repair_progress": {
                            "source_ids": sorted(repaired),
                            "cells": budget.cells,
                        },
                    }
                    session.add(run)
                    phase_checkpoint()
                report("recovery.verify_timeline_outputs", len(bindings), len(source_ids))
                # Bound the final shared-lock transaction; it must not pin the
                # vacuum horizon indefinitely while unrelated mappings change.
                cache_fence.seal([binding["source_id"] for binding in bindings])
                final_deadline = monotonic() + 120
                inputs(lock=True)
                cache_fence.verify(
                    session,
                    mapping=mapping,
                    progress_callback=lambda count, total: report(
                        "recovery.fence_timeline_cache", count, total
                    ),
                )
                report("recovery.fence_timeline_outputs", 0, len(bindings))
                for index in range(0, len(bindings), 32):
                    current = ("recovery.fence_timeline_outputs", index, len(bindings))
                    page = bindings[index : index + 32]
                    observed = timeline_output_revisions(
                        session,
                        mapping=mapping,
                        bindings=page,
                        check_cancel=check,
                        cache_fence=cache_fence,
                    )
                    for binding, revision in zip(page, observed, strict=True):
                        if revision != revisions[binding["source_id"]]:
                            raise ValueError("Timeline output changed after value verification")
                coverage = verify_timeline_coverage(
                    session,
                    mapping=mapping,
                    table=datatable,
                    pins=plan,
                    bindings=bindings,
                    spool=spool,
                    check_cancel=check,
                )
                # Include mutations made by this transaction too; shared locks
                # serialize other writers but never prohibit our own SQL.
                cache_fence.verify(
                    session,
                    mapping=mapping,
                    progress_callback=lambda count, total: report(
                        "recovery.fence_timeline_cache", count, total
                    ),
                )
                inputs()
                cache_result = CacheBuildResult(
                    rows_written=0,
                    observations=spool.rows * len(definitions),
                    refs_without_rows=0,
                    refs_checked=len(bindings) * len(definitions),
                    refs_reused=len(bindings) * len(definitions),
                    source_transaction_id=run.source_transaction_id,
                    matrix_rows_written=len(repaired),
                    matrix_rows_checked=len(bindings),
                    matrix_rows_reused=len(bindings) - len(repaired),
                )
                record_cache_completion(session, mapping=mapping, run=run, result=cache_result)
                index_plan = plan["property_index"]
                if len(bindings) > index_plan["max_entities"]:
                    raise ValueError("Verified output exceeds its index entity budget")
                selected = certify_index_work(
                    session,
                    parent=run,
                    generation=UUID(plan["index_generation"]),
                    rows_total=len(bindings),
                    force_full=True,
                )
                if selected != len(bindings):
                    raise ValueError("Index work differs from verified output coverage")
                run.execution_options = {
                    **run.execution_options,
                    "source_timeline_verification": {
                        "version": 1,
                        "complete": True,
                        "coverage": coverage,
                        "source": source_audit,
                    },
                    "property_index_work_pending": {
                        "rows_total": len(bindings),
                        "generation": plan["index_generation"],
                    },
                }
                counts = dict(
                    row_count=len(bindings), entity_count=len(bindings), relationship_count=0
                )
                _publish_recovery(
                    session,
                    run=run,
                    mapping=mapping,
                    datatable=datatable,
                    projection=projection,
                    context=context,
                    actor_id=actor_id,
                    counts=counts,
                    graph={"unresolved": 0},
                    entities={"claims": coverage["claims"]},
                )
                for key, value in counts.items():
                    setattr(run, key, value)
                run.rows_processed = run.rows_total = len(bindings)
                run.failed_row_count, run.failures, run.error, run.unresolved_target_count = (
                    0,
                    [],
                    None,
                    0,
                )
                session.add(run)
                if monotonic() > final_deadline:
                    raise ValueError(
                        "Timeline final completion exceeded its transaction time bound"
                    )
                terminal_state.record("completed")
                return run
        finally:
            reservation.release()
