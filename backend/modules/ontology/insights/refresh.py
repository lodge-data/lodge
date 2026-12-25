"""Build complete card snapshots in bounded, consistent transactions."""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import monotonic
from typing import Any, Callable

from sqlalchemy import and_, func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_brief_snapshots import EntityBriefSnapshot
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.time_binding import time_bindings_for_project
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.insights.brief_read import compute_entity_brief
from backend.modules.ontology.insights.entity_brief import signal_patterns
from backend.modules.ontology.insights.freshness import ChangeHorizon, inputs_fence
from backend.modules.ontology.insights.nearby_batch import nearby_active_batch
from backend.modules.ontology.insights.prepared import SURFACE, BriefRequest
from backend.modules.ontology.insights.read_context import brief_read_context
from backend.modules.ontology.insights.scoring import brief_config
from backend.modules.ontology.insights.service import (
    BRIEF_RELATIONSHIP_LIMIT,
    MAX_SIGNAL_DAYS,
    MENTION_WINDOW_LIMIT,
    parse_glance_properties,
)
from backend.modules.ontology.insights.signal_candidates import signal_candidates_batch
from backend.modules.ontology.insights.trend_batch import brief_score_trends_batch
from backend.modules.ontology.mentions.text_mention import text_mention_relationship_types
from backend.modules.ontology.read_cache.recorder import SystemReadRecorder
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_type_windows_for_entities,
)

BATCH_SIZE = 50
PASS_SECONDS = 180
#: A card whose inputs changed is rebuilt at most this often. A project that
#: writes all day rebuilds each card hourly, and one that writes nothing rebuilds
#: only what lapses.
MIN_REBUILD_INTERVAL = timedelta(hours=1)


@dataclass(frozen=True)
class Freshness:
    """What a current card was built from, as of one pass's ``checked_at``.

    ``fence`` is the project's inputs fence now. A card built under another
    fence, or whose time horizon has passed, is stale; it is rebuilt once it is
    older than ``MIN_REBUILD_INTERVAL``. A missing or reconfigured card is
    always pending.
    """

    fence: str
    checked_at: datetime


@dataclass(frozen=True)
class PreparedType:
    name: str
    request: BriefRequest


@dataclass(frozen=True)
class CompletedBrief:
    entity_id: uuid.UUID
    snapshot_id: uuid.UUID | None
    payload: dict[str, Any]
    changes_at: datetime | None


def configured_types(session: Session, project: Project) -> list[PreparedType]:
    rows = session.exec(
        select(EntityTypeDefinition)
        .where(col(EntityTypeDefinition.project_id) == project.id)
        .where(col(EntityTypeDefinition.tenant_id) == project.tenant_id)
        .where(branch_scope_clause(EntityTypeDefinition))
        .order_by(col(EntityTypeDefinition.project_branch_id).desc().nullslast())
    ).all()
    result: list[PreparedType] = []
    seen: set[str] = set()
    for row in rows:
        if row.name in seen:
            continue
        seen.add(row.name)
        config = brief_config(row.summary_card)
        if config is None or row.deprecated_at is not None:
            continue
        score = config.get("score_property")
        days = config.get("signal_days", 7)
        glance = config.get("glance_properties", [])
        if score is not None and (not isinstance(score, str) or len(score) > 128):
            raise ValueError(f"Invalid score property for {row.name}")
        if type(days) is not int or not 1 <= days <= MAX_SIGNAL_DAYS:
            raise ValueError(f"Invalid signal days for {row.name}")
        if not isinstance(glance, list) or not all(isinstance(value, str) for value in glance):
            raise ValueError(f"Invalid glance properties for {row.name}")
        result.append(
            PreparedType(
                row.name,
                BriefRequest(score, days, tuple(parse_glance_properties(",".join(glance)))),
            )
        )
    return sorted(result, key=lambda value: value.name)


def pending_query(project: Project, configured: PreparedType, freshness: Freshness | None):
    """Cards to build: missing or reconfigured, and with ``freshness`` also stale.

    Without ``freshness`` only cards no reader has a current copy of qualify;
    the scheduler asks that to start a pass for them without waiting.
    """
    snapshot = EntityBriefSnapshot
    config_key = configured.request.identity(uuid.UUID(int=0), project)
    pending = (col(snapshot.id).is_(None)) | (col(snapshot.config_key) != config_key)
    if freshness is not None:
        stale = col(snapshot.inputs_fence).is_distinct_from(freshness.fence) | (
            col(snapshot.changes_at) <= freshness.checked_at
        )
        pending |= stale & (col(snapshot.as_of) < freshness.checked_at - MIN_REBUILD_INTERVAL)
    return (
        select(Entity, snapshot)
        .outerjoin(
            snapshot,
            and_(
                col(snapshot.entity_id) == col(Entity.id),
                col(snapshot.project_id) == project.id,
                col(snapshot.tenant_id).is_not_distinct_from(project.tenant_id),
                owned_by_clause(snapshot, current_project_branch_id()),
            ),
        )
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.tenant_id) == project.tenant_id)
        .where(col(Entity.entity_type) == configured.name)
        .where(col(Entity.archived_at).is_(None))
        .where(branch_scope_clause(Entity))
        .where(pending)
    )


