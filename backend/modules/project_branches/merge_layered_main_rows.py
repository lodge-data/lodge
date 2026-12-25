"""Main rows a layered merge replaces, refuses to duplicate, or relabels by reference.

Split from ``merge_layered_flip``. Everything here runs inside the flip
transaction; the replacements run before the member row exists, so
``main_owned_sql`` still means Main without the merging branch.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.project_branches.adoption_triggers import layered_adoption_keys
from backend.modules.project_branches.merge_layered_plan import (
    REBASED_FACTS,
    key_match,
    uuid_array,
)
from backend.modules.project_branches.merge_layered_progress import (
    StatementDone,
    ignore,
    rowcount,
)
from backend.modules.project_branches.merge_layered_timeseries import COPIES

# Unique keys a branch-created row can share with a Main row. Keys led by an
# entity or relationship target cannot (a created target has no Main facts,
# and copied or foreign targets are resolved before the flip); time-series
# publications are replaced per mapping; lineage on Main resources stays
# behind (``evict_foreign_lineage``) and lineage on copied rows is merged into
# Main's by ``promote_accepted_provenance``; relationship bundles gate their
# visibility on their source contributions.
COLLISION_TABLES = ("ontology_entity_contributions", "ontology_relationship_contributions")
# Tables whose projection runs the merge promotes with the facts on them.
_PROJECTION_RUN_FACTS = (
    "entity_profiles",
    "ontology_entity_contributions",
    "entity_document_contributions",
    "ontology_property_provenance",
    "ontology_relationship_contributions",
)


def delete_replaced_main_rows(
    session: Session, branch_id: uuid.UUID, done: StatementDone = ignore
) -> dict[str, int]:
    """Main rows a rebased fact replaces; runs before the branch is a member.

    Facts on untouched Main rows are resolved by
    ``merge_layered_foreign.promote_foreign_facts``. Every key column that
    cannot be NULL is matched with ``=`` (``key_match``), so the Main side is
    found through the table's unique key from each branch fact instead of by
    scanning the table.
    """

    counts: dict[str, int] = {}
    for fact in REBASED_FACTS:
        if fact.twin is None:
            continue
        keys = f" AND {key_match('main', 'fact', fact.table, fact.twin)}" if fact.twin else ""
        target = f" AND main.{fact.column} = fact.{fact.column}" if fact.match_target else ""
        rows = rowcount(
            session.execute(
                text(
                    f"DELETE FROM {fact.table} main USING {fact.table} fact, {COPIES} copy "
                    f"WHERE copy.kind = :kind AND fact.{fact.column} = copy.logical_id "
                    f"AND fact.project_branch_id = :branch "
                    f"AND NOT ({fact.same_row_sql('main', 'fact')}){target}{keys} "
                    f"AND {main_owned_sql('main', table=fact.table)}"
                ),
                {"branch": branch_id, "kind": fact.kind},
            )
        )
        counts[fact.table] = counts.get(fact.table, 0) + rows
        done(f"flip.replaced.{fact.table}.{fact.column}", rows)
    return counts


def refuse_key_collisions(
    session: Session, branch_id: uuid.UUID, done: StatementDone = ignore
) -> None:
    """Refuse to make a second Main row with a natural key Main already has.

    Today's merge fails the same way, when relabelling the row violates the
    unique key; membership would instead leave two Main-visible rows (I2).
    """

    for key in layered_adoption_keys():
        if key.table not in COLLISION_TABLES:
            continue
        matches = key_match("main", "fact", key.table, key.columns)
        found = (
            session.execute(
                text(
                    f"SELECT fact.id FROM {key.table} fact JOIN {key.table} main ON {matches} "
                    f"AND {main_owned_sql('main', table=key.table)} "
                    "WHERE fact.project_branch_id = :branch LIMIT 5"
                ),
                {"branch": branch_id},
            )
            .scalars()
            .all()
        )
        done(f"flip.key_collisions.{key.table}", 0)
        if found:
            raise ValueError(
                f"{key.table}: {len(found)}+ branch row(s) would share the key "
                f"({', '.join(key.columns)}) with a Main row, e.g. "
                + ", ".join(str(row_id) for row_id in found)
            )


def relabel_by_reference(
    session: Session,
    branch_id: uuid.UUID,
    operation_run_ids: set[uuid.UUID],
    done: StatementDone = ignore,
) -> dict[str, int]:
    """Branch rows that Main rows now cite become Main's, one probe per row."""

    params: dict[str, Any] = {"branch": branch_id, "operations": sorted(operation_run_ids)}
    cited = " OR ".join(
        f"EXISTS (SELECT 1 FROM {table} fact WHERE fact.projection_run_id = run.id "
        "AND fact.project_branch_id = :branch)"
        for table in _PROJECTION_RUN_FACTS
    )
    projection_runs = rowcount(
        session.execute(
            text(
                "UPDATE ontology_projection_runs run SET project_branch_id = NULL "
                f"WHERE run.project_branch_id = :branch AND ({cited} "
                "OR EXISTS (SELECT 1 FROM entity_tabular_contributions source "
                "JOIN tabular_relationship_assertions assertion "
                "ON assertion.entity_tabular_contribution_id = source.id "
                "AND assertion.branch_scope_id = :branch "
                "WHERE source.projection_run_id = run.id AND source.project_branch_id = :branch) "
                "OR (run.source_asset_kind = 'ontology_operation' "
                "AND run.source_asset_id = ANY(:operations)))"
            ).bindparams(uuid_array("operations")),
            params,
        )
    )
    done("flip.by_reference.ontology_projection_runs", projection_runs)
    operations = rowcount(
        session.execute(
            text(
                "UPDATE asset_provenance_operations operation SET project_branch_id = NULL "
                "WHERE operation.project_branch_id = :branch AND EXISTS (SELECT 1 "
                "FROM asset_unit_provenance unit WHERE unit.operation_id = operation.id "
                "AND unit.project_branch_id = :branch)"
            ),
            params,
        )
    )
    done("flip.by_reference.asset_provenance_operations", operations)
    corrections = rowcount(
        session.execute(
            text(
                "UPDATE asset_edge_corrections correction SET project_branch_id = NULL "
                "FROM asset_edges edge WHERE correction.project_branch_id = :branch "
                "AND correction.edge_id = edge.id "
                f"AND {main_owned_sql('edge', table='asset_edges')}"
            ),
            params,
        )
    )
    done("flip.by_reference.asset_edge_corrections", corrections)
    return {
        "projection_runs": projection_runs,
        "source_operations": operations,
        "edge_corrections": corrections,
    }


__all__ = [
    "COLLISION_TABLES",
    "delete_replaced_main_rows",
    "refuse_key_collisions",
    "relabel_by_reference",
]
