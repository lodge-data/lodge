"""Reassign a project (and all its data) to a different tenant.

System-admin operation. Moving a project between tenants means re-stamping
``tenant_id`` on every row that belongs to the project, not just the ``projects``
row -- otherwise the project's entities/relationships/operations/etc. keep the
old tenant stamp and tenant-scoped reads on the new tenant miss them.

The re-stamp is schema-driven so it stays correct as tables are added:

* every table with both a ``project_id`` and a ``tenant_id`` column is updated
  by ``project_id`` (the direct project-scoped data), and
* every table with an ``entity_id`` and a ``tenant_id`` column but no
  ``project_id`` (entity-child rows: property values, embeddings, contributions)
  is updated for the project's entities.

Being schema-driven makes the cost of a move a function of the size of the
database rather than the size of the project: most of those tables have no
index on ``project_id``, so each statement is a sequential scan whether the
project owns a million rows or none. Running it in a worker against
:class:`ProjectTenantReassignmentRun` makes that survivable to watch and
possible to stop; it does not make it cheaper. The only real reduction is an
index on ``project_id`` for the tables that lack one, and that trade (permanent
write amplification on every insert, on tables that have already saturated
production disk once) has not been made.

Runs in one transaction: either the whole move lands or nothing does. That is a
deliberate trade and it has a cost worth stating, because it is the same class
of failure this job was written after: the transaction holds row locks on every
row it re-stamps until it commits, so an ordinary write to the project blocks
behind a move for as long as the move runs. Async moved the waiting off the
operator's request; it did not shorten the lock. Chunked, resumable batches
would, at the price of atomicity -- a project half re-parented is a tenant
isolation defect, so that needs an explicit "move in progress" guard rather
than a smaller transaction alone.
"""

from __future__ import annotations

import re
import uuid
from typing import Callable

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.authz.memo import invalidate_project_authz
from backend.core.db.tenant_policies import HASH_CHAINED_TABLES
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.ontology.foreign_inbound import (
    ForeignLinksError,
    require_no_cross_project_links,
)
from backend.modules.permissions.data_access.dimension_names import project_shares_vocabulary
from backend.modules.tenants.limits import TenantLimitExceededError, ensure_tenant_project_capacity

#: Called before each table is re-stamped, with the table name, how many
#: tables are already done, and the total. Raising from it aborts the move,
#: which is how operator cancellation and a lost lease both stop the work.
ReassignmentProgress = Callable[[str, int, int], None]


class ProjectReassignmentError(ValueError):
    """Raised when the project or target tenant is invalid."""


#: Identifier shape a re-stampable table name must have. The names come from
#: the catalog rather than from a request, but they are interpolated into the
#: UPDATE text, so the quoting cannot rest on that provenance: a name carrying
#: a double quote would close the identifier the statement builds around it.
_SAFE_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_$]*$")


def _quoted(table: str) -> str:
    """Quote one catalog table name for interpolation, or refuse it."""

    if not _SAFE_IDENTIFIER.match(table):
        raise ProjectReassignmentError(f"refusing to re-stamp unsafely named table {table!r}")
    return f'"{table}"'


