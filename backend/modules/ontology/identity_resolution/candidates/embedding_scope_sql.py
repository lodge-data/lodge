"""Shared SQL predicate fragments for the ``entity_embeddings`` table.

Used by both the ANN query path (``embedding_blocking.py``) and the write
path (``embedding_refresh.py``) so the "which partition does this scope's
embedding live under" logic cannot drift between the two.
"""

from __future__ import annotations

import uuid

from backend.core.ontology.branch_scope import (
    branch_overlay_predicate_sql,
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
    exact_branch_predicate_sql,
)


def embedding_stored_type_predicate(alias: str, *, param_prefix: str = "") -> str:
    """Match rows stored for the run's comparable scope in ``entity_embeddings``.

    Every embedding is stored under the entity's true type. A wildcard scope
    reads every type; a concrete scope unions the true-type partitions in its
    comparable rigid family. The vector is entity data, not run-scope data, and
    the unique ``(entity_id, model_version)`` key cannot represent parallel
    wildcard and concrete copies.
    """

    return (
        f"(:{param_prefix}type_scope_all_world OR {alias}.entity_type_name "
        f"= ANY(CAST(:{param_prefix}type_scope_comparable AS text[])))"
    )


def embedding_tenant_predicate_sql(tenant_id: uuid.UUID | None) -> str:
    if tenant_id is None:
        return "{alias}.tenant_id IS NULL"
    return "{alias}.tenant_id = :tenant_id"


__all__ = [
    "branch_overlay_predicate_sql",
    "branch_resource_overlay_predicate_sql",
    "branch_scope_sql_params",
    "embedding_stored_type_predicate",
    "embedding_tenant_predicate_sql",
    "exact_branch_predicate_sql",
]
