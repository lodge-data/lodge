"""Whole-job write limits for recovery's existing property-index worker."""

from backend.modules.ontology.projection.materialization_run_cancellation import (
    BOUNDED_RECOVERY_OPTION,
)
from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
    lock_property_index_parent,
)
from backend.modules.ontology.tabular_mapping.property_index_coverage import coverage_inputs
from backend.modules.ontology.tabular_mapping.property_index_work import work_manifest


def bounded_index_parent(session, run):
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun

    parent = session.get(TabularOntologyMaterializationRun, run.materialization_run_id)
    if parent is None or BOUNDED_RECOVERY_OPTION not in (parent.execution_options or {}):
        return None
    parent = lock_property_index_parent(session, run)
    recovery = parent.execution_options[BOUNDED_RECOVERY_OPTION]
    if not isinstance(recovery, dict) or not (
        recovery.get("version") == 1
        or (recovery.get("version") == 2 and recovery.get("kind") == "source_timeline")
    ):
        raise ValueError("Invalid bounded recovery index plan")
    plan = recovery.get("property_index")
    if not isinstance(plan, dict) or any(
        type(plan.get(key)) is not int or plan[key] < 0 for key in ("max_entities", "max_changes")
    ):
        raise ValueError("Bounded recovery requires an explicit whole-index budget")
    manifest = work_manifest(parent)
    if (
        manifest is None
        or run.rows_total > plan["max_entities"]
        or manifest["entity_count"] != run.rows_total
        or manifest["generation"] != str(run.scratch_generation)
        or manifest.get("coverage_inputs") != coverage_inputs(session, parent)
    ):
        raise ValueError("Bounded index selection exceeds its budget or changed inputs")
    progress = plan.get("progress", {})
    if (
        type(progress.get("changes", 0)) is not int
        or type(progress.get("page_entities", 128)) is not int
        or not 1 <= progress.get("page_entities", 128) <= 128
        or not 0 <= progress.get("changes", 0) <= plan["max_changes"]
        or progress.get("rows", 0) != run.rows_processed
        or progress.get("cursor") != (str(run.cursor_entity_id) if run.cursor_entity_id else None)
        or (progress and progress.get("generation") != str(run.scratch_generation))
    ):
        raise ValueError("Bounded index checkpoint does not match durable worker progress")
    return parent


def bounded_index_page(parent, page):
    from backend.modules.ontology.tabular_mapping.property_index_runs import PropertyIndexPage

    plan = parent.execution_options[BOUNDED_RECOVERY_OPTION]["property_index"]
    size = plan.get("progress", {}).get("page_entities", 128)
    return PropertyIndexPage(page.entity_ids[:size], set())


def reconcile_bounded_index_page(session, *, parent, run, entity_ids, check_cancel):
    from backend.modules.ontology.property_values.entity_bulk import (
        IndexRepairPageLimitExceeded,
        PropertyIndexRepairLimits,
        sync_existing_entity_property_values,
    )

    recovery = parent.execution_options[BOUNDED_RECOVERY_OPTION]
    plan = recovery["property_index"]
    previous = plan.get("progress", {})
    remaining = plan["max_changes"] - previous.get("changes", 0)
    while True:
        try:
            changes = sync_existing_entity_property_values(
                session,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                entity_ids=entity_ids,
                chunk_callback=lambda *_: check_cancel(),
                repair_limits=PropertyIndexRepairLimits(changes=min(2_000, remaining)),
            )
            break
        except IndexRepairPageLimitExceeded as exc:
            if len(entity_ids) <= 1 or (exc.kind == "changes" and remaining < 2_000):
                raise
            # This exception guarantees no DML; invalid ownership is never retried.
            entity_ids = entity_ids[: len(entity_ids) // 2]
    parent.execution_options = {
        **parent.execution_options,
        BOUNDED_RECOVERY_OPTION: {
            **recovery,
            "property_index": {
                **plan,
                "progress": {
                    "generation": str(run.scratch_generation),
                    "rows": run.rows_processed + len(entity_ids),
                    "cursor": str(entity_ids[-1]),
                    "changes": previous.get("changes", 0) + changes,
                    "page_entities": len(entity_ids),
                },
            },
        },
    }
    session.add(parent)
    return entity_ids