def _restampable_tables(session: Session) -> tuple[list[str], list[str]]:
    """Public base tables a move can re-stamp, split by how it reaches them.

    Returns ``(project_tables, entity_child_tables)``: tables carrying
    ``project_id`` and ``tenant_id``, and tables carrying ``entity_id`` and
    ``tenant_id`` but no ``project_id``. One catalog pass answers both, because
    ``information_schema`` evaluates a privilege function per column and this is
    the most expensive metadata read a move makes.

    Restricted to ``BASE TABLE``: ``information_schema.columns`` also describes
    views, and the ontology ships views carrying ``project_id`` and
    ``tenant_id`` (``ontology_relationship_edges`` among them). A move that
    reached one died on "cannot update view ... views containing UNION are not
    automatically updatable" -- after sequentially scanning everything ahead of
    it in alphabetical order. A view has no rows of its own to re-stamp; its
    base tables are already in these lists.

    Hash-chained tables (``HASH_CHAINED_TABLES``) are never re-stamped:
    ``tenant_id`` is part of each row's hash.
    """

    rows = session.execute(
        text(
            """
            SELECT c.table_name,
                   bool_or(c.column_name = 'project_id') AS has_project,
                   bool_or(c.column_name = 'entity_id') AS has_entity,
                   bool_or(c.column_name = 'tenant_id') AS has_tenant
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON t.table_schema = c.table_schema
             AND t.table_name = c.table_name
            WHERE c.table_schema = 'public'
              AND t.table_type = 'BASE TABLE'
              AND c.column_name IN ('project_id', 'entity_id', 'tenant_id')
              AND c.table_name <> ALL(:hash_chained)
            GROUP BY c.table_name
            """
        ),
        {"hash_chained": sorted(HASH_CHAINED_TABLES)},
    ).all()
    project_tables = sorted(name for name, project, _entity, tenant in rows if project and tenant)
    child_tables = sorted(
        name for name, project, entity, tenant in rows if entity and tenant and not project
    )
    return project_tables, child_tables


def _project_has_entities(session: Session, project_id: uuid.UUID) -> bool:
    """Whether the project owns any entity at all.

    ``entities.project_id`` is indexed, so this costs nothing, and it decides
    whether the entity-child pass has any work: those tables are keyed by
    ``entity_id``, so a project with no entities cannot own a row in any of
    them. Skipping them is the difference between a move that scans the
    entity-child tables and one that does not touch them.
    """

    found = session.execute(
        text("SELECT 1 FROM entities WHERE project_id = :pid LIMIT 1"),
        {"pid": str(project_id)},
    ).first()
    return found is not None


def plan_project_reassignment(session: Session, project_id: uuid.UUID) -> list[tuple[str, bool]]:
    """The tables a move will re-stamp, in execution order.

    Each entry is ``(table_name, is_entity_child)``. Built before any write so
    the run can declare its total up front and progress means something from
    the first table onward. The caller passes the plan back into
    :func:`reassign_project_tenant`, so the total a run reports and the tables
    it re-stamps are one read of the catalog rather than two.
    """

    project_tables, child_tables = _restampable_tables(session)
    plan: list[tuple[str, bool]] = [(table, False) for table in project_tables]
    if _project_has_entities(session, project_id):
        plan.extend((table, True) for table in child_tables)
    return plan


#: Holds the project's entity ids for the entity-child pass. Without it every
#: one of those tables re-runs ``SELECT id FROM entities WHERE project_id``, and
#: they run right after ``entities`` itself was rewritten, so each repeat pays
#: the dead-tuple cost of a table whose visibility map the move just cleared.
_ENTITY_ID_SCRATCH = "pg_temp.project_move_entity_ids"
_ENTITY_ID_SCRATCH_NAME = "project_move_entity_ids"


def _stage_entity_ids(session: Session, project_id: uuid.UUID) -> None:
    """Materialize the project's entity ids once, for the child-table pass.

    ``ON COMMIT DROP`` ties the scratch table to the move's own transaction, so
    it cannot outlive the move on a pooled connection, and every reference to it
    is ``pg_temp``-qualified: an unqualified name would fall through to a public
    table of the same name once the temp one is gone, which for the ``DROP``
    means dropping it.
    """

    session.execute(text(f"DROP TABLE IF EXISTS {_ENTITY_ID_SCRATCH}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {_ENTITY_ID_SCRATCH_NAME} ON COMMIT DROP AS "
            "SELECT id FROM entities WHERE project_id = :pid"
        ),
        {"pid": str(project_id)},
    )
    session.execute(text(f"CREATE INDEX ON {_ENTITY_ID_SCRATCH} (id)"))
    # Without stats the planner has no idea how many ids this holds, which is
    # the difference between a hash semi-join and a nested loop against a
    # multi-gigabyte table.
    session.execute(text(f"ANALYZE {_ENTITY_ID_SCRATCH}"))


