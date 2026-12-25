"""Fail-closed ambient read and write isolation for project branches."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from sqlalchemy import event, exists, inspect
from sqlalchemy.orm import Mapper, object_session
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_change_tracking import (
    collect_branch_changes as _collect_branch_changes,
)
from backend.core.ontology.branch_change_transaction import (
    is_branch_change_recorded,
    remember_branch_change,
)
from backend.core.ontology.branch_scope_dml import register_branch_scope_dml_guard
from backend.core.ontology.branch_scope_sql import (
    branch_overlay_predicate_sql,
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
    exact_branch_predicate_sql,
)
from backend.core.ontology.branch_write_fence import require_writable_branch
from backend.core.project_branches.contract import (
    EXACT_BRANCH_SCOPE_TABLES,
    NOT_BRANCH_OWNED_TABLES,
    UNBRANCHED_PLANE_TABLES,
)

_current_project_branch_id: ContextVar[uuid.UUID | None] = ContextVar(
    "lodge_project_branch_id",
    default=None,
)


class BranchScopeViolation(RuntimeError):
    """A read or write attempted to cross the selected branch boundary."""


def current_project_branch_id() -> uuid.UUID | None:
    return _current_project_branch_id.get()


def pin_project_branch(branch_id: uuid.UUID | None) -> None:
    _current_project_branch_id.set(branch_id)


@contextmanager
def selected_branch_scope(branch_id: uuid.UUID | None) -> Iterator[None]:
    token = _current_project_branch_id.set(branch_id)
    try:
        yield
    finally:
        _current_project_branch_id.reset(token)


project_branch_scope = selected_branch_scope


@contextmanager
def main_branch_scope_for_person_owned_row() -> Iterator[None]:
    """Write one row that belongs to a person, not to whichever branch was
    checked out when it happened.

    Comments and notification subscriptions use it. (Notifications
    themselves are in ``UNBRANCHED_PLANE_TABLES`` and need no override.)

    A subscription carries no branch-owned data, and scoping it to a branch
    is actively wrong. Its write was nonetheless refused from inside a
    branch, and because subscribing the triggering user is the *last* thing a
    pipeline run does, that refusal destroyed runs that had already finished
    all of their real work.

    Deliberately narrow: no session flag to set and nothing branch-derived
    may be written inside it, so this cannot become a general escape hatch
    for pushing branch state into Main. Adding a caller means arguing the row
    is owned by a person -- not that a branch write was inconvenient.
    """

    token = _current_project_branch_id.set(None)
    try:
        yield
    finally:
        _current_project_branch_id.reset(token)


@contextmanager
def main_branch_scope_for_promotion(session: OrmSession) -> Iterator[None]:
    if not session.info.get("allow_project_branch_promotion"):
        raise BranchScopeViolation("only the governed branch merge may target Main")
    token = _current_project_branch_id.set(None)
    try:
        yield
    finally:
        _current_project_branch_id.reset(token)


@contextmanager
def allow_explicit_branch_target(
    session: OrmSession,
    branch_id: uuid.UUID,
) -> Iterator[None]:
    previous = session.info.get("explicit_branch_target")
    session.info["explicit_branch_target"] = branch_id
    try:
        yield
    finally:
        if previous is None:
            session.info.pop("explicit_branch_target", None)
        else:
            session.info["explicit_branch_target"] = previous


def ledger_kind(table_name: str) -> str | None:
    """The branch-ledger ``resource_kind`` a table's working copies are recorded under.

    Asset-registry kinds first, then the kinds a branch can fork without being
    registered assets (entity, relationship and operation types, functions,
    rules, reports). Without the second set a branch read saw Main's row next
    to the branch's working copy of it, and a lookup by name returned either.
    """

    from backend.core.ontology.branch_change_tracking import tracked_kind
    from backend.modules.assets.registry import resolve_table_to_kind

    module = resolve_table_to_kind(table_name)
    if module is not None:
        return module.kind.value
    tracked = tracked_kind(table_name)
    return tracked.kind if tracked is not None else None


def branch_scope_clause(model: Any) -> ColumnElement[bool]:
    from backend.core.ontology.branch_visibility import main_owned_clause

    scope = current_project_branch_id()
    if scope is None:
        return main_owned_clause(model)
    from backend.models.project_branches import ProjectBranchChange

    kind = ledger_kind(getattr(model, "__tablename__", ""))
    if kind is None or not hasattr(model, "id"):
        return or_(
            main_owned_clause(model),
            col(model.project_branch_id) == scope,
        )
    branch_replaces_main = exists(
        select(ProjectBranchChange.id).where(
            ProjectBranchChange.branch_id == scope,
            ProjectBranchChange.resource_kind == kind,
            ProjectBranchChange.logical_resource_id == col(model.id),
        )
    )
    return or_(
        col(model.project_branch_id) == scope,
        main_owned_clause(model) & ~branch_replaces_main,
    )


def exact_branch_scope_clause(model: Any) -> ColumnElement[bool]:
    from backend.core.ontology.branch_visibility import owned_by_clause

    return owned_by_clause(model, current_project_branch_id())


def scoped_row_visible(row: Any) -> bool:
    from backend.core.ontology.branch_visibility import is_main_owned

    if not hasattr(row, "project_branch_id"):
        return True
    scope = current_project_branch_id()
    return is_main_owned(row) or (scope is not None and getattr(row, "project_branch_id") == scope)


def visible_scoped_row_or_none(
    session: Session,
    model: Any,
    row_id: uuid.UUID,
) -> Any | None:
    scope = current_project_branch_id()
    if scope is None:
        # On Main there is no working copy to find, so this is a plain lookup
        # by id -- and ``session.get`` answers it from the identity map when the
        # row is already loaded. This function replaced ``session.get`` at ~50
        # call sites, several of them per-row inside commit and ingestion
        # loops; without this path every one of them pays a round trip on the
        # branchless case, which is almost all traffic.
        row = session.get(model, row_id)
        return row if row is None or scoped_row_visible(row) else None
    if hasattr(model, "project_branch_id"):
        from backend.models.project_branches import ProjectBranchChange

        kind = ledger_kind(getattr(model, "__tablename__", ""))
        if kind is not None:
            working_id = session.exec(
                select(ProjectBranchChange.resource_id)
                .where(ProjectBranchChange.branch_id == scope)
                .where(ProjectBranchChange.resource_kind == kind)
                .where(ProjectBranchChange.logical_resource_id == row_id)
                .execution_options(include_all_project_branches=True)
            ).first()
            if working_id is not None:
                return session.exec(
                    select(model)
                    .where(col(model.id) == working_id)
                    .where(col(model.project_branch_id) == scope)
                    .execution_options(include_all_project_branches=True)
                ).first()
    clauses: list[ColumnElement[bool]] = [col(model.id) == row_id]
    if hasattr(model, "project_branch_id"):
        clauses.append(branch_scope_clause(model))
    if not hasattr(session, "scalars"):
        row = session.get(model, row_id)
        return row if row is not None and scoped_row_visible(row) else None
    return session.scalars(select(model).where(*clauses)).one_or_none()


def logical_row_id(session: Session, row: Any) -> uuid.UUID:
    """The id that names ``row`` everywhere: a branch copy answers with its original's.

    A copy made by a request that is then refused is rolled back, so its own
    id must not be handed out or stored for later.
    """
    kind = ledger_kind(getattr(row, "__tablename__", ""))
    branch_id = getattr(row, "project_branch_id", None)
    if kind is None or branch_id is None:
        return row.id
    from backend.models.project_branches import ProjectBranchChange

    logical_id = session.exec(
        select(ProjectBranchChange.logical_resource_id)
        .where(ProjectBranchChange.branch_id == branch_id)
        .where(ProjectBranchChange.resource_kind == kind)
        .where(ProjectBranchChange.resource_id == row.id)
        .execution_options(include_all_project_branches=True)
    ).first()
    return logical_id or row.id


def visible_scoped_rows_by_id(
    session: Session,
    model: Any,
    row_ids: list[uuid.UUID],
) -> dict[uuid.UUID, Any]:
    """:func:`visible_scoped_row_or_none` for many ids in at most three queries.

    Keyed by the id asked for: on a branch, an id whose row has a working copy
    maps to that copy. Ids with no visible row are absent.
    """
    wanted = list(dict.fromkeys(row_ids))
    if not wanted:
        return {}
    found: dict[uuid.UUID, Any] = {}
    scope = current_project_branch_id()
    kind = ledger_kind(getattr(model, "__tablename__", ""))
    if scope is not None and hasattr(model, "project_branch_id") and kind is not None:
        from backend.models.project_branches import ProjectBranchChange

        working = dict(
            session.exec(
                select(ProjectBranchChange.logical_resource_id, ProjectBranchChange.resource_id)
                .where(ProjectBranchChange.branch_id == scope)
                .where(ProjectBranchChange.resource_kind == kind)
                .where(col(ProjectBranchChange.logical_resource_id).in_(wanted))
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        if working:
            copies = {
                row.id: row
                for row in session.exec(
                    select(model)
                    .where(col(model.id).in_(list(working.values())))
                    .where(col(model.project_branch_id) == scope)
                    .execution_options(include_all_project_branches=True)
                ).all()
            }
            for logical_id, working_id in working.items():
                if working_id in copies:
                    found[logical_id] = copies[working_id]
    remaining = [row_id for row_id in wanted if row_id not in found]
    if remaining:
        clauses: list[ColumnElement[bool]] = [col(model.id).in_(remaining)]
        if hasattr(model, "project_branch_id"):
            clauses.append(branch_scope_clause(model))
        for row in session.exec(select(model).where(*clauses)).all():
            found[row.id] = row
    return found


def _assert_project_mutation_has_branch_namespace(
    row: Any,
    scope: uuid.UUID,
    *,
    operation: str,
) -> None:
    from backend.core.project_branches.contract import (
        BRANCH_CONTROL_PROJECT_TABLES,
        MAIN_ONLY_PROJECT_TABLES,
        SELF_WRITABLE_MAIN_ONLY_TABLES,
    )

    table_name = getattr(row, "__tablename__", type(row).__name__)
    # The checked-out branch drives its own lifecycle from inside itself:
    # requesting a merge flips ``status`` on exactly this row. Without it the
    # agent could stage and commit but never merge or delete, while the UI
    # (which enqueues from Main scope) worked fine. The policy lives in the
    # manifest; what stays here is the narrowing that makes it safe -- updates
    # only, only the row that IS the current scope, and only the allowlisted
    # lifecycle columns, so a branch cannot rewrite its own tenant or project.
    if table_name in SELF_WRITABLE_MAIN_ONLY_TABLES and operation == "update":
        if (
            getattr(row, "id", None) == scope
            and _changed_columns(row) <= (SELF_WRITABLE_MAIN_ONLY_TABLES[table_name])
        ):
            return
        raise BranchScopeViolation(
            f"branch write was rejected for Main-only {table_name}: a branch may "
            "only update "
            f"{sorted(SELF_WRITABLE_MAIN_ONLY_TABLES[table_name])} on its own row"
        )
    if table_name in MAIN_ONLY_PROJECT_TABLES:
        raise BranchScopeViolation(f"branch write was rejected for Main-only {table_name}")
    if table_name in BRANCH_CONTROL_PROJECT_TABLES:
        if getattr(row, "branch_id", None) != scope:
            raise BranchScopeViolation(
                f"branch control write was rejected outside selected branch {scope}"
            )
        return
    if getattr(row, "__branch_main_only__", False):
        raise BranchScopeViolation(f"{table_name} is Main-only")
    if not hasattr(row, "project_id") or hasattr(row, "project_branch_id"):
        return
    if getattr(row, "branch_id", None) == scope:
        return
    raise BranchScopeViolation(f"{table_name} has no branch namespace")


def _changed_columns(row: Any) -> set[str]:
    """Attributes with pending changes on a dirty row.

    Only mapped instances reach the flush guard, so the un-instrumented case is
    unreachable outside tests that call the guard with a stand-in row; those
    exercise the row-identity and operation narrowings, and the column
    allowlist is covered against real ORM history.
    """

    state = inspect(row, raiseerr=False)
    if state is None:
        return set()
    return {attribute.key for attribute in state.attrs if attribute.history.has_changes()}


def _is_agent_checkout_rebind(
    row: Any,
    *,
    scope: uuid.UUID | None,
    target: uuid.UUID | None,
) -> bool:
    if (
        scope is not None
        or target is None
        or getattr(row, "__tablename__", "")
        not in {
            "conversations",
            "conversation_agent_goals",
            "conversation_workspace_tabs",
            "messages",
        }
        or getattr(row, "project_branch_id", None) != target
    ):
        return False
    state = inspect(row)
    history = state.attrs.project_branch_id.history
    if not history.has_changes() or any(previous is not None for previous in history.deleted):
        return False
    changed = {attribute.key for attribute in state.attrs if attribute.history.has_changes()}
    return changed <= {"project_branch_id", "updated_at"}


class _Unloaded:
    """Sentinel for a project_branch_id that is expired or deferred."""


_UNLOADED = _Unloaded()

#: (class, attribute) pairs already carrying the mutation guard. Inheriting
#: mappers configure separately but share the parent's instrumented attribute,
#: so without this the same listener is attached several times.
_mutation_guarded_attributes: set[tuple[type, str]] = set()


def _pending_project_branch_id(
    state: Any,
    target: Any,
    session: OrmSession,
    initiator: Any,
    value: Any,
) -> Any:
    """The project_branch_id the flush guard will see for this row.

    The flush guard reads the row after every assignment, so an in-place
    rebind (``row.project_branch_id = scope``) makes the row legal no matter
    which attribute is assigned next. Reading the pending value here, rather
    than the loaded one, keeps this alarm from firing on a write the flush
    guard would accept.
    """

    if getattr(initiator, "key", None) == "project_branch_id":
        return value
    pending = state.dict.get("project_branch_id", _UNLOADED)
    if pending is not _UNLOADED:
        return pending
    # Expired after a commit, or deferred. Autoflush is off for the reload
    # because the row we are being asked about is half-mutated right now.
    with session.no_autoflush:
        return getattr(target, "project_branch_id")


def _guard_project_branch_mutation(
    target: Any,
    value: Any,
    _oldvalue: Any,
    initiator: Any,
) -> None:
    """Refuse a branch-illegal write at the assignment, not at flush.

    The before_flush guard is the rail; it just fires last. A merge could
    promote every resource, a connector fetch every file of a long sync, and a
    materialization process every row, all before flush told them the write was never allowed.
    This raises the same violation, for the same rule, at the statement that causes it.
    """

    scope = current_project_branch_id()
    if scope is None:
        # On Main the flush guard rejects nothing here, and the agent checkout
        # rebind (which runs from Main) depends on that.
        return
    state = inspect(target, raiseerr=False)
    if state is None or not state.persistent:
        # A new row is stamped to the scope at flush, not refused, and a
        # detached row has no session to judge it against.
        return
    session = object_session(target)
    if session is None or session.info.get("allow_project_branch_promotion"):
        return
    if session._flushing:
        # Assignments made from inside a flush (the stamping pass below, and
        # the ORM's own bookkeeping) belong to the flush guard, which has the
        # full unit of work in front of it.
        return
    row_scope = _pending_project_branch_id(state, target, session, initiator, value)
    if row_scope == scope:
        return
    owner = "Main" if row_scope is None else "another branch"
    raise BranchScopeViolation(
        f"cannot mutate a {owner} resource from this branch: "
        f"{type(target).__name__}.{initiator.key} was assigned on a row owned by "
        f"{owner}. Take a branch copy first (ensure_working_copy for a resource, "
        "ensure_branch_entity for an Entity) and mutate that copy."
    )


@event.listens_for(Mapper, "mapper_configured")
def _install_branch_mutation_guard(mapper: Any, class_: type) -> None:
    if "project_branch_id" not in mapper.columns:
        return
    if getattr(class_, "__tablename__", "") in NOT_BRANCH_OWNED_TABLES:
        # Conversation-plane rows are person-owned, cross-branch state: their
        # branch id records where the work happened, it does not own the row.
        # Unbranched-plane rows belong to a tenant or person, never a branch.
        return
    for attribute in mapper.column_attrs:
        instrumented = getattr(class_, attribute.key)
        key = (instrumented.parent.class_, attribute.key)
        if key in _mutation_guarded_attributes:
            continue
        _mutation_guarded_attributes.add(key)
        event.listen(instrumented, "set", _guard_project_branch_mutation)


def _settles_provider_work(session: OrmSession, row: Any) -> bool:
    """An update to work running at a cloud provider, or a status or cost sample of it."""

    table = getattr(row, "__tablename__", "")
    if table in {"model_runs", "model_deployments"}:
        return row in session.dirty
    return table == "model_run_telemetry_samples" and row in session.new


@event.listens_for(OrmSession, "before_flush")
def _enforce_project_branch_write_scope(
    session: OrmSession,
    _flush_context: Any,
    _instances: Any,
) -> None:
    from backend.core.ontology.branch_visibility import is_main_owned

    if session.info.get("allow_project_branch_promotion"):
        return
    scope = current_project_branch_id()
    explicit_target = session.info.get("explicit_branch_target")
    checkout_target = session.info.get("agent_checkout_rebind_target")
    if scope is not None and any(
        hasattr(row, "project_branch_id")
        and getattr(row, "__tablename__", "") not in NOT_BRANCH_OWNED_TABLES
        and not _settles_provider_work(session, row)
        for row in (*session.new, *session.dirty, *session.deleted)
    ):
        # Only an active branch takes data writes: a stale worker or request
        # pinned to a merged branch would write straight into Main, and one
        # writing during a branch run would be missed by it. Run records carry
        # branch_id, not project_branch_id, so the run itself still finishes.
        # A model run or deployment is updated whatever the branch's state: its
        # cloud job keeps running and costing money until Lodge settles it.
        require_writable_branch(session, scope, BranchScopeViolation)
    if scope is not None:
        for collection, operation in (
            (session.new, "insert"),
            (session.dirty, "update"),
            (session.deleted, "delete"),
        ):
            for row in collection:
                _assert_project_mutation_has_branch_namespace(row, scope, operation=operation)
    for row in session.new:
        if not hasattr(row, "project_branch_id"):
            continue
        if getattr(row, "__tablename__", "") in UNBRANCHED_PLANE_TABLES:
            # Written on Main from every checkout; the table's CHECK
            # constraint refuses a label set by hand.
            continue
        row_scope = row.project_branch_id
        if row_scope not in {None, scope, explicit_target}:
            raise BranchScopeViolation("new resource targets another project branch")
        if scope is not None and row_scope is None:
            row.project_branch_id = scope
    for row in (*session.dirty, *session.deleted):
        if not hasattr(row, "project_branch_id"):
            continue
        if getattr(row, "__tablename__", "") in NOT_BRANCH_OWNED_TABLES:
            continue
        if _is_agent_checkout_rebind(row, scope=scope, target=checkout_target):
            continue
        if row.project_branch_id == scope:
            continue
        # A merged branch's merge-in-place rows are Main's: Main edits them in
        # place and keeps their label until compaction relabels them.
        if scope is None and is_main_owned(row, session):
            continue
        target = "Main" if is_main_owned(row, session) else "another branch"
        raise BranchScopeViolation(f"cannot mutate a {target} resource from this branch")
    if scope is None:
        return
    _collect_branch_changes(session, scope)


@event.listens_for(OrmSession, "do_orm_execute")
def _scope_project_branch_selects(execute_state: Any) -> None:
    if not execute_state.is_select or execute_state.execution_options.get(
        "include_all_project_branches"
    ):
        return
    statement = execute_state.statement
    entities = {
        description.get("entity")
        for description in getattr(statement, "column_descriptions", ())
        if description.get("entity") is not None
    }
    for model in entities:
        if not hasattr(model, "project_branch_id"):
            continue
        table_name = getattr(model, "__tablename__", "")
        if table_name in NOT_BRANCH_OWNED_TABLES:
            # Never filtered. A conversation records how someone worked, not
            # what the project contains, so it stays visible from whatever
            # scope they are in now. Filtering it made an in-flight chat
            # disappear from the sidebar the moment the branch changed --
            # including when the agent itself checked one out mid-turn.
            # Unbranched-plane rows (tenant usage) are read tenant-wide.
            continue
        statement = statement.where(
            exact_branch_scope_clause(model)
            if table_name in EXACT_BRANCH_SCOPE_TABLES
            else branch_scope_clause(model)
        )
    execute_state.statement = statement


register_branch_scope_dml_guard(current_project_branch_id, BranchScopeViolation)

__all__ = [
    "BranchScopeViolation",
    "allow_explicit_branch_target",
    "branch_overlay_predicate_sql",
    "branch_resource_overlay_predicate_sql",
    "branch_scope_clause",
    "branch_scope_sql_params",
    "current_project_branch_id",
    "exact_branch_predicate_sql",
    "exact_branch_scope_clause",
    "is_branch_change_recorded",
    "logical_row_id",
    "main_branch_scope_for_promotion",
    "main_branch_scope_for_person_owned_row",
    "pin_project_branch",
    "project_branch_scope",
    "remember_branch_change",
    "scoped_row_visible",
    "selected_branch_scope",
    "visible_scoped_row_or_none",
    "visible_scoped_rows_by_id",
]
