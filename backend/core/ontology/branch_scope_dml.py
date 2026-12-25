"""Bulk ORM mutation enforcement for project branches."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session as OrmSession
from sqlmodel import col

_scope_provider: Callable[[], uuid.UUID | None] | None = None
_violation_type: type[RuntimeError] = RuntimeError


def _scope_project_branch_orm_dml(execute_state: Any) -> None:
    """Stamp bulk inserts and constrain updates/deletes to the exact branch."""

    if execute_state.session.info.get("allow_project_branch_promotion"):
        return
    if not (execute_state.is_insert or execute_state.is_update or execute_state.is_delete):
        return
    mapper = execute_state.bind_mapper
    model = mapper.class_ if mapper is not None else None
    if model is None:
        return
    if execute_state.execution_options.get(
        "include_all_project_branches"
    ) and execute_state.execution_options.get("_allow_cross_branch_fenced_update"):
        # A small, explicit escape hatch for shared-runtime updates whose
        # predicate is itself the security boundary (run id + lease token).
        # Native callbacks do not inherit the branch ContextVar; applying the
        # ambient branch predicate here would make a correctly fenced update
        # report a lost lease. Do not make ``include_all_project_branches``
        # alone bypass DML isolation: every caller must opt into this narrow
        # fenced-write contract, and it is valid only for run-like UPDATEs.
        if not execute_state.is_update or not hasattr(model, "lease_token"):
            raise _violation_type("cross-branch fenced DML is restricted to run lease updates")
        return
    scope = _scope_provider() if _scope_provider is not None else None
    from backend.core.project_branches.contract import (
        BRANCH_CONTROL_PROJECT_TABLES,
        CONVERSATION_PLANE_TABLES,
        UNBRANCHED_PLANE_TABLES,
    )

    table_name = model.__tablename__
    if table_name in UNBRANCHED_PLANE_TABLES:
        # No checkout owns these rows: inserts stay on Main (the table's CHECK
        # constraint refuses a label) and updates or deletes are tenant-wide.
        return
    branch_control = table_name in BRANCH_CONTROL_PROJECT_TABLES
    scope_attribute = next(
        (
            attribute
            for attribute in (("branch_id",) if branch_control else ("project_branch_id",))
            if hasattr(model, attribute)
        ),
        None,
    )
    if (
        scope is not None
        and not branch_control
        and table_name not in CONVERSATION_PLANE_TABLES
        and hasattr(model, "project_branch_id")
    ):
        from backend.core.ontology.branch_write_fence import require_writable_branch

        # Only an active branch takes data writes. Its own run records
        # (branch-control tables) still finish the run.
        require_writable_branch(execute_state.session, scope, _violation_type)
    if scope_attribute is None:
        if scope is not None and (
            hasattr(model, "project_id") or getattr(model, "__branch_main_only__", False)
        ):
            raise _violation_type(f"bulk mutation of Main-only {table_name} was rejected")
        return
    if execute_state.is_insert:
        parameters = execute_state.parameters
        if parameters is None:
            embedded = execute_state.statement.compile().params
            # Multi-row VALUES compile the scope column once per row as
            # ``branch_id_m0``, ``branch_id_m1``, ...; a single-row insert
            # keeps the bare name. EVERY row must target the ambient scope
            # — one foreign row hidden among a thousand correct ones is
            # exactly the smuggle this guard exists to stop.
            multi_prefix = f"{scope_attribute}_m"
            targets = [
                value
                for key, value in embedded.items()
                if key == scope_attribute
                or (key.startswith(multi_prefix) and key[len(multi_prefix) :].isdigit())
            ]
            if not targets or any(target != scope for target in targets):
                raise _violation_type(
                    f"embedded bulk insert into {table_name} does not "
                    "target the selected project branch"
                )
            return
        rows = parameters if isinstance(parameters, list) else [parameters]
        for values in rows:
            if not isinstance(values, dict):
                raise _violation_type(
                    f"bulk insert into {table_name} must expose branch-stamp parameters"
                )
            target = values.get(scope_attribute)
            if target not in {None, scope}:
                raise _violation_type("bulk insert targets another project branch")
            values[scope_attribute] = scope
        return
    if table_name in CONVERSATION_PLANE_TABLES:
        # Updates and deletes follow the person-owned conversation regardless
        # of checkout. Inserts still receive the current branch as provenance.
        return
    assignments = getattr(execute_state.statement, "_values", {})
    for key, value in assignments.items():
        key_name = getattr(key, "key", key)
        if key_name != scope_attribute:
            continue
        assigned_scope = getattr(value, "value", value)
        if assigned_scope != scope:
            raise _violation_type(f"bulk mutation cannot move {table_name} across project branches")
    from backend.core.ontology.branch_visibility import main_owned_dml_clause

    clause = (
        (
            main_owned_dml_clause(model, execute_state.session)
            if scope_attribute == "project_branch_id"
            else col(getattr(model, scope_attribute)).is_(None)
        )
        if scope is None
        else col(getattr(model, scope_attribute)) == scope
    )
    execute_state.statement = execute_state.statement.where(clause)


def register_branch_scope_dml_guard(
    scope_provider: Callable[[], uuid.UUID | None],
    violation_type: type[RuntimeError],
) -> None:
    """Install the bulk-DML guard once alongside the main branch scope hooks."""

    global _scope_provider, _violation_type
    _scope_provider = scope_provider
    _violation_type = violation_type
    if not event.contains(
        OrmSession,
        "do_orm_execute",
        _scope_project_branch_orm_dml,
    ):
        event.listen(
            OrmSession,
            "do_orm_execute",
            _scope_project_branch_orm_dml,
        )


__all__ = ["register_branch_scope_dml_guard"]
