"""Transactional audit markers collected by the project-branch write guard."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime, timezone
from functools import cache
from itertools import islice
from typing import Any

from sqlalchemy import and_, any_, case, cast, event, func, literal_column, select
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.sql.elements import ColumnElement

from backend.core.ontology.branch_authored_kinds import AUTHORED_KINDS, AuthoredKind
from backend.core.ontology.branch_change_transaction import is_branch_change_recorded
from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_visibility import owned_by_clause

_CHANGE_BATCH_SIZE = 1000


def preserved_change_details(statement: Any) -> ColumnElement[Any]:
    """The ``details`` value every change upsert writes on conflict.

    Copy-on-write records the branch point of an edit in ``details``
    (``base_fingerprint`` and ``base_snapshot``). Every later write to the same
    working copy re-upserts the row, and replacing ``details`` wholesale there
    threw that evidence away: the next edit from a new transaction made the
    change unrebaseable and the divergence check unable to tell a moved Main
    from an untouched one. Merging keeps the earlier keys and lets the new
    payload override the ones it carries.
    """

    existing = statement.table.c.details
    return func.coalesce(existing, literal_column("'{}'::jsonb")).op("||")(
        statement.excluded.details
    )


def preserved_before_fingerprint(statement: Any) -> ColumnElement[Any]:
    """The ``before_fingerprint`` every change upsert writes on conflict.

    The fork's Main fingerprint, set once. The write guard often inserts the
    ledger row for a new working copy during the flush that creates it, before
    the fork records its branch point, so the fork's upsert must fill it in;
    no later write may move it.
    """

    return func.coalesce(
        statement.table.c.before_fingerprint, statement.excluded.before_fingerprint
    )


def preserved_change_type(statement: Any) -> ColumnElement[Any]:
    """The ``change_type`` every change upsert writes on conflict.

    A row the branch created keeps ``created`` until a branch commit records
    it. The write guard sees each later flush of that row as dirty and offers
    ``updated``, and a creator that then records its own ``created`` flipped
    the ledger row back. The database treats that flip as an edit of admitted
    content and demands access authority a sync worker does not hold, which
    failed every connector sync that created a table on a governed branch.
    Before its first commit the row has no earlier version to update.
    Attaching a fork to its Main identity (the logical id moves off the row's
    own id) still becomes ``updated``, and so does an edit after a commit.
    """

    table = statement.table.c
    excluded = statement.excluded
    return case(
        (
            and_(
                table.change_type == "created",
                table.committed_fingerprint.is_(None),
                excluded.change_type == "updated",
                table.logical_resource_id == table.resource_id,
                excluded.logical_resource_id == excluded.resource_id,
            ),
            table.change_type,
        ),
        else_=excluded.change_type,
    )


@cache
def _tracked_tables() -> dict[str, AuthoredKind]:
    """Every table whose branch rows are ledger content, keyed by table name.

    Derived from ``NAMED_MODELS``, the kinds a branch can fork and merge can
    promote, so a promotable kind cannot exist without its rows reaching the
    ledger. Indexing only the asset registry (plus a hand-kept list) left the
    explicitly named kinds -- glossary terms, reports, operation types --
    untracked unless their service remembered to record a change, and merge
    never promoted what it never saw.
    """

    from backend.modules.assets.registry import all_kinds
    from backend.modules.project_branches.branch_resource_integrity import NAMED_MODELS

    tables: dict[str, AuthoredKind] = {}
    for module in all_kinds():
        if module.kind.value in NAMED_MODELS:
            tables[module.table_name] = AuthoredKind(
                module.kind.value, module.name_column, module.display_name
            )
    for kind, (model, name_column) in NAMED_MODELS.items():
        table = model.__tablename__
        if table not in tables:
            label = kind.replace("_", " ").capitalize()
            tables[table] = AUTHORED_KINDS.get(table) or AuthoredKind(kind, name_column, label)
    return tables


def tracked_kind(table_name: str) -> AuthoredKind | None:
    """The ledger kind, name column and fallback label for a table's rows."""

    return _tracked_tables().get(table_name)


@cache
def _tracked_cascades() -> dict[str, tuple[tuple[Any, str], ...]]:
    """Tracked children the database deletes with a tracked parent row.

    Keyed by parent table: each child model and the ``ON DELETE CASCADE``
    column pointing at the parent. Postgres removes those children inside the
    parent's DELETE, so the flush never lists them; deleting a branch table
    left its tabular mappings as ``created`` changes for rows that were gone.
    """

    from backend.modules.project_branches.branch_resource_integrity import NAMED_MODELS

    tracked = _tracked_tables()
    cascades: dict[str, list[tuple[Any, str]]] = {}
    for model, _name_column in NAMED_MODELS.values():
        for foreign_key in model.__table__.foreign_keys:
            parent_table = foreign_key.target_fullname.split(".")[0]
            if (foreign_key.ondelete or "").upper() == "CASCADE" and parent_table in tracked:
                cascades.setdefault(parent_table, []).append((model, foreign_key.parent.name))
    return {table: tuple(children) for table, children in cascades.items()}