def reassign_project_tenant(
    session: Session,
    *,
    project_id: uuid.UUID,
    target_tenant_id: uuid.UUID,
    plan: list[tuple[str, bool]] | None = None,
    progress: ReassignmentProgress | None = None,
) -> dict[str, int]:
    """Move ``project_id`` to ``target_tenant_id``, re-stamping all its data.

    Returns per-table updated-row counts. Raises ProjectReassignmentError if the
    project or tenant is missing (or the tenant is soft-deleted). A no-op (same
    tenant) returns an empty dict without writing.

    ``plan`` is the output of :func:`plan_project_reassignment`. A caller that
    already built one to declare its total passes it back rather than paying for
    a second catalog read, which would also let the declared total and the
    executed plan disagree across concurrent DDL.

    ``progress`` is called before each table, and whatever it raises propagates
    out of an untouched transaction: the caller's rollback is what makes
    cancellation safe.

    The caller commits. The move and the run row that reports it land in one
    transaction, so there is no window in which the project has moved and its
    run still reads ``running``.
    """
    project = session.exec(
        select(Project)
        .where(col(Project.id) == project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if project is None:
        raise ProjectReassignmentError(f"project {project_id} not found")
    if project.tenant_id == target_tenant_id:
        return {}
    tenant = session.get(Tenant, target_tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        raise ProjectReassignmentError(f"tenant {target_tenant_id} not found")
    try:
        # Under the destination's project-capacity lock, held until the move
        # commits, so concurrent moves and creates cannot overshoot its limit.
        ensure_tenant_project_capacity(session, target_tenant_id, include_legacy=False)
    except TenantLimitExceededError as exc:
        raise ProjectReassignmentError(
            f"The destination organization has {exc.current} of its {exc.limit} projects, "
            "so it cannot take another."
        ) from exc

    try:
        require_no_cross_project_links(session, project)
    except ForeignLinksError as exc:
        raise ProjectReassignmentError(str(exc)) from exc
    if project_shares_vocabulary(session, project_id):
        raise ProjectReassignmentError(
            "This project shares access dimensions or access requirements with other projects "
            "of its organization. Separate them before moving it."
        )

    counts: dict[str, int] = {}
    pid = str(project_id)
    tid = str(target_tenant_id)

    if plan is None:
        plan = plan_project_reassignment(session, project_id)
    if any(is_entity_child for _table, is_entity_child in plan):
        _stage_entity_ids(session, project_id)
    session.execute(
        text("SELECT lodge_begin_project_tenant_restamp(:project,:target)"),
        {"project": project_id, "target": target_tenant_id},
    )
    # Scope guards compare each child with the project during the same transaction.
    # Publish the destination first; rollback still makes the move atomic.
    project.tenant_id = target_tenant_id
    session.add(project)
    session.flush()
    total = len(plan) + 1
    for index, (table, is_entity_child) in enumerate(plan):
        if progress is not None:
            progress(table, index, total)
        if is_entity_child:
            statement = (
                f"UPDATE {_quoted(table)} SET tenant_id = :tid "
                "WHERE tenant_id IS DISTINCT FROM :tid AND entity_id IN "
                f"(SELECT id FROM {_ENTITY_ID_SCRATCH})"
            )
        else:
            statement = (
                f"UPDATE {_quoted(table)} SET tenant_id = :tid "
                "WHERE project_id = :pid AND tenant_id IS DISTINCT FROM :tid"
            )
        result = session.execute(text(statement), {"tid": tid, "pid": pid})
        if result.rowcount:  # type: ignore[attr-defined]
            counts[table] = result.rowcount  # type: ignore[attr-defined]

    # The project row itself.
    if progress is not None:
        progress("projects", len(plan), total)
    # A project's tenant feeds the tenant-mismatch check, so any authorization
    # decision memoized for it in this request is now wrong.
    session.execute(
        text(
            "DELETE FROM lodge_private.project_tenant_restamps "
            "WHERE transaction_id=pg_current_xact_id() AND project_id=:project"
        ),
        {"project": project_id},
    )
    invalidate_project_authz()
    return counts


__all__ = [
    "ProjectReassignmentError",
    "ReassignmentProgress",
    "plan_project_reassignment",
    "reassign_project_tenant",
]
