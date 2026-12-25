"""Branch-aware reads for immutable spatial model sources."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col, or_, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause, owned_by_clause
from backend.models.knowledge.site_models import SiteModelVersion


def visible_site_model_query(model_id: uuid.UUID | None = None):
    """Select branch-owned models plus immutable models inherited from Main."""

    branch_id = current_project_branch_id()
    statement = select(SiteModelVersion).execution_options(include_all_project_branches=True)
    if model_id is not None:
        statement = statement.where(col(SiteModelVersion.id) == model_id)
    return statement.where(
        main_owned_clause(SiteModelVersion)
        if branch_id is None
        else or_(
            main_owned_clause(SiteModelVersion),
            owned_by_clause(SiteModelVersion, branch_id),
        )
    )


def site_model_child_query(model_type: Any, *, model: SiteModelVersion):
    """Read one model's exact immutable children, including an inherited Main model."""

    return (
        select(model_type)
        .execution_options(include_all_project_branches=True)
        .where(col(model_type.site_model_id) == model.id)
        .where(col(model_type.tenant_id) == model.tenant_id)
        .where(col(model_type.project_id) == model.project_id)
        .where(owned_by_clause(model_type, model.project_branch_id))
    )


__all__ = ["site_model_child_query", "visible_site_model_query"]
