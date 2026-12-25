"""Write edits that waited back to their sources: a merged branch's, and Main's queue.

Two kinds of edit wait. A branch edit waits for its merge. An edit on Main
whose source Lodge may not edit yet (no edit permission, a login to
reconnect) is kept in Lodge, held, and queued (``plan.py``'s ``waiting``);
``write_back_waiting_edits`` writes it once the setup step is done. Both
are written the same way, described below for a merge.

An edit made on a branch is kept in Lodge, held against the source value it
was made over (``holds.py``), and recorded as not yet written with the
branch's id (``plan.BRANCH_REASON``). Once the merge has committed, Main
shows the branch's values, and each such edit is written here.

The write is the edit's own write on Main: the record's current value is
planned against the source as Lodge has it now (``scope.note_source_edit``),
armed with the value the branch edit was made against. A source that has
changed since is a conflict under the mapping's policy: refused, or
overwritten with the source value kept in history. Several cells of one edit
are put back when a later one is refused. Every attempt is a ledger row on
Main, and the branch's rows are resolved by it.

The merge has already committed, so a refused or unwritable edit cannot undo
it. It stays as Main's value, held as not written: under "refuse" the next
sync brings the source's newer value back into Lodge; under "Lodge edit wins"
it stays and is listed on Main for a retry. Edits a merge left out move with
the residual branch and are written when that branch merges.

Each edit is written and resolved in its own transaction, keyed by its
ledger row, so a merge interrupted halfway resumes where it stopped and a
provider retry is recognized as the same write.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from collections.abc import Callable
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranchChange
from backend.models.tables.source_writebacks import (
    STATUS_NOT_WRITTEN,
    STATUS_QUEUED,
    SourceWriteback,
)
from backend.modules.ontology.source_writeback.holds import holds_of, snapshot
from backend.modules.ontology.source_writeback.plan import plan_edit
from backend.modules.ontology.source_writeback.scope import (
    SourceWritebackRefused,
    note_source_edit,
)

Key = tuple[uuid.UUID, str, uuid.UUID]


def _open(status: str, *where: Any) -> Any:
    return (
        select(SourceWriteback)
        .where(
            SourceWriteback.status == status,
            col(SourceWriteback.resolved_at).is_(None),
            col(SourceWriteback.entity_id).is_not(None),
            col(SourceWriteback.mapping_id).is_not(None),
            *where,
        )
        .order_by(col(SourceWriteback.created_at), col(SourceWriteback.id))
        .execution_options(include_all_project_branches=True)
    )


def _grouped(rows: Any) -> dict[Key, list]:
    edits: dict[Key, list[SourceWriteback]] = defaultdict(list)
    for row in rows:
        assert row.entity_id is not None and row.mapping_id is not None
        edits[(row.entity_id, row.property_name, row.mapping_id)].append(row)
    return edits


def _waiting(session: Session, project_id: uuid.UUID, branch_id: uuid.UUID) -> dict[Key, list]:
    return _grouped(
        session.exec(
            _open(
                STATUS_NOT_WRITTEN,
                SourceWriteback.project_id == project_id,
                SourceWriteback.project_branch_id == branch_id,
            )
        ).all()
    )


def _logical_ids(
    session: Session, branch_id: uuid.UUID, ids: set[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Branch working copy id -> the Main record it was forked from, which the merge updates."""
    if not ids:
        return {}
    rows = session.exec(
        select(ProjectBranchChange.resource_id, ProjectBranchChange.logical_resource_id)
        .where(
            ProjectBranchChange.branch_id == branch_id,
            ProjectBranchChange.resource_kind == "entity",
            col(ProjectBranchChange.resource_id).in_(ids),
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    return {resource: logical for resource, logical in rows if logical is not None}


def _held(
    session: Session, key: Key, entity_ids: list[uuid.UUID]
) -> tuple[Entity, dict[str, Any]] | None:
    """The first of ``entity_ids`` in the current scope that still holds this edit unwritten."""
    _entity_id, name, mapping_id = key
    for entity_id in entity_ids:
        entity = visible_scoped_row_or_none(session, Entity, entity_id)
        if entity is None:
            continue
        hold = snapshot(holds_of(entity.properties), name, mapping_id)
        return (entity, hold) if hold and not hold.get("written") else None
    return None


def _current_value(session: Session, entity: Entity, name: str) -> tuple[bool, Any, str | None]:
    from backend.modules.ontology.property_writes.schema import write_schemas_by_type
    from backend.modules.ontology.record_rendering import render_entity

    properties = (render_entity(session, entity) or {}).get("properties") or {}
    if name not in properties:
        return False, None, None
    schema = write_schemas_by_type(
        session,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        entity_types=[entity.entity_type],
        property_names=[name],
    ).get(entity.entity_type)
    return True, properties[name], schema.time_varying(name) if schema is not None else None


def _settle(session: Session, ids: list[uuid.UUID], *, by: uuid.UUID | None) -> None:
    now = utcnow()
    for row in session.exec(
        select(SourceWriteback)
        .where(col(SourceWriteback.id).in_(ids))
        .execution_options(include_all_project_branches=True)
    ).all():
        row.resolved_at = now
        row.resolved_by = by
        session.add(row)


def _move(session: Session, ids: list[uuid.UUID], branch_id: uuid.UUID | None) -> None:
    for row in session.exec(
        select(SourceWriteback)
        .where(col(SourceWriteback.id).in_(ids))
        .execution_options(include_all_project_branches=True)
    ).all():
        row.project_branch_id = branch_id
        session.add(row)


def _author(rows: list[SourceWriteback]) -> tuple[uuid.UUID | None, bool]:
    """Who the later write runs as: the latest editor, unattended if any edit was."""
    actor = next((row.actor_id for row in reversed(rows) if row.actor_id is not None), None)
    return actor, any(row.background for row in rows)


def _write_one(
    session: Session,
    key: Key,
    entity: Entity,
    request_key: str,
    author: tuple[uuid.UUID | None, bool],
    current: tuple[bool, Any, str | None] | None = None,
) -> str:
    """Write the record's current value; ``current`` is that value when already read."""
    name = key[1]
    actor, background = author
    found, value, value_type = current or _current_value(session, entity, name)
    if not found:
        return "unavailable"
    try:
        outcomes = note_source_edit(
            session,
            entity,
            {name: value},
            temporal={name: value_type} if value_type else {},
            actor_id=actor,
            operation_run_id=None,
            retry_mapping_id=key[2],
            request_key=request_key,
            background=background,
            branch_baseline=True,
        )
    except SourceWritebackRefused:
        # Nothing was written, and the refusal is on Main's ledger. Lodge keeps
        # the merged value held against the source until the next sync settles it.
        session.rollback()
        return "refused"
    statuses = {outcome["status"] for outcome in outcomes}
    if not statuses:
        return "unavailable"
    if STATUS_QUEUED in statuses:
        # Its source still waits on a setup step: queued on Main, written once done.
        return "queued"
    return "not_written" if STATUS_NOT_WRITTEN in statuses else "written"


def _replay(
    session: Session,
    key: Key,
    rows: list[SourceWriteback],
    logical: uuid.UUID | None,
    residual_branch_id: uuid.UUID | None,
    resolved_by: uuid.UUID | None,
) -> str:
    # Kept as plain values: a refused write rolls the session back, expiring the rows.
    ids = [row.id for row in rows]
    author = _author(rows)
    with selected_branch_scope(None):
        held = _held(session, key, [i for i in (logical, key[0]) if i is not None])
        if held is not None:
            outcome = _write_one(session, key, held[0], f"branch-merge:{ids[0]}", author)
            if outcome == "unavailable":
                # Listed on Main, where an administrator can retry it.
                _move(session, ids, None)
            else:
                _settle(session, ids, by=resolved_by)
            return outcome
    if residual_branch_id is not None:
        with selected_branch_scope(residual_branch_id):
            left_out = _held(session, key, [key[0]]) is not None
        if left_out:
            _move(session, ids, residual_branch_id)
            return "left_out"
    # Set back to the source's value on the branch, or the record is gone: nothing to write.
    _settle(session, ids, by=resolved_by)
    return "settled"


def write_back_merged_edits(
    session: Session,
    *,
    project_id: uuid.UUID,
    branch_id: uuid.UUID,
    residual_branch_id: uuid.UUID | None,
    resolved_by: uuid.UUID | None,
    checkpoint: Callable[[], None] | None = None,
    commit: Callable[[], None] | None = None,
) -> dict[str, int]:
    """Write every edit ``branch_id`` holds unwritten; counts by outcome.

    Runs after the merge committed. ``checkpoint`` runs before each edit (a
    lost lease or cancellation stops here, leaving the rest waiting);
    ``commit`` commits each edit's transaction, defaulting to the session's.
    """
    counts: Counter[str] = Counter()
    finish = commit or session.commit
    with selected_branch_scope(None):
        waiting = _waiting(session, project_id, branch_id)
        logical = _logical_ids(session, branch_id, {key[0] for key in waiting})
    for key, rows in waiting.items():
        if checkpoint is not None:
            checkpoint()
        outcome = _replay(session, key, rows, logical.get(key[0]), residual_branch_id, resolved_by)
        counts[outcome] += 1
        # Commit in the caller's scope: a merge's commit fence reads its branch run.
        finish()
    return dict(counts)


#: Main's queued edits read per source mapping in one tick, oldest first.
MAPPING_PAGE = 200


def _waits(
    session: Session, key: Key, entity: Entity, current: tuple[bool, Any, str | None]
) -> bool:
    """Whether the edit's source still waits on a setup step; plans without writing."""
    name, (_, value, value_type) = key[1], current
    plans = plan_edit(
        session,
        entity,
        {name: value},
        temporal={name: value_type} if value_type else {},
        branch_baseline=True,
    )
    return any(
        planned.waiting
        for plan in plans
        for planned in plan.sources
        if planned.mapping.id == key[2]
    )


def _flush(session: Session, key: Key, rows: list[SourceWriteback]) -> str:
    ids = [row.id for row in rows]
    author = _author(rows)
    with selected_branch_scope(None):
        held = _held(session, key, [key[0]])
        entity = held[0] if held is not None else None
        current = _current_value(session, entity, key[1]) if entity is not None else None
        if entity is None or current is None or not current[0]:
            # A later sync or edit settled the value, or the record no longer
            # holds it: nothing is left to write.
            _settle(session, ids, by=None)
            return "settled"
        if _waits(session, key, entity, current):
            return "waiting"
        outcome = _write_one(session, key, entity, f"queued:{ids[0]}", author, current)
        _settle(session, ids, by=None)
        return outcome


def write_back_waiting_edits(
    session: Session, *, limit: int, commit: Callable[[], None] | None = None
) -> dict[str, int]:
    """Try up to ``limit`` of Main's queued edits; counts by outcome.

    A mapping whose oldest queued edit still waits is skipped for this tick:
    its other edits wait on the same setup step. Each edit commits on its
    own, so a tick that stops halfway leaves the rest queued.
    """
    counts: Counter[str] = Counter()
    finish = commit or session.commit
    on_main = main_owned_clause(SourceWriteback)
    with selected_branch_scope(None):
        mapping_ids = session.exec(
            select(SourceWriteback.mapping_id)
            .where(
                SourceWriteback.status == STATUS_QUEUED,
                col(SourceWriteback.resolved_at).is_(None),
                on_main,
                col(SourceWriteback.mapping_id).is_not(None),
            )
            .distinct()
            .execution_options(include_all_project_branches=True)
        ).all()
    for mapping_id in mapping_ids:
        with selected_branch_scope(None):
            waiting = _grouped(
                session.exec(
                    _open(STATUS_QUEUED, on_main, SourceWriteback.mapping_id == mapping_id).limit(
                        MAPPING_PAGE
                    )
                ).all()
            )
        for key, rows in waiting.items():
            if counts.total() >= limit:
                return dict(counts)
            outcome = _flush(session, key, rows)
            finish()
            counts[outcome] += 1
            if outcome == "waiting":
                break
    return dict(counts)


__all__ = ["MAPPING_PAGE", "write_back_merged_edits", "write_back_waiting_edits"]
