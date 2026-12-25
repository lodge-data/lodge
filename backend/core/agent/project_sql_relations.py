"""Project SQL relation schemas and branch visibility predicates."""

from __future__ import annotations

from typing import Any, Literal

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.assets import AssetKind

DEFAULT_INLINE_ROWS = 200
MAX_INLINE_ROWS = 5_000
MAX_STAGE_QUERY_ROWS = 500_000

GraphRelationName = Literal["graph_projection", "graph_nodes", "graph_edges"]

GRAPH_RELATIONS: dict[GraphRelationName, dict[str, Any]] = {
    "graph_projection": {
        "columns": [
            {"name": "projection_id", "type": "UUID"},
            {"name": "project_id", "type": "UUID"},
            {"name": "graph_signature", "type": "TEXT"},
            {"name": "layout_algorithm", "type": "TEXT"},
            {"name": "node_count", "type": "BIGINT"},
            {"name": "edge_count", "type": "BIGINT"},
            {"name": "community_count", "type": "BIGINT"},
            {"name": "created_at", "type": "TIMESTAMP"},
            {"name": "updated_at", "type": "TIMESTAMP"},
        ],
    },
    "graph_nodes": {
        "columns": [
            {"name": "entity_id", "type": "UUID"},
            {"name": "label", "type": "TEXT"},
            {"name": "entity_type", "type": "TEXT"},
            {"name": "properties", "type": "JSONB"},
            {"name": "mention_count", "type": "BIGINT"},
            {"name": "degree", "type": "BIGINT"},
            {"name": "pagerank", "type": "DOUBLE"},
            {"name": "betweenness", "type": "DOUBLE"},
            {"name": "community", "type": "BIGINT"},
            {"name": "confidence", "type": "DOUBLE"},
            {"name": "review_status", "type": "TEXT"},
            {"name": "source_asset_kind", "type": "TEXT"},
            {"name": "source_asset_id", "type": "UUID"},
        ],
    },
    "graph_edges": {
        "columns": [
            {"name": "relationship_id", "type": "UUID"},
            {"name": "from_entity_id", "type": "UUID"},
            {"name": "to_entity_id", "type": "UUID"},
            {"name": "source_id", "type": "UUID"},
            {"name": "target_id", "type": "UUID"},
            {"name": "from_label", "type": "TEXT"},
            {"name": "to_label", "type": "TEXT"},
            {"name": "source_label", "type": "TEXT"},
            {"name": "target_label", "type": "TEXT"},
            {"name": "from_entity_type", "type": "TEXT"},
            {"name": "to_entity_type", "type": "TEXT"},
            {"name": "source_entity_type", "type": "TEXT"},
            {"name": "target_entity_type", "type": "TEXT"},
            {"name": "relationship_type", "type": "TEXT"},
            {"name": "edge_type", "type": "TEXT"},
            {"name": "source_community", "type": "BIGINT"},
            {"name": "target_community", "type": "BIGINT"},
            {"name": "intra_community", "type": "BOOLEAN"},
            {"name": "confidence", "type": "DOUBLE"},
            {"name": "review_status", "type": "TEXT"},
            {"name": "source_asset_kind", "type": "TEXT"},
            {"name": "source_asset_id", "type": "UUID"},
        ],
    },
}

EntityRelationName = Literal[
    "ontology_entities",
    "ontology_relationships",
    "ontology_object_states",
    "ontology_operation_runs",
]

