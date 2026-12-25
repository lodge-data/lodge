"""Business glossary — hierarchical terms + per-asset assignment.

The glossary lives alongside the data as a first-class artifact
(see the GlossaryTerm model rationale). This module holds the read/write
helpers shared between the admin CRUD API and the
assignment flows.
"""

from backend.modules.glossary.assignments import (
    GlossaryAssetNotFoundError,
    assets_for_term,
    attach_term,
    detach_term,
    terms_for_asset,
)
from backend.modules.glossary.relationships import (
    RELATIONSHIP_TYPES,
    RelationshipType,
    UnknownRelationshipTypeError,
    link_terms,
    relationships_for_term,
    unlink_terms,
)
from backend.modules.glossary.review import (
    IllegalStatusTransitionError,
    propose_term,
    transition_status,
)
from backend.modules.glossary.service import (
    TERM_STATUSES,
    UnknownTermStatusError,
    create_term,
    delete_term,
    get_term,
    list_terms,
    term_tree,
    update_term,
)

__all__ = [
    "RELATIONSHIP_TYPES",
    "RelationshipType",
    "TERM_STATUSES",
    "IllegalStatusTransitionError",
    "GlossaryAssetNotFoundError",
    "UnknownRelationshipTypeError",
    "UnknownTermStatusError",
    "assets_for_term",
    "attach_term",
    "create_term",
    "delete_term",
    "detach_term",
    "get_term",
    "link_terms",
    "list_terms",
    "propose_term",
    "relationships_for_term",
    "term_tree",
    "terms_for_asset",
    "transition_status",
    "unlink_terms",
    "update_term",
]
