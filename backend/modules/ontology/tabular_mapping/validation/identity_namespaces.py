"""Identity namespace validation for tabular mappings."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import (
    identifier_namespaces_for_claim_specs,
)


def validate_identifier_claim_namespaces(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    mapping_config: dict[str, Any],
) -> None:
    try:
        identifier_namespaces_for_claim_specs(
            session,
            tenant_id=tenant_id,
            specs=compile_tabular_identifier_claim_specs(mapping_config),
        )
    except (InvalidIdentityNamespaceError, InvalidResolutionContractError) as exc:
        raise MappingValidationError(str(exc)) from exc
