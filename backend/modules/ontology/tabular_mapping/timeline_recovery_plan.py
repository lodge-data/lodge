"""Admit bounded source verification without inventing a retained checkpoint."""

from copy import deepcopy
from uuid import uuid4

from sqlalchemy import text
from sqlmodel import col, select

from backend.core.ontology.branch_visibility import is_owned_by, owned_by_clause, owner_of
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesSourceCache as Matrix
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun as Run
from backend.models.tables.tabular_timeseries_sources import EntityTimeSeriesSourceRef as Source
from backend.modules.ontology.projection.async_runs import (
    ACTIVE_STATUSES,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    BOUNDED_RECOVERY_OPTION,
)
from backend.modules.ontology.projection.materialization_semantics import (
    mapping_content_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint,
)
from backend.modules.ontology.tabular_mapping.output_repair_plan import latest_run, require_scope

KIND = "source_timeline"


def _stopped_inputs(session, mapping, table):
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"tabular-materialization:mapping:{mapping.id}"},
    )
    session.refresh(mapping, with_for_update=True)
    session.refresh(table, with_for_update=True)
    require_scope(mapping, table)
    config = mapping.mapping_config or {}
    owner = owner_of(mapping, session=session)
    if (
        config.get("aggregation") != "time_series"
        or config.get("relationship_mappings")
        or table.live_transaction_id is None
        or not is_owned_by(table, owner, session=session)
    ):
        raise ValueError("Source recovery requires a committed entity-only timeline mapping")
    prior = latest_run(session, mapping)
    active = session.exec(
        select(Run.id)
        .where(Run.mapping_id == mapping.id, col(Run.status).in_(ACTIVE_STATUSES))
        .limit(1)
    ).first()
    if (
        active is not None
        or prior is None
        or prior.status not in {"failed", "cancelled"}
        or prior.lease_token is not None
        or (prior.project_id, prior.tenant_id, prior.project_branch_id, prior.datatable_id)
        != (mapping.project_id, mapping.tenant_id, mapping.project_branch_id, table.id)
    ):
        raise ValueError("Source recovery requires a stopped latest scoped run")
    return prior, owner


def _queue(session, mapping, table, prior, plan, actor_id, progress=None):
    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=mapping.tenant_id,
        actor_id=actor_id,
        trigger_kind="manual",
    )
    if run.id == prior.id or run.status not in ACTIVE_STATUSES:
        raise ValueError("Source recovery did not obtain a new queued run")
    run.execution_options = {
        **run.execution_options,
        BOUNDED_RECOVERY_OPTION: plan,
        "timeline_repair_progress": deepcopy(progress or {"source_ids": [], "cells": 0}),
    }
    run.rows_total = plan["source_count"]
    session.add(run)
    return run


def enqueue_timeline_recovery(
    session,
    *,
    mapping,
    table,
    max_entities,
    max_matrices,
    max_cells,
    max_index_changes,
    actor_id=None,
):
    """Pin current inputs and missing-matrix identities; these checks certify no outputs."""
    bounds = (
        (max_entities, 1, 4000),
        (max_matrices, 0, 4000),
        (max_cells, 1, 128_000_000),
        (max_index_changes, 0, 2_000_000),
    )
    if any(type(value) is not int or not low <= value <= high for value, low, high in bounds):
        raise ValueError("Source recovery requires explicit bounded repair and index budgets")
    prior, owner = _stopped_inputs(session, mapping, table)
    if BOUNDED_RECOVERY_OPTION in (prior.execution_options or {}):
        raise ValueError("Resume saved recovery rather than resetting its write budget")
    properties = mapping.mapping_config.get("time_series_properties", [])
    if (
        not 0 < len(properties) <= 1024
        or len({p.get("timestamp_column") for p in properties}) != 1
        or any(p.get("value_type") not in {"number", "string", "boolean"} for p in properties)
    ):
        raise ValueError("Source recovery requires aligned supported timeline definitions")
    fingerprint = definition_fingerprint(properties)
    sources = session.exec(
        select(Source)
        .where(
            Source.mapping_id == mapping.id,
            Source.datatable_id == table.id,
            Source.project_id == mapping.project_id,
            Source.tenant_id == mapping.tenant_id,
            owned_by_clause(Source, owner),
        )
        .limit(max_entities + 1)
        .with_for_update(read=True)
    ).all()
    if not 0 < len(sources) <= max_entities or any(
        source.definition_fingerprint != fingerprint for source in sources
    ):
        raise ValueError("Current timeline sources exceed the admitted scope or definition")
    source_ids = {source.id for source in sources}
    existing = set(
        session.exec(
            select(Matrix.source_ref_id).where(
                col(Matrix.source_ref_id).in_(source_ids),
                Matrix.timestamp_column == properties[0]["timestamp_column"],
            )
        ).all()
    )
    missing = sorted(str(value) for value in source_ids - existing)
    if len(missing) > max_matrices:
        raise ValueError("Missing timeline matrices exceed the admitted repair budget")
    plan = dict(
        version=2,
        kind=KIND,
        latest_prior_run_id=str(prior.id),
        mapping_fingerprint=mapping_content_fingerprint(mapping),
        source_transaction_id=str(table.live_transaction_id),
        schema_fingerprint=mapping.schema_fingerprint,
        definition_fingerprint=fingerprint,
        source_count=len(sources),
        source_ids=sorted(str(value) for value in source_ids),
        repair={"source_ids": missing, "max_matrices": max_matrices, "max_cells": max_cells},
        property_index={"max_entities": max_entities, "max_changes": max_index_changes},
        index_generation=str(uuid4()),
        source_read={
            "files": 1024,
            "decoded_rows": 4_000_000,
            "downloaded_bytes": 768 * 1024**2,
            "seconds": 120,
        },
    )
    return _queue(session, mapping, table, prior, plan, actor_id)


def resume_timeline_recovery(session, *, mapping, table, prior_run_id, actor_id=None):
    """Preserve original repair identities and cumulative costs; reverify on a new lease."""
    prior, _ = _stopped_inputs(session, mapping, table)
    plan = deepcopy((prior.execution_options or {}).get(BOUNDED_RECOVERY_OPTION))
    progress = deepcopy((prior.execution_options or {}).get("timeline_repair_progress"))
    if (
        prior.id != prior_run_id
        or not isinstance(plan, dict)
        or plan.get("version") != 2
        or plan.get("kind") != KIND
        or plan.get("mapping_fingerprint") != mapping_content_fingerprint(mapping)
        or plan.get("source_transaction_id") != str(table.live_transaction_id)
        or plan.get("schema_fingerprint") != mapping.schema_fingerprint
    ):
        raise ValueError("Saved source recovery inputs changed")
    repair = plan.get("repair", {})
    if (
        not isinstance(progress, dict)
        or not isinstance(progress.get("source_ids"), list)
        or len(set(progress["source_ids"])) != len(progress["source_ids"])
        or not set(progress["source_ids"]) <= set(repair.get("source_ids", []))
        or type(progress.get("cells")) is not int
        or progress["cells"] < 0
        or progress["cells"] > repair.get("max_cells", -1)
        or len(progress["source_ids"]) > repair.get("max_matrices", -1)
    ):
        raise ValueError("Saved source recovery repair accounting is invalid")
    plan["resume_parent_run_id"] = str(prior.id)
    plan["index_generation"] = str(uuid4())
    return _queue(session, mapping, table, prior, plan, actor_id, progress)
