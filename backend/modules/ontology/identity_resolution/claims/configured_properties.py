"""Contract-declared identity properties used by generic claim backfill."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.types import (
    ExtractedIdentifier,
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
    _normalize_key,
    normalize_identifier_value,
)


def require_registered_configured_namespaces(
    configured_namespaces: frozenset[str],
    *,
    registered_namespaces: Iterable[str],
) -> None:
    """Reject corrupt contracts before their fallback path scans entity JSON."""

    missing = sorted(configured_namespaces - set(registered_namespaces))
    if missing:
        raise InvalidResolutionContractError(
            f"configured identity namespace(s) are not registered: {missing!r}"
        )


def configured_namespaces_for_backfill(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
    explicit_namespaces: Iterable[str],
) -> frozenset[str]:
    explicit = frozenset(
        _normalize_key(name) for name in explicit_namespaces if _normalize_key(name)
    )
    if explicit or not entity_type_name or entity_type_name == "*":
        return explicit
    stmt = (
        select(EntityResolutionContract)
        .where(
            col(EntityResolutionContract.project_id) == project_id,
            col(EntityResolutionContract.entity_type_name) == _normalize_key(entity_type_name),
            col(EntityResolutionContract.enabled).is_(True),
            branch_scope_clause(EntityResolutionContract),
        )
        .order_by(col(EntityResolutionContract.version).desc())
        .limit(1)
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
    contract = session.exec(stmt).one_or_none()
    if contract is None:
        return frozenset()
    return frozenset(
        _normalize_key(name)
        for name in [
            *(contract.hard_identifier_namespaces or []),
            *(contract.weak_identifier_namespaces or []),
        ]
        if _normalize_key(name)
    )


def configured_property_claim(
    *,
    namespace_name: str,
    raw_value: Any,
    source_path: str,
) -> ExtractedIdentifier | None:
    try:
        normalized_value = normalize_identifier_value(namespace_name, raw_value)
    except InvalidIdentityNamespaceError:
        return None
    return ExtractedIdentifier(
        namespace_name=namespace_name,
        raw_value=str(raw_value),
        normalized_value=normalized_value,
        source_path=source_path,
        source="entity.properties.contract_identity",
    )


__all__ = [
    "configured_namespaces_for_backfill",
    "configured_property_claim",
    "require_registered_configured_namespaces",
]
