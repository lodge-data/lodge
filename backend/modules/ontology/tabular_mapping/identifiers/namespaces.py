"""Tenant-scoped identity namespace registry lookups for tabular mappings."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.models.base import new_uuid, utcnow
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.modules.ontology.identity_resolution.contracts import seed_identity_namespaces
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    SOURCE_IDENTITY_CONFIG_KEY,
    property_column_lookup,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
    normalize_namespace_name,
)
from backend.modules.ontology.tabular_mapping.common import is_headerless_export_column
from backend.modules.ontology.tabular_mapping.identifiers.types import TabularIdentifierClaimSpec


def _tenant_or_global_scope(stmt: Any, tenant_id: uuid.UUID | None) -> Any:
    """Scope a namespace query to a tenant plus the global registry.

    Seeding falls back to an existing NULL-tenant row instead of
    creating a tenant copy, so tenant-scoped lookups must accept
    global rows too.
    """
    if tenant_id is None:
        return stmt.where(col(IdentityNamespace.tenant_id).is_(None))
    return stmt.where(
        (col(IdentityNamespace.tenant_id) == tenant_id)
        | (col(IdentityNamespace.tenant_id).is_(None))
    )


def registered_namespace_names(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
) -> set[str]:
    """All active namespace names visible to a tenant (seeding built-ins first)."""
    seed_identity_namespaces(session, tenant_id=tenant_id)
    stmt = _tenant_or_global_scope(
        select(col(IdentityNamespace.name)).where(col(IdentityNamespace.active).is_(True)),
        tenant_id,
    )
    return {str(name) for name in session.exec(stmt)}


def registered_namespace_labels(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    names: set[str],
) -> dict[str, str]:
    """Display names of the active registered namespaces among ``names``.

    A read for listings: it does not seed built-ins. A tenant's own row wins
    over the global row of the same name.
    """
    if not names:
        return {}
    stmt = _tenant_or_global_scope(
        select(IdentityNamespace).where(
            col(IdentityNamespace.active).is_(True),
            col(IdentityNamespace.name).in_(names),
        ),
        tenant_id,
    )
    rows = sorted(session.exec(stmt), key=lambda row: row.tenant_id is not None)
    return {str(row.name): str(row.display_name or row.name) for row in rows}


def identifier_namespaces_for_claim_specs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    specs: list[TabularIdentifierClaimSpec],
) -> dict[str, IdentityNamespace]:
    """Resolve claim-spec namespaces against the registry.

    Explicit specs (declared in ``identity_resolution.identifier_claims``)
    hard-fail on an unregistered namespace: the operator asserted a
    real-world identifier, so a typo must not be swallowed. Inferred
    specs (auto-derived from ``identity_columns``) are dropped from the
    result instead: an identity column like ``customer_number`` keys
    rows without being a registered namespace, and must not block an
    ID-less or namespace-less mapping. Callers skip specs whose
    namespace is absent from the returned dict.
    """
    if not specs:
        return {}
    seed_identity_namespaces(session, tenant_id=tenant_id)
    requested = {spec.namespace_name for spec in specs}
    stmt = _tenant_or_global_scope(
        select(IdentityNamespace)
        .where(col(IdentityNamespace.name).in_(requested))
        .where(col(IdentityNamespace.active).is_(True)),
        tenant_id,
    )
    registered: dict[str, IdentityNamespace] = {}
    for row in session.exec(stmt):
        current = registered.get(row.name)
        if current is None or (current.tenant_id is None and row.tenant_id is not None):
            registered[row.name] = row
    explicit_missing = sorted(
        {spec.namespace_name for spec in specs if not spec.inferred} - registered.keys()
    )
    if explicit_missing:
        raise InvalidResolutionContractError(
            _unknown_namespace_message(session, tenant_id=tenant_id, name=explicit_missing[0])
        )
    return registered


def _unknown_namespace_message(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    name: str,
) -> str:
    available = sorted(registered_namespace_names(session, tenant_id=tenant_id))
    if is_headerless_export_column(name):
        hint = (
            f" Column {name!r} looks like a header-less export column (a row index, "
            "not a real-world identifier); remove it from the identity settings or "
            "re-export the file with headers."
        )
    else:
        hint = (
            " To use a new namespace, name it after the property its column maps to "
            "in property_mappings; Lodge registers it when the mapping is approved. "
            "Otherwise remove the identifier claim if this column is not a "
            "real-world identifier."
        )
    return (
        f"unknown identity namespace: {name!r}. "
        f"Registered namespaces: {', '.join(available) or 'none'}.{hint}"
    )


def property_named_claim_namespaces(mapping_config: dict[str, Any]) -> set[str]:
    """Explicit claim namespaces named after the property their column maps to.

    Naming a namespace after the mapped property is how a mapping declares a
    new identifier: the name is checked against the mapping itself, so a typo
    cannot register a stray namespace. Malformed claims are skipped here and
    reported by validation, which runs after registration.
    """
    definition = mapping_config.get(SOURCE_IDENTITY_CONFIG_KEY)
    claims = definition.get("identifier_claims") if isinstance(definition, dict) else None
    if not isinstance(claims, list):
        return set()
    column_to_property = property_column_lookup(mapping_config)
    names: set[str] = set()
    for item in claims:
        if not isinstance(item, dict):
            continue
        column = str(item.get("column") or item.get("source_column") or "").strip()
        prop = column_to_property.get(column)
        if not prop:
            continue
        try:
            namespace = normalize_namespace_name(str(item.get("namespace") or ""))
        except InvalidIdentityNamespaceError:
            continue
        if namespace == prop:
            names.add(namespace)
    return names


def register_mapping_claim_namespaces(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    mapping_config: dict[str, Any],
) -> None:
    """Register the property-named claim namespaces of a mapping being approved.

    Mirrors what a resolution contract does for its declared properties, so a
    mapping can declare a new identifier without a separate admin step.
    Concurrent approvals of the same name insert once.
    """
    requested = property_named_claim_namespaces(mapping_config)
    if not requested:
        return
    missing = requested - registered_namespace_names(session, tenant_id=tenant_id)
    if not missing:
        return
    entity_type = str(mapping_config.get("entity_type") or "").strip().lower()
    now = utcnow()
    for name in sorted(missing):
        session.execute(
            pg_insert(IdentityNamespace)
            .values(
                id=new_uuid(),
                tenant_id=tenant_id,
                name=name,
                display_name=name.replace("_", " ").title(),
                description=f"Identifier sourced from the {entity_type}.{name} property.",
                value_kind="string",
                active=True,
                metadata_json={
                    "source": "tabular_mapping",
                    "entity_type": entity_type,
                    "property": name,
                },
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(constraint="uq_identity_namespaces_tenant_name")
        )
