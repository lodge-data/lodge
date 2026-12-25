"""Project-branch scope for durable model deployment worker messages."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from functools import wraps
from typing import Any

from sqlmodel import Session, select

import backend.workers.runtime as runtime
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.modeling.serving import ModelDeployment

logger = logging.getLogger(__name__)


def parse_deployment_id(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError):
        logger.warning("Rejected model deployment worker message with invalid id %r", value)
        return None


def _deployment_scope(
    deployment_id: uuid.UUID, session_factory: Callable[[], Session] | None = None
) -> tuple[uuid.UUID | None, uuid.UUID | None] | None:
    """Read only immutable routing scope before entering the deployment checkout."""

    with (session_factory or runtime.get_session)() as session:
        row = session.exec(
            select(ModelDeployment.tenant_id, ModelDeployment.project_branch_id)
            .where(ModelDeployment.id == deployment_id)
            .execution_options(include_all_project_branches=True)
        ).one_or_none()
    return (row[0], row[1]) if row is not None else None


def deployment_branch_id(
    deployment_id: uuid.UUID, session_factory: Callable[[], Session] | None = None
) -> uuid.UUID | None:
    """The branch a deployment was recorded in, read before entering that branch."""
    scope = _deployment_scope(deployment_id, session_factory)
    return scope[1] if scope is not None else None


def deployment_tenant_id(deployment_id: uuid.UUID) -> uuid.UUID | None:
    """Every lifecycle delivery meters its recorded tenant, never an ambient scope."""
    scope = _deployment_scope(deployment_id)
    if scope is None:
        raise ValueError("Model deployment tenant is unavailable")
    return scope[0]


def with_model_deployment_branch(function: Any) -> Any:
    """Discover the deployment checkout before any project read or write."""

    @wraps(function)
    def scoped(deployment_id: str, claim_token: str | None = None) -> None:
        parsed = parse_deployment_id(deployment_id)
        if parsed is None:
            return
        with selected_branch_scope(deployment_branch_id(parsed)):
            from backend.modules.modeling.publication_access import dedicated_deployment_only

            with runtime.get_session() as session:
                dedicated_deployment_only(session, parsed)
            function(deployment_id, claim_token)

    return scoped
