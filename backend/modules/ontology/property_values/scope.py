"""Select current-branch property overlays, falling back to Main per target/key."""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, cast, exists, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased
from sqlmodel import col

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_clause,
    main_owned_sql,
    owned_by_clause,
)
from backend.core.security.sql_safety import validate_identifier
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue


def visible_property_clause(
    model: Any = OntologyPropertyValue,
    *,
    tenant_id: Any,
    target: Literal["entity", "relationship"] = "entity",
) -> ColumnElement[bool]:
    branch = current_project_branch_id()
    if branch is None:
        return main_owned_clause(model)
    overlay = aliased(OntologyPropertyValue)
    target_column = "entity_id" if target == "entity" else "relationship_id"
    overridden = exists(
        select(1)
        .select_from(overlay)
        .where(
            owned_by_clause(overlay, branch),
            col(overlay.project_id) == col(model.project_id),
            or_(col(overlay.tenant_id).is_(None), col(overlay.tenant_id) == tenant_id),
            col(getattr(overlay, target_column)) == col(getattr(model, target_column)),
            col(overlay.property_name) == col(model.property_name),
        )
    )
    return or_(
        owned_by_clause(model, branch),
        and_(main_owned_clause(model), ~overridden),
    )


def visible_facet_property_clause(*, tenant_id: Any) -> ColumnElement[bool]:
    """Count a branch working copy's indexed value in place of its Main value."""
    base = visible_property_clause(tenant_id=tenant_id)
    branch = current_project_branch_id()
    if branch is None:
        return base
    from backend.models.knowledge.entities import Entity
    from backend.models.project_branches import ProjectBranchChange

    replacement = aliased(OntologyPropertyValue)
    working = aliased(Entity)
    replaced_or_deleted = exists(
        select(1)
        .select_from(ProjectBranchChange)
        .outerjoin(
            replacement,
            and_(
                col(replacement.entity_id) == col(ProjectBranchChange.resource_id),
                col(replacement.project_id) == col(OntologyPropertyValue.project_id),
                col(replacement.property_name) == col(OntologyPropertyValue.property_name),
                owned_by_clause(replacement, branch),
                or_(col(replacement.tenant_id).is_(None), col(replacement.tenant_id) == tenant_id),
            ),
        )
        .outerjoin(working, col(working.id) == col(ProjectBranchChange.resource_id))
        .where(
            col(ProjectBranchChange.branch_id) == branch,
            col(ProjectBranchChange.resource_kind) == "entity",
            col(ProjectBranchChange.project_id) == col(OntologyPropertyValue.project_id),
            col(ProjectBranchChange.logical_resource_id) == col(OntologyPropertyValue.entity_id),
            or_(
                col(ProjectBranchChange.change_type) == "deleted",
                and_(
                    col(ProjectBranchChange.resource_id)
                    != col(ProjectBranchChange.logical_resource_id),
                    or_(
                        col(replacement.entity_id).is_not(None),
                        and_(
                            col(working.id).is_not(None),
                            ~cast(col(working.properties), JSONB).has_key(  # noqa: W601
                                col(OntologyPropertyValue.property_name)
                            ),
                        ),
                    ),
                ),
            ),
        )
    )
    return and_(base, ~replaced_or_deleted)


def visible_property_sql(alias: str) -> tuple[str, dict[str, Any]]:
    validate_identifier(alias, "property alias")
    branch = current_project_branch_id()
    main_owned = main_owned_sql(alias, table="ontology_property_values")
    if branch is None:
        return main_owned, {}
    branch_owned = branch_owned_sql(
        alias, param="property_scope_branch_id", table="ontology_property_values"
    )
    overlay_owned = branch_owned_sql(
        "property_overlay", param="property_scope_branch_id", table="ontology_property_values"
    )
    return (
        f"""(
        {branch_owned}
        OR ({main_owned} AND NOT EXISTS (
            SELECT 1 FROM ontology_property_values property_overlay
            WHERE {overlay_owned}
              AND property_overlay.project_id = {alias}.project_id
              AND (property_overlay.tenant_id IS NULL OR property_overlay.tenant_id = :tenant_id)
              AND property_overlay.entity_id = {alias}.entity_id
              AND property_overlay.property_name = {alias}.property_name
        ))
    )""",
        {"property_scope_branch_id": branch},
    )
