"""Project-branch scope for durable model run worker messages."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from functools import wraps
from typing import Any

from sqlmodel import Session, select

import backend.workers.runtime as runtime
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.modeling.lifecycle import ModelRun

logger = logging.getLogger(__name__)


def parse_run_id(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError):
        logger.warning("Rejected model worker message with invalid run id %r", value)
        return None


def run_branch_id(
    run_id: uuid.UUID, session_factory: Callable[[], Session] | None = None
) -> uuid.UUID | None:
    """The branch a run was recorded in, read before entering that branch."""

    with (session_factory or runtime.get_session)() as session:
        branch_id: uuid.UUID | None = session.exec(
            select(ModelRun.project_branch_id)
            .where(ModelRun.id == run_id)
            .execution_options(include_all_project_branches=True)
        ).one_or_none()
    return branch_id


def with_model_run_branch(function: Any) -> Any:
    """Discover the immutable run checkout before any project read or write."""

    @wraps(function)
    def scoped(run_id: str, claim_token: str | None = None) -> None:
        parsed = parse_run_id(run_id)
        if parsed is None:
            return
        with selected_branch_scope(run_branch_id(parsed)):
            function(run_id, claim_token)

    return scoped
