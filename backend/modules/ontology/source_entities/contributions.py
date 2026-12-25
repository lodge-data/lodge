"""Source contribution helpers for entity projection.

Implementation lives in sibling submodules: shared constants/dataclass/small
helpers in ``contribution_helpers.py``, the upsert path in
``contribution_upsert.py``, and the projection-into-canonical-entity path in
``contribution_projection.py``. This module re-exports the public surface so
existing import sites (``...source_entities.contributions``) keep working
unchanged.
"""

from __future__ import annotations

from backend.modules.ontology.source_entities.contribution_helpers import (
    CONTRIBUTION_STATUS_EXTRACTED,
    CONTRIBUTION_STATUS_PROJECTED,
    ProjectedEntityContribution,
    document_entity_contribution_key,
    entity_record_within_contract_limits,
)
from backend.modules.ontology.source_entities.contribution_projection import (
    project_source_entity_contribution,
)
from backend.modules.ontology.source_entities.contribution_upsert import (
    upsert_source_entity_contribution,
)

__all__ = [
    "CONTRIBUTION_STATUS_EXTRACTED",
    "CONTRIBUTION_STATUS_PROJECTED",
    "ProjectedEntityContribution",
    "document_entity_contribution_key",
    "entity_record_within_contract_limits",
    "project_source_entity_contribution",
    "upsert_source_entity_contribution",
]
