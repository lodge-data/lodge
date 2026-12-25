"""Revision-aware relationship endpoint helpers for ontology read models.

This module is a re-export shim: the shared SQL predicates and row type live
in ``revision_sql``, single-entity/member lookups in ``revision_entity_lookup``,
and the canonical-relationship-row queries in ``revision_relationship_rows``.
Import from any of the three; all are re-exported here for backward
compatibility.
"""

from __future__ import annotations

from backend.modules.ontology.read_models.revision_entity_lookup import (
    active_entity_graph_revision_id_for_project,
    canonical_endpoint_ids_for_relationship,
    canonical_entity_id_for_entity,
    canonical_entity_id_for_member,
)
from backend.modules.ontology.read_models.revision_entity_relationship_window import (
    canonical_relationship_rows_for_entity,
    canonical_relationship_window_for_entity,
)
from backend.modules.ontology.read_models.revision_relationship_rows import (
    canonical_relationship_rows_for_entities,
    canonical_relationship_rows_for_project,
)
from backend.modules.ontology.read_models.revision_sql import CanonicalRelationshipRow

__all__ = [
    "CanonicalRelationshipRow",
    "active_entity_graph_revision_id_for_project",
    "canonical_endpoint_ids_for_relationship",
    "canonical_entity_id_for_entity",
    "canonical_entity_id_for_member",
    "canonical_relationship_rows_for_entities",
    "canonical_relationship_window_for_entity",
    "canonical_relationship_rows_for_project",
    "canonical_relationship_rows_for_entity",
]
