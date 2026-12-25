"""The relationship types a contract's linked-record keys may name."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.cross_project import relationship_type_definition
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
    normalize_composite_key_config,
    related_entity_relationship,
)


def require_defined_related_entity_types(
    session: Session, *, project_id: uuid.UUID, composite_key_config: dict[str, Any] | None
) -> None:
    """Refuse a key on a relationship the project does not define.

    Such a key matches nothing and would look like a rule that found no
    duplicates.
    """

    named = {
        relationship
        for spec in normalize_composite_key_config(composite_key_config).get("keys", [])
        if (relationship := related_entity_relationship(spec))
    }
    missing = sorted(
        name for name in named if relationship_type_definition(session, project_id, name) is None
    )
    if missing:
        raise InvalidResolutionContractError(
            f"composite_key_config names relationship type(s) this project does not define: "
            f"{missing!r}"
        )


__all__ = ["require_defined_related_entity_types"]
