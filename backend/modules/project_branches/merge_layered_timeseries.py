"""Time-series publication replacement for the merge.

A mapping's complete branch publication (coverage marker with a run, counts
that match, every source on an accepted entity) replaces Main's snapshot for
that mapping and stays labelled with the branch, which is about to be a member.
Branch rows of a mapping that does not qualify move to the residual branch.
Runs before the member row exists, so ``main_owned_sql`` still means Main
without this branch.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.project_branches.merge_layered_plan import label_assignments, uuid_array
from backend.modules.project_branches.merge_layered_progress import rowcount

COPIES = "_layered_merge_copies"
_SNAPSHOT_TABLES = (
    "entity_timeseries_source_refs",
    "entity_timeseries_property_definitions",
    "entity_timeseries_source_ref_coverage",
)
_SCOPE = "AND {alias}.project_id = :project AND {alias}.tenant_id IS NOT DISTINCT FROM :tenant"


def replace_timeseries_publications(
    session: Session,
    *,
    branch_id: uuid.UUID,
    residual_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, int]:
    params: dict[str, object] = {
        "branch": branch_id,
        "residual": residual_id,
        "project": project_id,
        "tenant": tenant_id,
    }
    candidates = list(
        session.scalars(
            text(
                "SELECT coverage.mapping_id FROM entity_timeseries_source_ref_coverage coverage "
                "JOIN tabular_ontology_mappings mapping ON mapping.id = coverage.mapping_id "
                "WHERE coverage.project_branch_id = :branch "
                "AND coverage.materialization_run_id IS NOT NULL "
                + _SCOPE.format(alias="coverage")
                + " "
                + _SCOPE.format(alias="mapping")
            ),
            params,
        )
    )
    _rebase_working_copy_sources(session, params, candidates)
    qualified = [
        mapping_id
        for mapping_id in candidates
        if _publication_complete(session, params, mapping_id)
    ]
    counts = {
        "timeseries_source_ref_conflicts": 0,
        "timeseries_property_definition_conflicts": 0,
        "timeseries_source_ref_coverage_conflicts": 0,
    }
    if qualified:
        for table, counter in zip(_SNAPSHOT_TABLES, counts, strict=True):
            counts[counter] = rowcount(
                session.execute(
                    text(
                        f"DELETE FROM {table} main WHERE main.mapping_id = ANY(:mappings) "
                        f"AND {main_owned_sql('main', table=table)} " + _SCOPE.format(alias="main")
                    ).bindparams(uuid_array("mappings")),
                    {**params, "mappings": qualified},
                )
            )
        counts["timeseries_materialization_runs"] = rowcount(
            session.execute(
                text(
                    "UPDATE tabular_ontology_materialization_runs run SET project_branch_id = NULL "
                    "FROM entity_timeseries_source_ref_coverage coverage "
                    "WHERE coverage.project_branch_id = :branch "
                    "AND coverage.mapping_id = ANY(:mappings) "
                    "AND run.id = coverage.materialization_run_id "
                    "AND run.project_branch_id = :branch "
                    "AND run.project_id = coverage.project_id "
                    "AND run.tenant_id IS NOT DISTINCT FROM coverage.tenant_id"
                ).bindparams(uuid_array("mappings")),
                {**params, "mappings": qualified},
            )
        )
    # Every mapping the project knows, not only the candidates: a branch may
    # hold sources or definitions of a mapping it never finished publishing.
    # A publication the branch labelled in another project is never a
    # candidate; it is rejected too, or membership would make it Main there.
    rejected = list(
        session.scalars(
            text(
                "SELECT id FROM tabular_ontology_mappings WHERE (project_id = :project "
                "OR id IN (SELECT coverage.mapping_id FROM entity_timeseries_source_ref_coverage "
                "coverage WHERE coverage.project_branch_id = :branch)) "
                "AND id <> ALL(:qualified)"
            ).bindparams(uuid_array("qualified")),
            {**params, "qualified": qualified},
        )
    )
    for table in _SNAPSHOT_TABLES:
        kept = session.execute(
            text(
                f"SELECT count(*) FROM {table} WHERE mapping_id = ANY(:mappings) "
                "AND project_branch_id = :branch"
            ).bindparams(uuid_array("mappings")),
            {**params, "mappings": qualified},
        ).scalar_one()
        counts[table.removeprefix("entity_")] = int(kept)
        if rejected:
            session.execute(
                text(
                    f"UPDATE {table} SET {label_assignments(table, 'residual')} "
                    "WHERE mapping_id = ANY(:mappings) AND project_branch_id = :branch"
                ).bindparams(uuid_array("mappings")),
                {**params, "mappings": rejected},
            )
    return counts


def _rebase_working_copy_sources(
    session: Session, params: dict[str, object], candidates: list[uuid.UUID]
) -> None:
    """Point sources on committed entity working copies at their Main rows.

    Two sources can collapse onto one logical key; the one already on the
    logical row wins, then the smallest id.
    """

    if not candidates:
        return
    scoped = {**params, "mappings": candidates}
    duplicates = session.execute(
        text(
            "WITH ranked AS (SELECT source.id, row_number() OVER ("
            "PARTITION BY COALESCE(copy.logical_id, source.entity_id), source.mapping_id, "
            "source.identity_filter_key ORDER BY "
            "CASE WHEN copy.working_id IS NULL THEN 0 ELSE 1 END, source.id) AS rank "
            "FROM entity_timeseries_source_refs source "
            f"LEFT JOIN {COPIES} copy ON copy.kind = 'entity' "
            "AND copy.working_id = source.entity_id "
            "WHERE source.project_branch_id = :branch AND source.mapping_id = ANY(:mappings) "
            + _SCOPE.format(alias="source")
            + ") DELETE FROM entity_timeseries_source_refs source USING ranked "
            "WHERE source.id = ranked.id AND ranked.rank > 1 RETURNING source.mapping_id"
        ).bindparams(uuid_array("mappings")),
        scoped,
    )
    deduplicated = sorted({row[0] for row in duplicates})
    session.execute(
        text(
            "UPDATE entity_timeseries_source_refs source SET entity_id = copy.logical_id "
            f"FROM {COPIES} copy WHERE copy.kind = 'entity' "
            "AND source.entity_id = copy.working_id "
            "AND source.project_branch_id = :branch AND source.mapping_id = ANY(:mappings) "
            + _SCOPE.format(alias="source")
        ).bindparams(uuid_array("mappings")),
        scoped,
    )
    if deduplicated:
        session.execute(
            text(
                "UPDATE entity_timeseries_source_ref_coverage coverage SET source_count = ("
                "SELECT count(*) FROM entity_timeseries_source_refs source "
                "WHERE source.project_branch_id = :branch "
                "AND source.mapping_id = coverage.mapping_id "
                "AND source.project_id = coverage.project_id "
                "AND source.tenant_id IS NOT DISTINCT FROM coverage.tenant_id) "
                "WHERE coverage.project_branch_id = :branch "
                "AND coverage.mapping_id = ANY(:mappings)"
            ).bindparams(uuid_array("mappings")),
            {**params, "mappings": deduplicated},
        )


def _publication_complete(
    session: Session, params: dict[str, object], mapping_id: uuid.UUID
) -> bool:
    """The coverage counts match and every source is on an entity the merge keeps.

    After the pre-flip batches a branch-created entity that merges still carries
    the branch label; a working copy's sources were just moved to its Main row.
    """

    return bool(
        session.execute(
            text(
                "SELECT coverage.source_count = (SELECT count(*) "
                "FROM entity_timeseries_source_refs source "
                "WHERE source.project_branch_id = :branch AND source.mapping_id = :mapping "
                "AND source.project_id = coverage.project_id "
                "AND source.tenant_id IS NOT DISTINCT FROM coverage.tenant_id) "
                "AND coverage.definition_count = (SELECT count(*) "
                "FROM entity_timeseries_property_definitions definition "
                "WHERE definition.project_branch_id = :branch AND definition.mapping_id = :mapping "
                "AND definition.project_id = coverage.project_id "
                "AND definition.tenant_id IS NOT DISTINCT FROM coverage.tenant_id "
                "AND definition.definition_fingerprint = coverage.definition_fingerprint) "
                "AND NOT EXISTS (SELECT 1 FROM entity_timeseries_source_refs source "
                "WHERE source.project_branch_id = :branch AND source.mapping_id = :mapping "
                + _SCOPE.format(alias="source")
                + " AND NOT EXISTS (SELECT 1 FROM entities entity "
                "WHERE entity.id = source.entity_id AND entity.project_branch_id = :branch) "
                f"AND NOT EXISTS (SELECT 1 FROM {COPIES} copy WHERE copy.kind = 'entity' "
                "AND copy.logical_id = source.entity_id)) "
                "FROM entity_timeseries_source_ref_coverage coverage "
                "WHERE coverage.project_branch_id = :branch AND coverage.mapping_id = :mapping"
            ),
            {**params, "mapping": mapping_id},
        ).scalar_one()
    )


__all__ = ["COPIES", "replace_timeseries_publications"]