def pending_batch_query(project: Project, configured: PreparedType, freshness: Freshness):
    """Choose a narrow bounded batch before loading complete entities and cards."""
    snapshot = EntityBriefSnapshot
    pending = (
        pending_query(project, configured, freshness)
        .with_only_columns(
            col(Entity.id).label("entity_id"),
            col(snapshot.id).label("snapshot_id"),
            col(snapshot.as_of).label("as_of"),
        )
        .limit(BATCH_SIZE)
        .cte("pending_briefs")
        .prefix_with("MATERIALIZED")
    )
    return (
        select(Entity, snapshot)
        .select_from(pending)
        .join(Entity, col(Entity.id) == pending.c.entity_id)
        .outerjoin(snapshot, col(snapshot.id) == pending.c.snapshot_id)
        .order_by(pending.c.as_of.asc().nulls_first(), pending.c.entity_id)
    )


def refresh_batch(
    session: Session,
    *,
    project: Project,
    configured: PreparedType,
    freshness: Freshness,
    check_cancelled: Callable[[], None],
) -> int:
    """Publish a bounded batch with its audit, or publish none on failure.

    Runs only while the project is caller-invariant: it has no access tuple, so
    no record, protected value or operation requirement (embed included) can
    differ between readers, and the system connection's complete view is the
    view every reader, public ones included, has. Restricted projects serve
    every card from the governed live read instead.
    """
    rows = session.exec(pending_batch_query(project, configured, freshness)).all()
    if not rows:
        return 0
    # Read in this batch's own view: a write since the pass began moves the
    # fence, and these cards must not claim inputs they were not built from.
    # No fence means the project is no longer caller-invariant.
    fence = inputs_fence(session, project.id)
    if fence is None:
        return 0
    # A PostgreSQL transaction timestamp names the same repeatable-read view as
    # every relationship, time series and nearby read in this batch.
    now = session.execute(select(func.transaction_timestamp())).scalar_one()
    completed: list[CompletedBrief] = []
    project_id, tenant_id = project.id, project.tenant_id
    # Each card's horizon collects from the shared batch reads and its own.
    horizons = {entity.id: ChangeHorizon(now) for entity, _ in rows}
    geo_bindings = geo_bindings_for_project(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    nearby = nearby_active_batch(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        subjects={
            entity.id: (geo_bindings.get(entity.entity_type), entity.properties or {})
            for entity, _ in rows
        },
        geo_bindings=geo_bindings,
        time_bindings=time_bindings_for_project(
            session, project_id=project.id, tenant_id=project.tenant_id
        ),
        now=now,
        horizons=horizons,
    )
    mention_types = text_mention_relationship_types(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    windows = relationship_read_model_type_windows_for_entities(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_ids=[entity.id for entity, _ in rows],
        limit_per_type=BRIEF_RELATIONSHIP_LIMIT,
        type_limits={
            row.name: MENTION_WINDOW_LIMIT
            for row in mention_types
            if row.to_entity_type in ("*", configured.name)
        },
    )
    context_ids = {entity.id for entity, _ in rows}
    window_names: dict[uuid.UUID, list[str]] = {}
    for subject_id, (window_rows, _) in windows.items():
        names = []
        for row in window_rows:
            try:
                neighbour_id = uuid.UUID(str(row.get("entity_id")))
            except (TypeError, ValueError):
                continue
            context_ids.add(neighbour_id)
            names.append(str(row.get("entity_name") or ""))
        window_names[subject_id] = names
    signals = None
    if not any(row.to_entity_type in ("*", configured.name) for row in mention_types):
        signals = signal_candidates_batch(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            subjects={
                entity.id: signal_patterns(entity.canonical_name, window_names.get(entity.id, []))
                for entity, _ in rows
            },
            timed_types=sorted(
                time_bindings_for_project(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                )
            ),
            since=now - timedelta(days=configured.request.signal_days),
        )
    trends = brief_score_trends_batch(
        session,
        project=project,
        entities=[entity for entity, _ in rows],
        now=now,
    )
    for value in nearby.values():
        context_ids.update(uuid.UUID(row["id"]) for row in value["active"])
    if signals is not None:
        context_ids.update(entity.id for candidates in signals.values() for entity, _ in candidates)
    read_context = brief_read_context(
        session,
        project=project,
        entity_ids=context_ids,
    )
    for entity, snapshot in rows:
        check_cancelled()
        changes = horizons[entity.id]
        payload = compute_entity_brief(
            session,
            entity=entity,
            project=project,
            score_property=configured.request.score_property,
            signal_days=configured.request.signal_days,
            glance_properties=configured.request.glance_properties,
            include_nearby=True,
            now=now,
            relationship_window=windows.get(entity.id, ([], {})),
            nearby_context=nearby[entity.id],
            trend_context=trends[entity.id],
            signal_context=signals[entity.id] if signals is not None else None,
            read_context=read_context,
            mention_types_context=mention_types,
            changes=changes,
        )
        completed.append(
            CompletedBrief(entity.id, snapshot.id if snapshot else None, payload, changes.at)
        )
    check_cancelled()
    if session.connection().get_isolation_level() == "REPEATABLE READ":
        # Keep the consistent data view, but release it before appending to the
        # global audit chain. Under repeatable read another audit append would
        # otherwise make the watermark update fail with a serialization error.
        session.rollback()
        session.connection(execution_options={"isolation_level": "READ COMMITTED"})
    refreshed_project = session.get(Project, project_id, populate_existing=True)
    if refreshed_project is None or refreshed_project.tenant_id != tenant_id:
        raise ValueError("Card refresh project scope changed before publication")
    project = refreshed_project
    for result in completed:
        snapshot = (
            session.get(EntityBriefSnapshot, result.snapshot_id) if result.snapshot_id else None
        )
        if snapshot is not None and snapshot.as_of > now:
            continue
        if snapshot is None:
            snapshot = EntityBriefSnapshot(
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=current_project_branch_id(),
                entity_id=result.entity_id,
                request_key=configured.request.identity(result.entity_id, project),
                config_key=configured.request.identity(uuid.UUID(int=0), project),
                as_of=now,
                inputs_fence=fence,
                changes_at=result.changes_at,
                payload=result.payload,
            )
        else:
            snapshot.as_of, snapshot.payload = now, result.payload
            snapshot.inputs_fence, snapshot.changes_at = fence, result.changes_at
            snapshot.request_key = configured.request.identity(result.entity_id, project)
            snapshot.config_key = configured.request.identity(uuid.UUID(int=0), project)
        session.add(snapshot)
    check_cancelled()
    # The required audit recorder commits its event and these snapshots in the
    # same transaction. No cache row is visible before that boundary.
    SystemReadRecorder(project.id)(
        session,
        surface=SURFACE,
        details={"entity_ids": [str(row.entity_id) for row in completed], "as_of": now.isoformat()},
    )
    return len(rows)


def refresh_project(
    project_id: uuid.UUID,
    *,
    session_factory: Callable[[], AbstractContextManager[Session]],
    check_cancelled: Callable[[], None],
    report: Callable[..., None],
    clock: Callable[[], float] = monotonic,
    should_yield: Callable[[Session], bool] | None = None,
) -> dict[str, int | bool]:
    """Build every card that is missing, reconfigured or stale; never wait for a
    browser to visit it. A pass over a project whose data and time windows have
    not moved finds nothing to do."""
    started = clock()
    with session_factory() as session:
        project = session.get(Project, project_id)
        if project is None:
            raise ValueError("Card refresh project not found")
        fence = inputs_fence(session, project_id)
        if fence is None:
            report("cards_restricted", items=0, total=0, force=True)
            return {"prepared": 0, "total": 0, "complete": False}
        # One instant for the whole pass, so the total and every batch agree on
        # which cards are stale and a card built during the pass is not revisited.
        freshness = Freshness(
            fence, session.execute(select(func.transaction_timestamp())).scalar_one()
        )
        types = configured_types(session, project)
        total = sum(
            int(
                session.exec(
                    select(func.count()).select_from(
                        pending_query(project, configured, freshness).subquery()
                    )
                ).one()
            )
            for configured in types
        )
    completed = 0
    report("preparing_cards", items=0, total=total, force=True)
    while completed < total and clock() - started < PASS_SECONDS:
        advanced = 0
        for configured in types:
            check_cancelled()
            if clock() - started >= PASS_SECONDS:
                break
            with session_factory() as session:
                if should_yield is not None and should_yield(session):
                    report("cards_pending", items=completed, total=total, force=True)
                    return {"prepared": completed, "total": total, "complete": False}
                project = session.get(Project, project_id)
                if project is None:
                    raise ValueError("Card refresh project no longer exists")
                count = refresh_batch(
                    session,
                    project=project,
                    configured=configured,
                    freshness=freshness,
                    check_cancelled=check_cancelled,
                )
            advanced += count
            completed += count
            report("preparing_cards", items=completed, total=total)
        if not advanced:
            break
    report(
        "cards_ready" if completed >= total else "cards_pending",
        items=completed,
        total=total,
        force=True,
    )
    return {"prepared": completed, "total": total, "complete": completed >= total}
