"""Branch-visible entity predicates specialized for target lookups."""

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    current_project_branch_id,
)
from backend.core.ontology.branch_visibility import main_owned_sql


def target_entity_scope_sql(alias: str) -> str:
    """Keep Main lookups indexable while preserving branch overlay semantics."""

    if current_project_branch_id() is None:
        scope = main_owned_sql(alias, table="entities")
    else:
        scope = branch_resource_overlay_predicate_sql(alias, resource_kind="entity")
    return f"{alias}.archived_at IS NULL AND ({scope})"


__all__ = ["target_entity_scope_sql"]
