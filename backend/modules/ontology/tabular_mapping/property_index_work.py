"""Certify the exact detached index selection once, without retaining source rows."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, insert, literal, union
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.sql import CompoundSelect, Select
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunEntity
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import (
    TabularOntologyPropertyIndexRun,
    TabularPropertyIndexWorkEntity,
)
from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
    GRAPH_REFRESH_OPTION,
    validate_property_index_scope,
)

WORK_OPTION = "property_index_work"


def work_manifest(parent: TabularOntologyMaterializationRun) -> dict[str, Any] | None:
    value = (parent.execution_options or {}).get(WORK_OPTION)
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError("Property index work manifest has an unsupported version")
    count = value.get("entity_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("Property index work manifest has an invalid entity count")
    try:
        uuid.UUID(value["generation"])
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Property index work manifest has an invalid generation") from exc
    return value


def certify_index_work(
    session: Session,
    *,
    parent: TabularOntologyMaterializationRun,
    generation: uuid.UUID | None,
    rows_total: int,
    force_full: bool = False,
) -> int:
    """Use all accepted outputs until a successful compatible baseline covers them."""
    from backend.modules.ontology.tabular_mapping.property_index_coverage import (
        coverage_inputs,
        has_compatible_baseline,
    )

    manifest = work_manifest(parent)
    if manifest is not None and not force_full:
        if manifest.get("generation") != str(generation):
            raise ValueError("Property index selection changed after certification")
        return manifest["entity_count"]
    if generation is None:
        # Legacy inline callers retain their existing uncertified path. Native
        # terminal publication and explicit coverage repair always have a generation.
        return rows_total
    inputs = coverage_inputs(session, parent)
    full = force_full or not has_compatible_baseline(session, parent, inputs)
    work = TabularPropertyIndexWorkEntity
    selection: Select[Any]
    if full:
        contribution = EntityTabularContribution
        selection = (
            select(literal(parent.id), literal(generation), col(contribution.entity_id))
            .where(
                col(contribution.mapping_id) == parent.mapping_id,
                col(contribution.project_id) == parent.project_id,
                col(contribution.tenant_id).is_not_distinct_from(parent.tenant_id),
                owned_by_clause(contribution, parent.project_branch_id),
                col(contribution.datatable_id) == parent.datatable_id,
                col(contribution.entity_id).is_not(None),
                col(contribution.relationship_id).is_(None),
                col(contribution.error).is_(None),
            )
            .distinct()
        )
    else:
        scratch = TabularMaterializationRunEntity
        selection = (
            select(col(scratch.run_id), literal(generation), col(scratch.entity_id))
            .where(
                col(scratch.run_id) == parent.id,
                col(scratch.generation) == generation,
                col(scratch.is_new).is_(True)
                | col(scratch.changed).is_(True)
                | col(scratch.property_purged).is_(True),
            )
            .distinct()
        )
    session.execute(
        insert(work).from_select(["materialization_run_id", "generation", "entity_id"], selection)
    )
    if full:
        # Removed bindings can still require typed-row purges. Preserve both the
        # current attempt's changed IDs and any previous certified generation.
        scratch = TabularMaterializationRunEntity
        extra: Select[Any] | CompoundSelect[Any] = select(
            literal(parent.id), literal(generation), col(scratch.entity_id)
        ).where(
            col(scratch.run_id) == parent.id,
            col(scratch.generation) == generation,
            col(scratch.is_new).is_(True)
            | col(scratch.changed).is_(True)
            | col(scratch.property_purged).is_(True),
        )
        if manifest is not None:
            extra = union(
                extra,
                select(literal(parent.id), literal(generation), col(work.entity_id)).where(
                    col(work.materialization_run_id) == parent.id,
                    col(work.generation) == uuid.UUID(manifest["generation"]),
                ),
            )
        session.execute(
            pg_insert(work)
            .from_select(
                ["materialization_run_id", "generation", "entity_id"],
                extra,
            )
            .on_conflict_do_nothing()
        )
    count = selection_count(session, parent.id, generation)
    if not full and count != rows_total:
        raise ValueError("Property index work selection does not match the completed parent count")
    _inherit_unfinished_work(session, parent, generation)
    count = selection_count(session, parent.id, generation)
    parent.execution_options = {
        **(parent.execution_options or {}),
        WORK_OPTION: {
            "version": 1,
            "entity_count": count,
            "generation": str(generation),
            "coverage_inputs": inputs,
            "selection": "full" if full else "delta",
        },
    }
    session.add(parent)
    return count


def selection_count(session: Session, parent_id: uuid.UUID, generation: uuid.UUID) -> int:
    work = TabularPropertyIndexWorkEntity
    return session.exec(
        select(func.count())
        .select_from(work)
        .where(
            col(work.materialization_run_id) == parent_id,
            col(work.generation) == generation,
        )
    ).one()


def _inherit_unfinished_work(
    session: Session, parent: TabularOntologyMaterializationRun, generation: uuid.UUID
) -> None:
    prior = TabularOntologyMaterializationRun
    work = TabularPropertyIndexWorkEntity
    parents = session.exec(
        select(prior)
        .where(
            col(prior.id) != parent.id,
            col(prior.mapping_id) == parent.mapping_id,
            col(prior.project_id) == parent.project_id,
            col(prior.tenant_id).is_not_distinct_from(parent.tenant_id),
            col(prior.project_branch_id).is_not_distinct_from(parent.project_branch_id),
            col(prior.execution_options)[GRAPH_REFRESH_OPTION]["state"].astext == "waiting",
        )
        .order_by(col(prior.id))
        .with_for_update()
    ).all()
    for previous in parents:
        manifest = work_manifest(previous)
        if manifest is None:
            raise ValueError(
                "An earlier index has uncertified unfinished work; it cannot be superseded"
            )
        child = session.exec(
            select(TabularOntologyPropertyIndexRun).where(
                col(TabularOntologyPropertyIndexRun.materialization_run_id) == previous.id,
                col(TabularOntologyPropertyIndexRun.is_current).is_(True),
            )
        ).one_or_none()
        previous_generation = uuid.UUID(manifest["generation"])
        count = selection_count(session, previous.id, previous_generation)
        if count != manifest["entity_count"]:
            raise ValueError("An earlier certified index selection is incomplete")
        selection = select(literal(parent.id), literal(generation), col(work.entity_id)).where(
            col(work.materialization_run_id) == previous.id,
            col(work.generation) == previous_generation,
        )
        if child is not None:
            marker = previous.execution_options[GRAPH_REFRESH_OPTION]
            if marker.get("child_run_id") != str(child.id):
                raise ValueError(
                    "Earlier property index dependency does not match its current child"
                )
            validate_index_checkpoint(session, previous, child, count)
        if child is not None and child.cursor_entity_id is not None:
            selection = selection.where(col(work.entity_id) > child.cursor_entity_id)
        session.execute(
            pg_insert(work)
            .from_select(["materialization_run_id", "generation", "entity_id"], selection)
            .on_conflict_do_nothing()
        )


def validate_index_checkpoint(
    session: Session,
    parent: TabularOntologyMaterializationRun,
    child: TabularOntologyPropertyIndexRun,
    count: int,
) -> None:
    validate_property_index_scope(parent, child)
    manifest = work_manifest(parent)
    if manifest is None or manifest.get("generation") != str(child.scratch_generation):
        raise ValueError("The index checkpoint does not match its certified generation")
    work = TabularPropertyIndexWorkEntity
    processed = (
        session.exec(
            select(func.count())
            .select_from(work)
            .where(
                col(work.materialization_run_id) == parent.id,
                col(work.generation) == child.scratch_generation,
                col(work.entity_id) <= child.cursor_entity_id,
            )
        ).one()
        if child.cursor_entity_id is not None
        else 0
    )
    if child.rows_total != count or child.rows_processed != processed:
        raise ValueError("The index checkpoint does not match its certified selection")
