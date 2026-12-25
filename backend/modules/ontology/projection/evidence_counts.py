"""Relationship evidence counts per projection run, scoped by run from the start.

``ontology_relationship_evidence`` is the logical evidence view: legacy
contribution rows minus those superseded by a compact assertion or a bundle,
plus the compact assertions, plus every bundled observation. Counting through
the view for one run still expands every bundle in the project before the run
filter applies, which does not finish on a large ontology. This module counts
the same three sources with the run predicate on each, so each leg is an
index range on ``projection_run_id``; the supersession predicates are the
view's own constants, so the two cannot drift.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.knowledge.tabular_relationship_assertions import (
    LEGACY_ROW_BUNDLED_SQL,
    LEGACY_ROW_COMPACTED_SQL,
)


def _run_array(name: str) -> Any:
    return bindparam(name, type_=ARRAY(PG_UUID(as_uuid=True)))


# Legacy rows from projectors other than the tabular relationship join can
# never be superseded, so they are a plain index-range count.
_PLAIN_LEGACY_SQL = text(
    """
    SELECT c.projection_run_id, count(*)::bigint
    FROM ontology_relationship_contributions c
    WHERE c.projection_run_id = ANY(:run_ids)
      AND strpos(coalesce(c.projector_id, ''), 'tabular_relationship_join:') <> 1
    GROUP BY c.projection_run_id
    """
).bindparams(_run_array("run_ids"))

# Tabular legacy rows, counted without the supersession predicates. Used
# when the project holds no compact assertion and no bundle for the run's
# mappings, which is when both predicates are known to be false.
_TABULAR_LEGACY_SQL = text(
    """
    SELECT c.projection_run_id, count(*)::bigint
    FROM ontology_relationship_contributions c
    WHERE c.projection_run_id = ANY(:run_ids)
      AND strpos(coalesce(c.projector_id, ''), 'tabular_relationship_join:') = 1
    GROUP BY c.projection_run_id
    """
).bindparams(_run_array("run_ids"))

_TABULAR_MAPPINGS_SQL = text(
    """
    SELECT DISTINCT split_part(c.projector_id, ':', 2)
    FROM ontology_relationship_contributions c
    WHERE c.projection_run_id = ANY(:run_ids)
      AND strpos(coalesce(c.projector_id, ''), 'tabular_relationship_join:') = 1
    """
).bindparams(_run_array("run_ids"))

_MAPPINGS_HAVE_TWINS_SQL = text(
    """
    SELECT EXISTS (
        SELECT 1
        FROM tabular_relationship_assertions compact
        JOIN entity_tabular_contributions source_row
          ON source_row.id = compact.entity_tabular_contribution_id
        WHERE source_row.mapping_id = ANY(:mapping_ids)
    ) OR EXISTS (
        SELECT 1 FROM tabular_relationship_bundles bundle
        WHERE bundle.mapping_id = ANY(:mapping_ids)
    )
    """
).bindparams(bindparam("mapping_ids", type_=ARRAY(PG_UUID(as_uuid=True))))

# The exact form: tabular legacy rows minus compacted or bundled twins. Only
# reached when twins can exist, so the per-row predicates pay for themselves.
_GUARDED_TABULAR_LEGACY_SQL = text(
    f"""
    SELECT c.projection_run_id, count(*)::bigint
    FROM ontology_relationship_contributions c
    WHERE c.projection_run_id = ANY(:run_ids)
      AND strpos(coalesce(c.projector_id, ''), 'tabular_relationship_join:') = 1
      AND NOT {LEGACY_ROW_COMPACTED_SQL}
      AND NOT {LEGACY_ROW_BUNDLED_SQL}
    GROUP BY c.projection_run_id
    """
).bindparams(_run_array("run_ids"))


def _same_branch_as_source(alias: str, table: str) -> str:
    return same_scope_sql(
        f"{alias}.project_branch_id",
        "source_row.project_branch_id",
        left_table=table,
        right_table="entity_tabular_contributions",
    )


_COMPACT_ROWS_SQL = text(
    f"""
    SELECT source_row.projection_run_id, count(*)::bigint
    FROM tabular_relationship_assertions compact
    JOIN entity_tabular_contributions source_row
      ON source_row.id = compact.entity_tabular_contribution_id
    JOIN entity_relationships relationship
      ON relationship.id = compact.relationship_id
     AND relationship.project_id = source_row.project_id
     AND relationship.tenant_id IS NOT DISTINCT FROM source_row.tenant_id
     AND {_same_branch_as_source("relationship", "entity_relationships")}
    WHERE source_row.projection_run_id = ANY(:run_ids)
      AND {_same_branch_as_source("compact", "tabular_relationship_assertions")}
    GROUP BY source_row.projection_run_id
    """
).bindparams(_run_array("run_ids"))

# A bundle belongs to the run that owns its source row, which survives
# reruns; the bundle's own run column does not.
_BUNDLED_ROWS_SQL = text(
    f"""
    SELECT source_row.projection_run_id, sum(cardinality(bundle.relationship_ids))::bigint
    FROM entity_tabular_contributions source_row
    JOIN tabular_relationship_bundles bundle
      ON bundle.project_id = source_row.project_id
     AND bundle.tenant_id IS NOT DISTINCT FROM source_row.tenant_id
     AND {_same_branch_as_source("bundle", "tabular_relationship_bundles")}
     AND bundle.mapping_id = source_row.mapping_id
     AND bundle.source_entity_id = source_row.entity_id
     AND bundle.row_key = source_row.row_key
    WHERE source_row.projection_run_id = ANY(:run_ids)
      AND source_row.relationship_id IS NULL
    GROUP BY source_row.projection_run_id
    """
).bindparams(_run_array("run_ids"))


def _counts(session: Session, statement: Any, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    return {
        run_id: int(count or 0)
        for run_id, count in session.execute(statement, {"run_ids": run_ids})
        if run_id is not None
    }


def relationship_evidence_counts_by_run(
    session: Session, run_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Logical relationship evidence rows per run; runs with none are absent.

    Every leg is an index range on ``projection_run_id``. The one per-row
    predicate pair (is this tabular legacy row superseded by a compact
    assertion or a bundle) runs only when the run's mappings have any
    assertion or bundle at all; a project on the legacy ledger never pays it.
    """

    ids = list(run_ids)
    if not ids:
        return {}
    totals: dict[uuid.UUID, int] = {}

    def add(counts: dict[uuid.UUID, int]) -> None:
        for run_id, count in counts.items():
            totals[run_id] = totals.get(run_id, 0) + count

    add(_counts(session, _PLAIN_LEGACY_SQL, ids))
    suffixes = [str(raw) for (raw,) in session.execute(_TABULAR_MAPPINGS_SQL, {"run_ids": ids})]
    if suffixes:
        # A twin joins on a mapping id, so only suffixes that are mapping ids
        # can have one; rows under any other suffix count as written.
        mapping_ids: list[uuid.UUID] = []
        for suffix in suffixes:
            try:
                mapping_ids.append(uuid.UUID(suffix))
            except ValueError:
                continue
        guarded = bool(mapping_ids) and bool(
            session.execute(_MAPPINGS_HAVE_TWINS_SQL, {"mapping_ids": mapping_ids}).scalar()
        )
        add(_counts(session, _GUARDED_TABULAR_LEGACY_SQL if guarded else _TABULAR_LEGACY_SQL, ids))
    add(_counts(session, _COMPACT_ROWS_SQL, ids))
    add(_counts(session, _BUNDLED_ROWS_SQL, ids))
    return totals


__all__ = ["relationship_evidence_counts_by_run"]
