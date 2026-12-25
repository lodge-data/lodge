"""DAG rules for an entity type's ``parent_type`` reference."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Optional

from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.modules.ontology.entity_types.errors import InvalidParentTypeError


def validate_parent_type(
    session: Session,
    *,
    lookup: Callable[..., Optional[EntityTypeDefinition]],
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    child_name: str,
    child_stratum: str,
    parent_type: Optional[str],
) -> None:
    """Validate a ``parent_type`` DAG reference for a type.

    Enforces three invariants (no-op when ``parent_type`` is ``None``):

    1. The parent must be an existing, non-deprecated entity type in the
       same project.
    2. The parent's ``stratum`` must equal the child's ``stratum``.
    3. Walking the parent chain must not revisit ``child_name`` (self- or
       ancestor-cycle), and must not loop on a pre-existing cycle.
    """

    if parent_type is None:
        return
    if parent_type == child_name:
        raise InvalidParentTypeError(f"parent_type {parent_type!r} cannot be the type's own name")
    # Walk from the immediate parent up the chain. ``seen`` starts with the
    # child so a cycle back through it is caught even before the child row
    # exists (create path). Each step must resolve to an active same-project
    # type sharing the child's stratum.
    seen: set[str] = {child_name}
    current: Optional[str] = parent_type
    while current is not None:
        if current in seen:
            raise InvalidParentTypeError(
                f"parent_type {parent_type!r} would create a cycle in the "
                f"type hierarchy (revisits {current!r})"
            )
        seen.add(current)
        parent_row = lookup(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            name=current,
        )
        if parent_row is None or parent_row.deprecated_at is not None:
            raise InvalidParentTypeError(
                f"parent_type {current!r} must reference an existing, "
                "non-deprecated entity type in this project"
            )
        if parent_row.stratum != child_stratum:
            raise InvalidParentTypeError(
                f"parent_type {parent_row.name!r} is in stratum "
                f"{parent_row.stratum!r} but the child is in stratum "
                f"{child_stratum!r}; a parent must share the child's stratum"
            )
        current = parent_row.parent_type
