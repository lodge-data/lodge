"""Shared SQL branch-visibility predicates and row type for revision reads."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from backend.core.ontology.branch_scope import branch_resource_overlay_predicate_sql

#: Raw-SQL branch visibility predicate for the ``entity_relationships`` alias
#: ``r``. Callers bind ``current_project_branch_id``: Main sees only Main rows;
#: a branch additionally sees its own rows.
RELATIONSHIP_TEST_SCOPE_SQL = branch_resource_overlay_predicate_sql(
    "r", resource_kind="relationship"
)
SOURCE_ENTITY_TEST_SCOPE_SQL = branch_resource_overlay_predicate_sql(
    "source_entity", resource_kind="entity"
)
TARGET_ENTITY_TEST_SCOPE_SQL = branch_resource_overlay_predicate_sql(
    "target_entity", resource_kind="entity"
)
RAW_FROM_ENTITY_TEST_SCOPE_SQL = branch_resource_overlay_predicate_sql(
    "raw_from_entity", resource_kind="entity"
)
RAW_TO_ENTITY_TEST_SCOPE_SQL = branch_resource_overlay_predicate_sql(
    "raw_to_entity", resource_kind="entity"
)


@dataclass(frozen=True)
class CanonicalRelationshipRow:
    relationship_id: uuid.UUID
    canonical_from_entity_id: uuid.UUID
    canonical_to_entity_id: uuid.UUID


# Valid-time filter: keep a relationship when the requested instant falls in
# its interval, and/or when its interval overlaps the requested range. NULL
# relationship bounds are unbounded; NULL query bounds disable that filter.
RELATIONSHIP_VALID_AT_SQL = (
    "((CAST(:valid_at AS timestamptz) IS NULL"
    " OR ((r.valid_from IS NULL OR r.valid_from <= CAST(:valid_at AS timestamptz))"
    " AND (r.valid_to IS NULL OR r.valid_to >= CAST(:valid_at AS timestamptz))))"
    " AND (CAST(:valid_to AS timestamptz) IS NULL"
    " OR r.valid_from IS NULL OR r.valid_from <= CAST(:valid_to AS timestamptz))"
    " AND (CAST(:valid_from AS timestamptz) IS NULL"
    " OR r.valid_to IS NULL OR r.valid_to >= CAST(:valid_from AS timestamptz)))"
)

__all__ = [
    "RELATIONSHIP_VALID_AT_SQL",
    "RELATIONSHIP_TEST_SCOPE_SQL",
    "SOURCE_ENTITY_TEST_SCOPE_SQL",
    "TARGET_ENTITY_TEST_SCOPE_SQL",
    "RAW_FROM_ENTITY_TEST_SCOPE_SQL",
    "RAW_TO_ENTITY_TEST_SCOPE_SQL",
    "CanonicalRelationshipRow",
]
