"""Bounded target-key preload for direct tabular relationships."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Sequence

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause, owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.tabular_mapping.common import _tenant_filter
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    contribution_in_versions,
)

# Python bytes the preload may retain for one direct target's keys. A whole
# preloaded dimension is held for the life of the run, so the bound is on
# memory, not on a row count that means nothing across key widths.
DIRECT_TARGET_PRELOAD_BYTE_BUDGET = 256 * 1024 * 1024
# What one preloaded key costs beyond its own string: the entry in the row-key
# set (~32B amortized), the ``_EntityEndpointRef`` and its dict entry in
# ``target_entities_by_row_key`` (~250B incl. the endpoint's UUID objects),
# and the identity tuple plus dict entry in the by-identity index (~200B).
ESTIMATED_RETAINED_BYTES_PER_KEY = 480
_KEY_FETCH_BATCH = 10_000
_ROW_KEY_RETAINED_BYTES = sys.getsizeof("0" * 64)


def bounded_relationship_target_row_keys(
    session: Session,
    *,
    target_mapping: TabularOntologyMapping,
    target_mapping_ids: Sequence[uuid.UUID],
    target_entity_type: str,
    tenant_id: uuid.UUID | None,
    byte_budget: int | None = None,
) -> set[str] | None:
    """Return every key for a bounded target, or ``None`` once the budget is spent.

    Keys stream from the database in batches and the running estimate is
    checked per key, so a target that is too large costs at most one budget's
    worth of keys before the caller falls back to the source-filtered path.
    """

    if byte_budget is None:
        byte_budget = DIRECT_TARGET_PRELOAD_BYTE_BUDGET
    if byte_budget <= 0:
        return None
    # A DataTable's row count is an upper bound on distinct contribution keys,
    # not proof that the retained-key cache cannot fit: many rows may share a
    # key.  Use a conservative estimate to avoid speculative large preloads
    # before opening a server-side cursor over the full contribution history.
    # Returning None only changes which bounded resolver is used, never which
    # endpoints are eligible.
    session_get = getattr(session, "get", None)
    if callable(session_get):
        table = session_get(DataTable, target_mapping.datatable_id)
        row_count = getattr(table, "row_count", 0)
        if isinstance(row_count, int) and row_count > 0:
            minimum_bytes = ESTIMATED_RETAINED_BYTES_PER_KEY + _ROW_KEY_RETAINED_BYTES
            if row_count * minimum_bytes > byte_budget:
                return None
    stmt = (
        select(EntityTabularContribution.row_key)
        .join(Entity, col(Entity.id) == col(EntityTabularContribution.entity_id))
        .where(col(EntityTabularContribution.datatable_id) == target_mapping.datatable_id)
        # The target's version lineage (``target_mapping_version_ids``), never
        # sibling mappings that share the table.
        .where(contribution_in_versions(target_mapping_ids))
        .where(col(EntityTabularContribution.project_id) == target_mapping.project_id)
        .where(col(Entity.project_id) == target_mapping.project_id)
        .where(col(Entity.entity_type) == target_entity_type)
        .where(col(EntityTabularContribution.relationship_id).is_(None))
        .where(col(EntityTabularContribution.row_key).is_not(None))
        .distinct()
    )
    branch_id = current_project_branch_id()
    stmt = stmt.where(
        main_owned_clause(EntityTabularContribution)
        if branch_id is None
        else or_(
            main_owned_clause(EntityTabularContribution),
            owned_by_clause(EntityTabularContribution, branch_id),
        )
    )
    stmt = _tenant_filter(stmt, EntityTabularContribution, tenant_id)
    stmt = _tenant_filter(stmt, Entity, tenant_id)
    target_row_keys: set[str] = set()
    estimated_bytes = 0
    result = session.scalars(stmt.execution_options(yield_per=_KEY_FETCH_BATCH))
    try:
        for row_key in result:
            if row_key is None:
                continue
            estimated_bytes += sys.getsizeof(row_key) + ESTIMATED_RETAINED_BYTES_PER_KEY
            if estimated_bytes > byte_budget:
                return None
            target_row_keys.add(row_key)
    finally:
        result.close()
    return target_row_keys


__all__ = [
    "DIRECT_TARGET_PRELOAD_BYTE_BUDGET",
    "ESTIMATED_RETAINED_BYTES_PER_KEY",
    "bounded_relationship_target_row_keys",
]
