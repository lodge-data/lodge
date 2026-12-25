"""Durable, resumable typed-property indexing after graph materialization."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.runtime import RunKind, claim_run, report_progress
from backend.core.runtime.sessions import SessionFactory
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationRunEntity,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_property_index import (
    PROPERTY_INDEX_RUN_STATUSES,
    TabularOntologyPropertyIndexRun,
    TabularPropertyIndexWorkEntity,
)

PROPERTY_INDEX_CHUNK_SIZE = 10_000
PROPERTY_INDEX_RECONCILE_CHUNK_SIZE = 500


class PropertyIndexCancelled(Exception):
    """Raised at a chunk boundary after an operator requests cancellation."""


def _actor() -> Any:
    """The actor ``dispatch`` sends to and recovery reads pending offers of.

    Imported on use: the worker module imports back into this one.
    """

    from backend.workers.tabular_property_index import run_tabular_property_index_actor

    return run_tabular_property_index_actor


def dispatch_property_index_run(
    *, run_id: uuid.UUID, project_branch_id: uuid.UUID | None = None
) -> None:

    _actor().send(
        str(run_id),
        project_branch_id=str(project_branch_id) if project_branch_id is not None else None,
    )


PROPERTY_INDEX_RUN_KIND = RunKind(
    name="tabular_property_index",
    model=TabularOntologyPropertyIndexRun,
    statuses=PROPERTY_INDEX_RUN_STATUSES,
    work_unit="entity",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=60),
    reclaim_grace=timedelta(minutes=5),
    # Aligned with the parent materialization kind (45 min / 24 h): the child
    # indexes the same multi-million-entity output and its long set-based
    # stages are just as quiet as the parent's write stages.
    stall_after=timedelta(minutes=45),
    queued_stall_after=timedelta(minutes=5),
    dispatch_ttl=timedelta(minutes=2),
    max_duration=timedelta(hours=24),
    max_attempts=5,
    statement_timeout=timedelta(minutes=10),
    lock_timeout=timedelta(seconds=10),
    # A dead worker may have received cancellation after its last checkpoint.
    # Re-dispatch is how the replacement observes the persisted request and
    # terminalizes it; skipping it would leave the row active forever.
    cancel_requested_field=None,
    dispatch=dispatch_property_index_run,
    offer_actor=_actor,
)


def schedule_property_index_run(
    session: Session,
    *,
    materialization_run: TabularOntologyMaterializationRun,
    rows_total: int | None = None,
    scratch_generation: uuid.UUID | None = None,
) -> TabularOntologyPropertyIndexRun:
    """Create the authoritative queued row exactly once inside the graph transaction."""

    existing = session.exec(
        select(TabularOntologyPropertyIndexRun).where(
            col(TabularOntologyPropertyIndexRun.materialization_run_id) == materialization_run.id,
            col(TabularOntologyPropertyIndexRun.is_current).is_(True),
        )
    ).first()
    if existing is not None:
        return existing
    total = rows_total
    if total is None:
        total = int(
            session.exec(
                select(func.count(func.distinct(EntityTabularContribution.entity_id))).where(
                    col(EntityTabularContribution.materialization_run_id) == materialization_run.id,
                    col(EntityTabularContribution.entity_id).is_not(None),
                )
            ).one()
            or 0
        )
    from backend.modules.ontology.tabular_mapping.property_index_work import certify_index_work

    total = certify_index_work(
        session, parent=materialization_run, generation=scratch_generation, rows_total=max(0, total)
    )
    now = utcnow()
    run = TabularOntologyPropertyIndexRun(
        tenant_id=materialization_run.tenant_id,
        project_id=materialization_run.project_id,
        project_branch_id=materialization_run.project_branch_id,
        mapping_id=materialization_run.mapping_id,
        materialization_run_id=materialization_run.id,
        scratch_generation=scratch_generation,
        status="queued_v2" if scratch_generation is not None else "queued",
        rows_total=max(0, total),
        work_units_total=max(0, total),
        deadline_at=PROPERTY_INDEX_RUN_KIND.deadline_from(now),
        last_dispatched_at=now,
        dispatch_expires_at=now + PROPERTY_INDEX_RUN_KIND.dispatch_ttl,
        dispatch_count=1,
    )
    session.add(run)
    session.flush()
    return run


def entity_created_by_run_without_typed_rows(run_created_at: datetime | Any) -> Any:
    """Predicate: the run CREATED this entity, and nothing has typed it yet.

    Selecting the typed-sidecar fast lane is a blind insert ("cannot have
    typed rows yet"), so over-including an entity that already has typed rows
    would duplicate them. Two guards:

    - ``created_at >= run.created_at``: refresh never touches ``created_at``,
      and every attempt starts after the run row was enqueued, so an entity
      that predates the run was refreshed, not created;
    - no typed sidecar row exists yet: the parallel value-insert shards
      commit independently, so a kill during that stage can leave typed rows
      for genuinely-new entities. Those take the existing-entity upsert lane,
      which is exactly the reconciliation that lane's contract names for a
      crashed partial write.

    Under-inclusion is safe (the existing lane is a full diff sync); both
    guards err in that direction. Materialization resume and the detached
    property-index child classify with this one predicate.
    """

    return and_(
        col(Entity.created_at) >= run_created_at,
        ~sa_select(1).where(col(OntologyPropertyValue.entity_id) == col(Entity.id)).exists(),
    )


@dataclass(frozen=True)
class PropertyIndexPage:
    """One page of a run's entities, split the way the inline path splits them."""

    entity_ids: list[uuid.UUID]
    new_entity_ids: set[uuid.UUID]


def property_index_entity_page(
    session: Session, run: TabularOntologyPropertyIndexRun
) -> PropertyIndexPage:
    """Keep bulk inserts large, but checkpoint costly reconciliation chunks."""

    page = _property_index_candidate_page(session, run)
    if len(page.entity_ids) > PROPERTY_INDEX_RECONCILE_CHUNK_SIZE and len(
        page.new_entity_ids
    ) < len(page.entity_ids):
        # Preserve the ordered prefix so the durable cursor never skips work.
        # Classification is bounded to the original candidate page; all-new
        # pages retain their set-based insert size.
        ids = page.entity_ids[:PROPERTY_INDEX_RECONCILE_CHUNK_SIZE]
        return PropertyIndexPage(ids, page.new_entity_ids.intersection(ids))
    return page


def _property_index_candidate_page(
    session: Session, run: TabularOntologyPropertyIndexRun
) -> PropertyIndexPage:
    """Next page of the run's entities whose ``properties`` the run wrote.

    Every entity the run created, changed, or purged carries one of the
    run's projection run ids; a prior entity found identical to its source
    row was never written, keeps its earlier stamp, and keeps its typed
    rows. Each id arrives classified: ``new_entity_ids`` are the ones the
    parent run created and nothing has typed yet, so the child can hand them
    to the same set-based fast lane the inline path uses instead of the full
    diff sync.
    """

    from backend.modules.ontology.tabular_mapping.property_index_work import work_manifest

    parent = session.get(TabularOntologyMaterializationRun, run.materialization_run_id)
    manifest = work_manifest(parent) if parent is not None else None
    if manifest is not None:
        assert parent is not None
        if (
            run.rows_total != manifest["entity_count"]
            or str(run.scratch_generation) != manifest["generation"]
        ):
            raise ValueError("Property index total does not match its certified selection")
        work = TabularPropertyIndexWorkEntity
        stmt = (
            select(col(work.entity_id))
            .where(
                col(work.materialization_run_id) == run.materialization_run_id,
                col(work.generation) == run.scratch_generation,
            )
            .order_by(col(work.entity_id))
            .limit(PROPERTY_INDEX_CHUNK_SIZE)
        )
        if run.cursor_entity_id is not None:
            stmt = stmt.where(col(work.entity_id) > run.cursor_entity_id)
        ids = list(session.exec(stmt).all())
        if not ids and run.rows_processed != run.rows_total:
            raise ValueError("Certified property index work is missing before its checkpoint")
        new_ids = (
            set(
                session.scalars(
                    select(Entity.id).where(
                        col(Entity.id).in_(ids),
                        entity_created_by_run_without_typed_rows(parent.created_at),
                    )
                )
            )
            if ids
            else set()
        )
        return PropertyIndexPage(entity_ids=ids, new_entity_ids=new_ids)
    if run.scratch_generation is not None:
        scratch_page = _property_index_scratch_page(session, run)
        if scratch_page.entity_ids or run.rows_processed >= run.rows_total:
            return scratch_page
        # UNLOGGED scratch is truncated by PostgreSQL crash recovery. Fall
        # back to the durable contribution/projection evidence rather than
        # incorrectly completing a partially indexed run.
    return _property_index_durable_page(session, run)


def _property_index_scratch_page(
    session: Session, run: TabularOntologyPropertyIndexRun
) -> PropertyIndexPage:
    entity = TabularMaterializationRunEntity
    stmt = (
        select(col(entity.entity_id), func.bool_or(col(entity.is_new)))
        .where(
            col(entity.run_id) == run.materialization_run_id,
            col(entity.generation) == run.scratch_generation,
            col(entity.is_new).is_(True)
            | col(entity.changed).is_(True)
            | col(entity.property_purged).is_(True),
        )
        .group_by(col(entity.entity_id))
        .order_by(col(entity.entity_id))
        .limit(PROPERTY_INDEX_CHUNK_SIZE)
    )
    if run.cursor_entity_id is not None:
        stmt = stmt.where(col(entity.entity_id) > run.cursor_entity_id)
    rows = session.execute(stmt).all()
    entity_ids = [entity_id for entity_id, _is_new in rows]
    new_candidates = {entity_id for entity_id, is_new in rows if is_new}
    if not new_candidates:
        return PropertyIndexPage(entity_ids=entity_ids, new_entity_ids=set())
    already_typed = set(
        session.scalars(
            select(OntologyPropertyValue.entity_id).where(
                col(OntologyPropertyValue.entity_id).in_(new_candidates),
                col(OntologyPropertyValue.project_id) == run.project_id,
                (
                    col(OntologyPropertyValue.tenant_id).is_(None)
                    if run.tenant_id is None
                    else col(OntologyPropertyValue.tenant_id) == run.tenant_id
                ),
            )
        )
    )
    return PropertyIndexPage(
        entity_ids=entity_ids,
        new_entity_ids=new_candidates.difference(already_typed),
    )


def _property_index_durable_page(
    session: Session, run: TabularOntologyPropertyIndexRun
) -> PropertyIndexPage:
    run_projection_ids = select(OntologyProjectionRun.id).where(
        OntologyProjectionRun.metadata_json["tabular_materialization_run_id"].astext
        == str(run.materialization_run_id)
    )
    stmt = (
        select(EntityTabularContribution.entity_id)
        .join(Entity, col(Entity.id) == col(EntityTabularContribution.entity_id))
        .where(
            col(EntityTabularContribution.materialization_run_id) == run.materialization_run_id,
            col(EntityTabularContribution.entity_id).is_not(None),
            col(Entity.projection_run_id).in_(run_projection_ids),
        )
        .distinct()
        .order_by(col(EntityTabularContribution.entity_id))
        .limit(PROPERTY_INDEX_CHUNK_SIZE)
    )
    if run.cursor_entity_id is not None:
        stmt = stmt.where(col(EntityTabularContribution.entity_id) > run.cursor_entity_id)
    entity_ids = [row for row in session.exec(stmt).all() if row is not None]
    if not entity_ids:
        return PropertyIndexPage(entity_ids=[], new_entity_ids=set())
    # Classified as a second probe over the page's own ids, not as a column
    # of the page query: DISTINCT + ORDER BY evaluates every selected
    # expression for the run's whole remaining id set before LIMIT applies,
    # which would re-probe the typed-row index for every entity on every
    # page (quadratic in run size). This is one index-only pass per page.
    parent_created_at = (
        select(TabularOntologyMaterializationRun.created_at)
        .where(col(TabularOntologyMaterializationRun.id) == run.materialization_run_id)
        .scalar_subquery()
    )
    new_entity_ids = set(
        session.scalars(
            sa_select(col(Entity.id)).where(
                col(Entity.id).in_(entity_ids),
                entity_created_by_run_without_typed_rows(parent_created_at),
            )
        )
    )
    return PropertyIndexPage(entity_ids=entity_ids, new_entity_ids=new_entity_ids)


def assert_property_index_not_cancelled(session: Session, run_id: uuid.UUID) -> None:
    requested = session.exec(
        select(TabularOntologyPropertyIndexRun.cancel_requested_at).where(
            col(TabularOntologyPropertyIndexRun.id) == run_id
        )
    ).one()
    if requested is not None:
        raise PropertyIndexCancelled


def record_property_index_progress(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    done: int,
    total: int,
    cursor_entity_id: uuid.UUID,
    telemetry: Mapping[str, object],
    session_factory: SessionFactory,
) -> None:
    report_progress(
        PROPERTY_INDEX_RUN_KIND,
        run_id,
        lease_token=lease_token,
        done=done,
        total=total,
        stage="indexing_properties",
        values={
            "rows_processed": done,
            "rows_total": total,
            "cursor_entity_id": cursor_entity_id,
            "telemetry": telemetry,
        },
        session_factory=session_factory,
    )


def record_property_index_telemetry(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    done: int,
    total: int,
    telemetry: Mapping[str, object],
    session_factory: SessionFactory,
) -> None:
    """Persist cumulative measurements without manufacturing progress."""

    report_progress(
        PROPERTY_INDEX_RUN_KIND,
        run_id,
        lease_token=lease_token,
        done=done,
        total=total,
        values={"telemetry": telemetry},
        session_factory=session_factory,
    )


def record_property_index_stage(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    stage: str,
    done: int,
    total: int | None,
    telemetry: Mapping[str, object] | None = None,
    session_factory: SessionFactory,
) -> None:
    """Persist a per-page stage boundary through the run's lease fence."""

    now = utcnow()
    values: dict[str, Any] = {
        "rows_processed": done,
        "active_stage_started_at": now,
        "active_stage_heartbeat_at": now,
    }
    if total is not None:
        values["rows_total"] = total
    if telemetry is not None:
        values["telemetry"] = telemetry
    report_progress(
        PROPERTY_INDEX_RUN_KIND,
        run_id,
        lease_token=lease_token,
        done=done,
        total=total,
        stage=stage,
        values=values,
        session_factory=session_factory,
    )


def request_property_index_cancellation(
    session: Session, run: TabularOntologyPropertyIndexRun
) -> None:
    if run.status not in PROPERTY_INDEX_RUN_STATUSES.terminal and run.cancel_requested_at is None:
        run.cancel_requested_at = utcnow()
        session.add(run)


__all__ = [
    "PROPERTY_INDEX_CHUNK_SIZE",
    "PROPERTY_INDEX_RUN_KIND",
    "PropertyIndexCancelled",
    "PropertyIndexPage",
    "assert_property_index_not_cancelled",
    "claim_run",
    "dispatch_property_index_run",
    "entity_created_by_run_without_typed_rows",
    "property_index_entity_page",
    "record_property_index_progress",
    "record_property_index_stage",
    "record_property_index_telemetry",
    "request_property_index_cancellation",
    "schedule_property_index_run",
]
