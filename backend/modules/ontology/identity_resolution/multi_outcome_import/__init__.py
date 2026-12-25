"""Import multi-outcome resolution adjudication through Lodge-owned boundaries.

Split into ``types.py`` (result/schema types), ``planning.py`` (identity-action
planning), and ``apply.py`` (validate/apply orchestration); this module
re-exports the original public surface so external imports of
``identity_resolution.multi_outcome_import`` are unaffected (move-only split).
"""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.multi_outcome_import.apply import (
    import_multi_outcome_adjudication,
)
from backend.modules.ontology.identity_resolution.multi_outcome_import.planning import (
    plan_multi_outcome_identity_actions,
)
from backend.modules.ontology.identity_resolution.multi_outcome_import.types import (
    MULTI_OUTCOME_IMPORT_SCHEMA,
    MultiOutcomeIdentityPlanResult,
    MultiOutcomeImportResult,
)
from backend.modules.ontology.identity_resolution.specialization_relationship_import import (
    RelationshipPlanImportResult,
    import_specialization_relationship_plan_rows,
)

__all__ = [
    "MULTI_OUTCOME_IMPORT_SCHEMA",
    "MultiOutcomeIdentityPlanResult",
    "MultiOutcomeImportResult",
    "RelationshipPlanImportResult",
    "import_multi_outcome_adjudication",
    "import_specialization_relationship_plan_rows",
    "plan_multi_outcome_identity_actions",
]
