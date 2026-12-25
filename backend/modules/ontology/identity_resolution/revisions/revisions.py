"""Entity graph revision creation, activation, listing, and export.

Re-export surface: creation/activation live in ``revisions_lifecycle_ops``,
lookup/listing/export live in ``revisions_query``. Kept as a single import
surface because external callers import all of these from
``backend.modules.ontology.identity_resolution.revisions.revisions``.
"""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
    activate_entity_graph_revision,
    create_entity_graph_revision,
    ensure_baseline_entity_graph_revision,
    refresh_entity_graph_revision_metadata,
)
from backend.modules.ontology.identity_resolution.revisions.revisions_query import (
    active_entity_graph_revision_id,
    export_entity_graph_revision,
    list_entity_graph_revisions,
)

__all__ = [
    "activate_entity_graph_revision",
    "active_entity_graph_revision_id",
    "create_entity_graph_revision",
    "ensure_baseline_entity_graph_revision",
    "export_entity_graph_revision",
    "list_entity_graph_revisions",
    "refresh_entity_graph_revision_metadata",
]
