"""Branch namespace for persistence outside branch-scoped ORM tables."""

from __future__ import annotations

import uuid

from backend.core.ontology.branch_scope import BranchScopeViolation, current_project_branch_id

MAIN_BRANCH_NAMESPACE = "main"
BRANCH_NAMESPACE_FIELD = "branch_namespace"
LOGICAL_ID_FIELD = "logical_id"


def current_project_branch_namespace() -> str:
    project_branch_id = current_project_branch_id()
    return str(project_branch_id) if project_branch_id is not None else MAIN_BRANCH_NAMESPACE


def visible_project_branch_namespaces() -> tuple[str, ...]:
    namespace = current_project_branch_namespace()
    if namespace == MAIN_BRANCH_NAMESPACE:
        return (MAIN_BRANCH_NAMESPACE,)
    return (MAIN_BRANCH_NAMESPACE, namespace)


def branch_owned_physical_id(logical_id: str) -> str:
    """Make a logical record identifier collision-proof across branches."""

    return f"{current_project_branch_namespace()}:{logical_id}"


def branch_mutable_key(prefix: str, *parts: str | uuid.UUID) -> str:
    """Namespace mutable external state derived from inherited asset ids."""

    suffix = ":".join(str(part) for part in parts)
    return f"{prefix}:{current_project_branch_namespace()}:{suffix}"


def assert_main_branch_external_mutation(action: str) -> None:
    """Reject irreversible project side effects while a branch is selected."""

    if current_project_branch_id() is not None:
        raise BranchScopeViolation(
            f"{action} is a Main-only external mutation and cannot run inside a project branch"
        )


def exact_branch_filter(filters: dict | None = None) -> dict:
    """Add the selected branch to a destructive/exact metadata filter."""

    return {
        **dict(filters or {}),
        BRANCH_NAMESPACE_FIELD: current_project_branch_namespace(),
    }


def parse_branch_namespace(value: str) -> uuid.UUID | None:
    if value == MAIN_BRANCH_NAMESPACE:
        return None
    return uuid.UUID(value)


__all__ = [
    "BRANCH_NAMESPACE_FIELD",
    "LOGICAL_ID_FIELD",
    "MAIN_BRANCH_NAMESPACE",
    "assert_main_branch_external_mutation",
    "branch_mutable_key",
    "branch_owned_physical_id",
    "current_project_branch_namespace",
    "exact_branch_filter",
    "parse_branch_namespace",
    "visible_project_branch_namespaces",
]
