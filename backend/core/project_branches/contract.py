"""Reviewed branch policy for project-owned tables without branch storage.

Every project-owned mutable table is branch-scoped by default. The tables in
this manifest are control-plane or user-delivery state that branches may read
but may never mutate; the ORM write guard enforces that prohibition.
"""

from __future__ import annotations

from backend.core.project_branches.contract_actors import ASYNC_ACTOR_BRANCH_POLICIES
from backend.core.project_branches.contract_scopes import (
    CROSS_BRANCH_LOOKUP_MODULES,
    EXACT_BRANCH_SCOPE_TABLES,
)
from backend.core.project_branches.contract_tables import (
    BRANCH_CONTROL_PROJECT_TABLES,  # noqa: F401
    BRANCH_HISTORY_TABLES,
    BRANCH_SCOPED_POLYMORPHIC_ASSET_TABLES,
    BRANCH_SCOPED_PROJECT_CHILD_TABLES,
    CONVERSATION_PLANE_TABLES,  # noqa: F401
    DERIVED_BRANCH_NAMESPACES,
    GLOBAL_BRANCH_UNIQUE_KEYS,
    LAYERED_TABLES,
    MAIN_ONLY_POLYMORPHIC_ASSET_TABLES,
    MAIN_ONLY_PROJECT_CHILD_TABLES,
    MAIN_ONLY_PROJECT_TABLES,
    MERGE_IN_PLACE_TABLES,
    NOT_BRANCH_OWNED_TABLES,
    RELABEL_AT_MERGE_TABLES,
    SELF_WRITABLE_MAIN_ONLY_TABLES,  # noqa: F401
    UNBRANCHED_PLANE_TABLES,
    LayeredTable,
    MergeInPlaceTable,
)

__all__ = [
    "BRANCH_HISTORY_TABLES",
    "LAYERED_TABLES",
    "LayeredTable",
    "RELABEL_AT_MERGE_TABLES",
    "CROSS_BRANCH_LOOKUP_MODULES",
    "ASYNC_ACTOR_BRANCH_POLICIES",
    "BRANCH_SCOPED_PROJECT_CHILD_TABLES",
    "BRANCH_SCOPED_POLYMORPHIC_ASSET_TABLES",
    "EXACT_BRANCH_SCOPE_TABLES",
    "DERIVED_BRANCH_NAMESPACES",
    "GLOBAL_BRANCH_UNIQUE_KEYS",
    "MAIN_ONLY_PROJECT_CHILD_TABLES",
    "MAIN_ONLY_PROJECT_TABLES",
    "MERGE_IN_PLACE_TABLES",
    "MergeInPlaceTable",
    "MAIN_ONLY_POLYMORPHIC_ASSET_TABLES",
    "NOT_BRANCH_OWNED_TABLES",
    "UNBRANCHED_PLANE_TABLES",
]