def _queue_change(
    session: OrmSession,
    pending: dict[tuple[str, uuid.UUID], dict[str, Any]],
    row: Any,
    scope: uuid.UUID,
    change_type: str,
) -> bool:
    """Queue one row's ledger change; whether the row is branch ledger content."""

    if getattr(row, "project_branch_id", None) != scope:
        return False
    project_id = getattr(row, "project_id", None)
    row_id = getattr(row, "id", None)
    tracked = tracked_kind(getattr(row, "__tablename__", ""))
    if project_id is None or row_id is None or tracked is None:
        return False
    if is_branch_change_recorded(session, tracked.kind, row_id):
        return True
    name = getattr(row, tracked.name_column, None) if tracked.name_column else None
    row_fingerprint = scoped_object_fingerprint(row)
    pending[(tracked.kind, row_id)] = {
        "tenant_id": getattr(row, "tenant_id", None),
        "project_id": project_id,
        "branch_id": scope,
        "resource_kind": tracked.kind,
        "resource_id": row_id,
        "logical_resource_id": row_id,
        "display_name": str(name or tracked.display_name)[:512],
        "change_type": change_type,
        "after_fingerprint": row_fingerprint,
        "details": {
            "source": "branch_write_guard",
            **(
                {"row_fingerprint": row_fingerprint}
                if tracked.kind in {"entity_type", "relationship_type"}
                else {}
            ),
        },
    }
    return True


def _queue_cascaded_deletions(
    session: OrmSession,
    pending: dict[tuple[str, uuid.UUID], dict[str, Any]],
    deleted: dict[str, set[uuid.UUID]],
    scope: uuid.UUID,
) -> None:
    """Queue ``deleted`` for the branch's tracked rows the deletes will cascade to."""

    cascades = _tracked_cascades()
    seen = {(table, row_id) for table, ids in deleted.items() for row_id in ids}
    while deleted:
        next_deleted: dict[str, set[uuid.UUID]] = {}
        for parent_table, parent_ids in deleted.items():
            for model, column in cascades.get(parent_table, ()):
                with session.no_autoflush:
                    children = session.scalars(
                        select(model)
                        .where(
                            getattr(model, column)
                            == any_(cast(list(parent_ids), ARRAY(PG_UUID(as_uuid=True)))),
                            owned_by_clause(model, scope),
                        )
                        .execution_options(include_all_project_branches=True)
                    ).all()
                for child in children:
                    key = (model.__tablename__, child.id)
                    if key not in seen and _queue_change(session, pending, child, scope, "deleted"):
                        next_deleted.setdefault(model.__tablename__, set()).add(child.id)
                    seen.add(key)
        deleted = next_deleted


BRANCH_LEDGER_WRITER = "lodge_branch_ledger_writer"


def branch_ledger_write(
    session: OrmSession,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID,
    resources: Iterable[tuple[str, uuid.UUID]],
) -> AbstractContextManager[None]:
    """Keep a worker's exact input authorization active for its ledger write."""
    writer: (
        Callable[
            [uuid.UUID, uuid.UUID | None, uuid.UUID, Iterable[tuple[str, uuid.UUID]]],
            AbstractContextManager[None],
        ]
        | None
    ) = session.info.get(BRANCH_LEDGER_WRITER)
    if writer is None:
        return nullcontext()
    return writer(project_id, tenant_id, branch_id, resources)


def collect_branch_changes(session: OrmSession, scope: uuid.UUID) -> None:
    """Queue a ledger change for every tracked branch row in this flush.

    Only a kind the branch can fork and promote is branch content. A
    conversation, for one, records where someone worked; a ledger row for it
    would only produce a commit entry no readiness check can satisfy.
    """

    pending: dict[tuple[str, uuid.UUID], dict[str, Any]] = session.info.setdefault(
        "branch_changes_pending", {}
    )
    deleted: dict[str, set[uuid.UUID]] = {}
    for collection, change_type in (
        (session.new, "created"),
        (session.dirty, "updated"),
        (session.deleted, "deleted"),
    ):
        for row in collection:
            if _queue_change(session, pending, row, scope, change_type) and (
                change_type == "deleted"
            ):
                deleted.setdefault(row.__tablename__, set()).add(row.id)
    _queue_cascaded_deletions(session, pending, deleted, scope)


@event.listens_for(OrmSession, "after_flush_postexec")
def record_guarded_project_branch_changes(session: OrmSession, _flush_context: Any) -> None:
    pending = session.info.pop("branch_changes_pending", {})
    if not pending:
        return
    from backend.models.project_branches import ProjectBranchChange
    from backend.modules.project_branches.stage_state import reset_on_write_values

    # Collection already retains the final state for each resource in this
    # flush. Bound bind parameters without adding one round trip per marker.
    payloads = iter(pending.values())
    while batch := list(islice(payloads, _CHANGE_BATCH_SIZE)):
        statement = insert(ProjectBranchChange).values(batch)
        statement = statement.on_conflict_do_update(
            constraint="uq_project_branch_change_resource",
            set_={
                "display_name": statement.excluded.display_name,
                "change_type": preserved_change_type(statement),
                "after_fingerprint": statement.excluded.after_fingerprint,
                "details": preserved_change_details(statement),
                **reset_on_write_values(),
                "updated_at": datetime.now(timezone.utc),
            },
        )
        session.execute(statement)
