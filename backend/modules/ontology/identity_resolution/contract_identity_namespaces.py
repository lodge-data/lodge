"""Identity namespace registration for resolution contracts."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.modules.ontology.identity_resolution import InvalidResolutionContractError


def ensure_configured_identity_namespaces(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespace_names: list[str],
) -> None:
    """Register declared ontology properties used as explicit identity keys."""

    requested = set(namespace_names)
    if not requested:
        return
    namespace_stmt = select(IdentityNamespace).where(
        col(IdentityNamespace.name).in_(requested),
        col(IdentityNamespace.active).is_(True),
    )
    if tenant_id is None:
        namespace_stmt = namespace_stmt.where(col(IdentityNamespace.tenant_id).is_(None))
    else:
        namespace_stmt = namespace_stmt.where(
            (col(IdentityNamespace.tenant_id) == tenant_id)
            | (col(IdentityNamespace.tenant_id).is_(None))
        )
    registered = {row.name for row in session.exec(namespace_stmt)}
    missing = requested - registered
    if not missing:
        return

    type_stmt = select(EntityTypeDefinition).where(
        col(EntityTypeDefinition.project_id) == project_id,
        col(EntityTypeDefinition.name) == entity_type_name.strip().lower(),
        branch_scope_clause(EntityTypeDefinition),
    )
    if tenant_id is None:
        type_stmt = type_stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        type_stmt = type_stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    property_names = {
        str(item.get("name") or "").strip().lower()
        for row in session.exec(type_stmt)
        for item in (row.properties or [])
        if isinstance(item, dict)
    }
    unsupported = sorted(missing - property_names)
    if unsupported:
        raise InvalidResolutionContractError(
            "unregistered identity namespace(s) do not match declared properties on "
            f"{entity_type_name!r}: {unsupported!r}"
        )
    for name in sorted(missing):
        session.add(
            IdentityNamespace(
                tenant_id=tenant_id,
                name=name,
                display_name=name.replace("_", " ").title(),
                description=f"Identity key sourced from the {entity_type_name}.{name} property.",
                metadata_json={
                    "source": "resolution_contract",
                    "entity_type": entity_type_name.strip().lower(),
                    "property": name,
                },
            )
        )
    session.flush()


__all__ = ["ensure_configured_identity_namespaces"]
