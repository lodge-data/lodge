"""
Compatibility exports for entity resolution agent tools.

Concrete tool implementations live in focused modules so oversized agent code
stays easier to review and verify.
"""

from backend.core.ontology.registry.resolution_tools import (
    GetEntityProfileTool as GetEntityProfileTool,
)
from backend.core.ontology.registry.resolution_tools import (
    SearchRegistryTool as SearchRegistryTool,
)
from backend.core.ontology.resolution.entity_tool import (
    CommitEntityTool as CommitEntityTool,
)
from backend.core.ontology.resolution.relationship_tool import (
    CommitRelationshipTool as CommitRelationshipTool,
)
from backend.core.ontology.resolution.support import (
    _coerce_document_uuid as _coerce_document_uuid,
)
from backend.core.ontology.resolution.support import (
    _emit_entity_lineage as _emit_entity_lineage,
)
