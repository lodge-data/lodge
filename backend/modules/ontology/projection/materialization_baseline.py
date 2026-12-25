"""Certify materialization inputs independently of source-delta ancestry."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, cast

from sqlmodel import Session, col, select

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_schemas import (
    INPUT_DIGEST_OPTION,
    UNCHANGED_INPUT_OF_OPTION,
)
from backend.modules.ontology.projection.materialization_dependencies import (
    relationship_dependency_fingerprint,
)
from backend.modules.ontology.projection.materialization_semantics import (
    MAPPING_CONTENT_FINGERPRINT_OPTION,
    mapping_content_fingerprint,
    relationship_semantics_current,
)

#: A relationship refresh run (``tabular_mapping.materialization.relationship_refresh``).
#: It reads the full source, never an incremental delta, and records what it
#: did; its outputs equal a full run's, so later runs compare it as one.
RELATIONSHIP_REFRESH_OPTION = "relationship_refresh"

_DERIVED_OPTIONS = frozenset(
    {
        RELATIONSHIP_REFRESH_OPTION,
        "stage_timings",
        "time_series_cache_completion",
        "time_series_cache_superseded",
        "cache_repair_parent_run_id",
        "output_repair",
        "output_parent_run_id",
        "bounded_recovery",
        "timeline_repair_progress",
        "source_timeline_verification",
        "runtime_plan",
        "graph_refresh_after_property_index",
        "property_index_work",
        "property_index_work_pending",
        "property_index_coverage",
        "live_stacks",
        "large_run_policy",
        "profile_consolidation_cursor",
        "input_delta",
        "identity_certificate",
        "identity_preparation",
        "force_rebuild",
        "automatic_repair",
        "superseded_attempt",
        MAPPING_CONTENT_FINGERPRINT_OPTION,
        INPUT_DIGEST_OPTION,
        UNCHANGED_INPUT_OF_OPTION,
    }
)

#: ``materialization_context.source`` of runs the freshness sweep queues.
FRESHNESS_CONTEXT_SOURCE = "ontology_tabular_materialization_freshness"
#: What the sweep records about why it queued a run. Observations, like a
#: managed pipeline's run ids: the output does not depend on them.
_FRESHNESS_OBSERVATIONS = frozenset(
    {
        "source",
        "reason",
        "previous_materialization_run_id",
        "previous_failed_materialization_run_id",
        "previous_source_transaction_id",
        "live_transaction_id",
        "schema_repair",
        "auto_repair",
    }
)
#: Set on a failed or cancelled attempt that an operator proved wrote no
#: output (``scripts/repair_merged_materialization_baselines.py``); such an
#: attempt no longer invalidates the baseline before it.
SUPERSEDED_ATTEMPT_OPTION = "superseded_attempt"
#: Terminal statuses of a run that did not complete.
UNFINISHED_RUN_STATUSES = ("failed", "cancelled")


def semantic_materialization_options(options: Mapping[str, Any] | None) -> dict[str, Any]:
    """Retain semantic inputs, including unknown policy options, and discard observations."""
    result = {key: value for key, value in (options or {}).items() if key not in _DERIVED_OPTIONS}
    result.setdefault("include_inferred_relationships", False)
    result.setdefault("trigger_kind", "manual")
    result.setdefault("materialization_context", {})
    result.setdefault("relationship_dependency_fingerprint", [])
    context = result["materialization_context"]
    if isinstance(context, Mapping) and context.get("source") == FRESHNESS_CONTEXT_SOURCE:
        result["materialization_context"] = {
            key: value for key, value in context.items() if key not in _FRESHNESS_OBSERVATIONS
        }
    elif isinstance(context, Mapping) and context.get("producer_kind") == "managed_pipeline":
        # These values identify the producer for audit and cancellation; policy
        # and all unknown context fields remain semantic inputs.
        result["materialization_context"] = {
            key: value
            for key, value in context.items()
            if key
            not in {
                "managed_pipeline_run_id",
                "managed_pipeline_run_node_id",
                "producer_id",
                "trigger_actor_id",
            }
        }
    return result


def output_semantics(options: Mapping[str, Any] | None) -> dict[str, Any]:
    """The inputs a completed output depends on: semantic options less the trigger.

    The trigger kind names who asked (a sensor, the freshness sweep, a person,
    a pipeline); the same request from any of them writes the same facts, so
    a run may reuse or extend output another trigger produced.
    """

    result = semantic_materialization_options(options)
    result.pop("trigger_kind", None)
    context = result["materialization_context"]
    if isinstance(context, Mapping) and _PIPELINE_MAPPING_OBSERVATION in context:
        # The pipeline's hash of the mapping includes ``updated_at``; mapping
        # content is proven by ``mapping_unchanged_since`` instead.
        result["materialization_context"] = {
            key: value for key, value in context.items() if key != _PIPELINE_MAPPING_OBSERVATION
        }
    return result


_PIPELINE_MAPPING_OBSERVATION = "pipeline_ontology_mapping_fingerprint"


def mapping_unchanged_since(
    run: TabularOntologyMaterializationRun, mapping: TabularOntologyMapping
) -> bool:
    """Whether ``run`` materialized the mapping's current content.

    A run that recorded a content fingerprint is compared by content, so an
    ``updated_at``-only change (merge, rename, approval) keeps it reusable.
    Older runs fall back to completion freshness.
    """
    recorded = (run.execution_options or {}).get(MAPPING_CONTENT_FINGERPRINT_OPTION)
    if recorded is not None:
        return bool(recorded == mapping_content_fingerprint(mapping))
    return run.completed_at is not None and _as_utc(run.completed_at) >= _as_utc(mapping.updated_at)


def attempt_superseded(run: TabularOntologyMaterializationRun) -> bool:
    return run.status in UNFINISHED_RUN_STATUSES and isinstance(
        (run.execution_options or {}).get(SUPERSEDED_ATTEMPT_OPTION), Mapping
    )


def not_superseded_attempt(model: Any = TabularOntologyMaterializationRun) -> Any:
    """Clause excluding attempts an operator proved wrote nothing (see above)."""

    return ~(
        col(model.status).in_(UNFINISHED_RUN_STATUSES)
        & cast(Any, model.execution_options).has_key(SUPERSEDED_ATTEMPT_OPTION)
    )


class MaterializationRebuildConflict(ValueError):
    """An admitted run cannot be retroactively upgraded to a full rebuild."""


def require_active_rebuild(session: Session, run: TabularOntologyMaterializationRun) -> None:
    """Upgrade only unstarted queued work, while the caller holds its row lock."""
    options = dict(run.execution_options or {})
    if options.get("force_rebuild") is True:
        return
    if (
        run.status != "queued"
        or run.attempt_count
        or run.lease_token is not None
        or "runtime_plan" in options
        or "input_delta" in options
        or session.get(TabularMaterializationRunCursor, run.id) is not None
        or session.get(TabularMaterializationPreparationCursor, run.id) is not None
    ):
        raise MaterializationRebuildConflict(
            "An existing materialization has already started. Wait for it to finish or "
            "cancel it before requesting a full rebuild."
        )
    run.execution_options = {**options, "force_rebuild": True}
    session.add(run)
    session.flush()


def has_intervening_materialization_attempt(
    session: Session,
    *,
    baseline: TabularOntologyMaterializationRun,
    run: TabularOntologyMaterializationRun,
) -> bool:
    """Reject an older output baseline after another run may have committed writes.

    Failed synchronous runs can have zero worker attempts. Only an untouched
    queued request is harmless; retries and partial preparation require repair.
    """
    candidate = TabularOntologyMaterializationRun
    prepared = (
        select(TabularMaterializationPreparationCursor.run_id)
        .where(col(TabularMaterializationPreparationCursor.run_id) == col(candidate.id))
        .exists()
    )
    cursor = (
        select(TabularMaterializationRunCursor.run_id)
        .where(col(TabularMaterializationRunCursor.run_id) == col(candidate.id))
        .exists()
    )
    potentially_written = (
        (col(candidate.status) != "queued")
        | (col(candidate.attempt_count) > 0)
        | (col(candidate.rows_processed) > 0)
        | col(candidate.lease_token).is_not(None)
        | col(candidate.execution_options)["input_delta"].as_string().is_not(None)
        | col(candidate.execution_options)["runtime_plan"].as_string().is_not(None)
        | prepared
        | cursor
    )
    return (
        session.exec(
            select(col(candidate.id))
            .where(
                col(candidate.mapping_id) == run.mapping_id,
                col(candidate.datatable_id) == run.datatable_id,
                col(candidate.project_id) == run.project_id,
                col(candidate.tenant_id).is_not_distinct_from(run.tenant_id),
                col(candidate.project_branch_id).is_not_distinct_from(run.project_branch_id),
                col(candidate.id).not_in([baseline.id, run.id]),
                col(candidate.started_at) >= baseline.started_at,
                col(candidate.started_at) <= run.started_at,
                potentially_written,
                not_superseded_attempt(candidate),
            )
            .limit(1)
        ).first()
        is not None
    )


def certified_incremental_baseline(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
) -> TabularOntologyMaterializationRun | None:
    """Return one certified prior successful run; the change reader must prove ancestry.

    Mapping UUIDs identify immutable mapping versions. The recorded content
    fingerprint (or, for older runs, completion freshness) rejects in-place
    configuration changes. A mismatched latest successful run
    fails closed instead of searching arbitrarily far back through history.
    """
    if (
        (run.execution_options or {}).get("force_rebuild")
        or RELATIONSHIP_REFRESH_OPTION in (run.execution_options or {})
        or not relationship_semantics_current(run.execution_options, mapping)
        or run.mapping_id != mapping.id
        or run.datatable_id != datatable.id
        or mapping.datatable_id != datatable.id
        or run.project_id != mapping.project_id
        or datatable.project_id != mapping.project_id
        or run.tenant_id != mapping.tenant_id
        or datatable.tenant_id != mapping.tenant_id
        or run.project_branch_id != mapping.project_branch_id
        or run.schema_fingerprint != mapping.schema_fingerprint
        or run.source_transaction_id is None
        or run.source_transaction_id != datatable.live_transaction_id
    ):
        return None
    current_options = output_semantics(run.execution_options)
    dependencies = relationship_dependency_fingerprint(session, mapping=mapping)
    if current_options["relationship_dependency_fingerprint"] != dependencies or any(
        dependency.get("latest_run_status") != "completed" for dependency in dependencies
    ):
        return None
    prior = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            TabularOntologyMaterializationRun.mapping_id == mapping.id,
            TabularOntologyMaterializationRun.datatable_id == datatable.id,
            TabularOntologyMaterializationRun.project_id == mapping.project_id,
            TabularOntologyMaterializationRun.tenant_id == mapping.tenant_id,
            TabularOntologyMaterializationRun.project_branch_id == run.project_branch_id,
            TabularOntologyMaterializationRun.status == "completed",
            col(TabularOntologyMaterializationRun.started_at) <= run.started_at,
            TabularOntologyMaterializationRun.id != run.id,
        )
        .order_by(
            col(TabularOntologyMaterializationRun.started_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
        .limit(1)
    ).first()
    if (
        prior is None
        or prior.failed_row_count != 0
        or bool(prior.failures)
        or prior.completed_at is None
        or not mapping_unchanged_since(prior, mapping)
        or _as_utc(prior.completed_at) > _as_utc(run.started_at)
        or prior.schema_fingerprint != mapping.schema_fingerprint
        or prior.source_transaction_id is None
        or prior.source_transaction_id == run.source_transaction_id
        or output_semantics(prior.execution_options) != current_options
        or has_intervening_materialization_attempt(session, baseline=prior, run=run)
    ):
        return None
    return prior


def _as_utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def completed_output_still_current(
    run: TabularOntologyMaterializationRun,
    *,
    mapping: TabularOntologyMapping,
    requested_options: dict[str, Any],
) -> bool:
    """Whether ``run``'s outputs are what ``mapping`` would write today.

    Says nothing about the source rows: callers check those their own way.
    """

    return (
        run.status == "completed"
        and run.completed_at is not None
        and relationship_semantics_current(run.execution_options, mapping)
        and int(run.failed_row_count or 0) == 0
        and run.schema_fingerprint == mapping.schema_fingerprint
        and mapping_unchanged_since(run, mapping)
        and output_semantics(run.execution_options) == output_semantics(requested_options)
    )


def run_matches_current_materialization_request(
    run: TabularOntologyMaterializationRun,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    requested_options: dict[str, Any],
) -> bool:
    completed_at = run.completed_at
    return (
        completed_output_still_current(run, mapping=mapping, requested_options=requested_options)
        and completed_at is not None
        and run.project_id == mapping.project_id
        and run.tenant_id == mapping.tenant_id
        and run.project_branch_id == mapping.project_branch_id
        and run.datatable_id == datatable.id
        and not requested_options["include_inferred_relationships"]
        and run.source_transaction_id == datatable.live_transaction_id
        and _as_utc(completed_at) >= _as_utc(datatable.updated_at)
    )
