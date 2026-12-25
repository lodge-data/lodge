"""Explain a branch write to a record the checked-out branch does not own.

Most project records fork into a branch on first write. A few are Main-only from
a branch by design: runs and review decisions live in exact-scope tables (a
branch sees only its own rows), and some actions have no branch representation.
Without these helpers such a write either answered "not found" for a record the
caller had just read on Main, or reached the branch write guard as a bare 500.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import inspect
from sqlmodel import Session, col, select

from backend.core.ontology.branch_lookup import branch_project_and_status
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by, main_owned_clause


def main_row_hidden_from_branch(session: Session, model: Any, row_id: uuid.UUID) -> Any | None:
    """The Main row of the checked-out branch's project that a branch lookup missed.

    ``None`` on Main, when no such Main row exists, or when it belongs to another
    project. The row is NOT authorized: the caller must run its own access checks
    before revealing that it exists.
    """

    branch_id = current_project_branch_id()
    if branch_id is None:
        return None
    found = branch_project_and_status(branch_id, session)
    branch_project_id = None if found is None else found[0]
    return session.exec(
        select(model)
        .where(col(model.id) == row_id)
        .where(col(model.project_id) == branch_project_id)
        .where(main_owned_clause(model))
        .execution_options(include_all_project_branches=True)
    ).first()


def cross_scope_write_detail(row: Any, *, noun: str, action: str) -> str | None:
    """Why the checked-out branch may not change ``row``, or ``None`` when it may.

    On Main this is always ``None``: Main writes are judged by the caller as
    before. ``action`` completes "Switch to Main to ...", e.g. "cancel it".
    """

    branch_id = current_project_branch_id()
    if branch_id is None or is_owned_by(row, branch_id):
        return None
    state = inspect(row, raiseerr=False)
    if state is not None and state.pending:
        # Not flushed yet: the flush stamps it with the checked-out branch.
        return None
    if is_main_owned(row):
        return (
            f"This {noun} belongs to Main and cannot be changed from a branch. "
            f"Switch to Main to {action}."
        )
    return f"This {noun} belongs to another branch. Switch to that branch to {action}."


__all__ = ["cross_scope_write_detail", "main_row_hidden_from_branch"]