# Raw ontology relations read straight from ``entities`` / ``entity_relationships``,
# NOT from the network projection. The projection is the curated *world* map: it
# excludes non-world (operational) entity types at build time and requires a fresh
# rebuild before it can be queried. Operational facts -- computed governed facts an
# action can mutate, e.g. ``credit_union_exposure_fact`` -- are therefore invisible
# to graph_nodes/graph_edges by design. These relations expose every live entity and
# relationship (all strata) directly, so the agent can read and aggregate operational
# facts without a projection rebuild. They carry no layout metrics (degree, pagerank,
# community, x/y) -- use graph_nodes for those.
ENTITY_RELATIONS: dict[EntityRelationName, dict[str, Any]] = {
    "ontology_entities": {
        "columns": [
            {"name": "entity_id", "type": "UUID", "cites": AssetKind.ENTITY},
            {"name": "label", "type": "TEXT"},
            {"name": "entity_type", "type": "TEXT"},
            {"name": "stratum", "type": "TEXT"},
            {"name": "properties", "type": "JSONB"},
            {"name": "mention_count", "type": "BIGINT"},
            {"name": "confidence", "type": "DOUBLE"},
            {"name": "review_status", "type": "TEXT"},
            # NULL on Main, set on a branch-owned row. The view is already
            # filtered to what the checked-out branch can see, so this is for
            # reading, not for filtering.
            {"name": "project_branch_id", "type": "UUID"},
            {"name": "created_at", "type": "TIMESTAMP"},
            {"name": "updated_at", "type": "TIMESTAMP"},
        ],
    },
    "ontology_relationships": {
        "columns": [
            {"name": "relationship_id", "type": "UUID", "cites": AssetKind.RELATIONSHIP},
            {"name": "from_entity_id", "type": "UUID", "cites": AssetKind.ENTITY},
            {"name": "to_entity_id", "type": "UUID", "cites": AssetKind.ENTITY},
            {"name": "from_label", "type": "TEXT"},
            {"name": "to_label", "type": "TEXT"},
            {"name": "from_entity_type", "type": "TEXT"},
            {"name": "to_entity_type", "type": "TEXT"},
            {"name": "relationship_type", "type": "TEXT"},
            {"name": "properties", "type": "JSONB"},
            {"name": "confidence", "type": "DOUBLE"},
            {"name": "review_status", "type": "TEXT"},
            # Valid-time interval: when the fact held in the world. NULL is
            # unbounded, so a timeless edge has both NULL. Filter as-of t with:
            # (valid_from IS NULL OR valid_from <= t)
            #   AND (valid_to IS NULL OR valid_to >= t).
            {"name": "valid_from", "type": "TIMESTAMP"},
            {"name": "valid_to", "type": "TIMESTAMP"},
            # NULL on Main, set on a branch-owned edge. The view is already
            # filtered to what the checked-out branch can see.
            {"name": "project_branch_id", "type": "UUID"},
            {"name": "created_at", "type": "TIMESTAMP"},
            {"name": "updated_at", "type": "TIMESTAMP"},
        ],
    },
    # Operational state per entity. This does NOT live in
    # ``ontology_entities.properties`` -- it is its own table, written by the
    # operation runtime, and it is what ``allowed_source_states`` is checked
    # against when an operation is proposed. Without this relation the only way
    # to learn an object's state was to propose an operation and read the
    # rejection, so a stuck record was invisible until it blocked work.
    # One row per (entity, branch): ``project_branch_id`` is NULL on Main and
    # set on a checked-out branch, so filter it when joining to avoid counting
    # an entity once per branch.
    "ontology_object_states": {
        "columns": [
            {"name": "entity_id", "type": "UUID", "cites": AssetKind.ENTITY},
            {"name": "label", "type": "TEXT"},
            {"name": "entity_type", "type": "TEXT"},
            {"name": "state", "type": "TEXT"},
            {"name": "state_context", "type": "JSONB"},
            {
                "name": "updated_by_operation_run_id",
                "type": "UUID",
                "cites": AssetKind.ONTOLOGY_OPERATION,
            },
            {"name": "project_branch_id", "type": "UUID"},
            {"name": "created_at", "type": "TIMESTAMP"},
            {"name": "updated_at", "type": "TIMESTAMP"},
        ],
    },
    # Proposed and executed operation runs. ``control_ontology_operation`` can
    # approve/cancel/execute a run, but only by ``operation_run_id`` -- and
    # nothing else enumerated runs, so a stale non-terminal run (draft,
    # pending_approval, approved, executing, pending_output_review) could block
    # a target's next operation with no way to discover the id needed to
    # cancel it. Status is constrained to draft | pending_approval | approved |
    # executing | pending_output_review | succeeded | failed | cancelled; the
    # first five are non-terminal.
    # ``target_entity_ids`` is the multi-target array and is empty for a
    # single-target run, whose target is ``target_entity_id``.
    "ontology_operation_runs": {
        "columns": [
            {"name": "operation_run_id", "type": "UUID", "cites": AssetKind.ONTOLOGY_OPERATION},
            {"name": "operation_type_id", "type": "UUID"},
            {"name": "operation_type_name", "type": "TEXT"},
            {"name": "status", "type": "TEXT"},
            {"name": "target_entity_id", "type": "UUID", "cites": AssetKind.ENTITY},
            {"name": "target_label", "type": "TEXT"},
            {"name": "target_entity_ids", "type": "JSONB"},
            {"name": "parameters", "type": "JSONB"},
            {"name": "result", "type": "JSONB"},
            {"name": "error", "type": "TEXT"},
            {"name": "proposed_by_kind", "type": "TEXT"},
            {"name": "approved_at", "type": "TIMESTAMP"},
            {"name": "executed_at", "type": "TIMESTAMP"},
            {"name": "managed_pipeline_run_id", "type": "UUID"},
            {"name": "project_branch_id", "type": "UUID"},
            {"name": "created_at", "type": "TIMESTAMP"},
            {"name": "updated_at", "type": "TIMESTAMP"},
        ],
    },
}


def _branch_visibility_sql(alias: str, kind: str) -> str:
    """SQL mirroring ``branch_scope_clause`` for a raw temp view.

    The ORM-backed writers are branch-scoped by a select hook, so a view that
    ignores the ambient branch lists rows the writer cannot see. That is not a
    cosmetic mismatch: the agent reads an id here, hands it to a write tool,
    and the write tool reports it does not exist. Enumeration and mutation
    have to agree on what is visible.

    On Main only Main rows are visible. Inside a branch: the branch's own rows,
    plus Main rows the branch has not already forked.
    """
    scope = current_project_branch_id()
    if scope is None:
        return f"AND {main_owned_sql(alias)}"
    return (
        f"AND ({alias}.project_branch_id = '{scope}'::uuid"
        f" OR ({main_owned_sql(alias)}"
        f" AND NOT EXISTS (SELECT 1 FROM public.project_branch_changes c"
        f" WHERE c.branch_id = '{scope}'::uuid"
        f" AND c.resource_kind = '{kind}'"
        f" AND c.logical_resource_id = {alias}.id)))"
    )
