"""Bounded column projections for identifier-claim backfills."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any, TypeAlias

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.ontology.entity_ledger.kinds import LEDGER_KINDS

_SOURCE_ROW_FETCH_SIZE = 1000

ClaimBaseKey: TypeAlias = tuple[uuid.UUID | None, str, str]
ClaimFullKey: TypeAlias = tuple[uuid.UUID | None, str, str, uuid.UUID | None]
EntityClaimSourceRow: TypeAlias = tuple[
    uuid.UUID,
    str,
    dict[str, Any],
    str | None,
    uuid.UUID | None,
    dict[str, Any] | None,
    uuid.UUID | None,
    uuid.UUID | None,
]
ContributionClaimSourceRow: TypeAlias = tuple[
    uuid.UUID | None,
    str,
    dict[str, Any],
    str,
    uuid.UUID,
    dict[str, Any] | None,
    uuid.UUID | None,
    uuid.UUID | None,
    uuid.UUID,
]


def iter_entity_claim_sources(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
) -> Iterator[EntityClaimSourceRow]:
    """Stream only entity columns used to derive identifier claims."""

    statement = select(  # type: ignore[call-overload,misc]
        Entity.id,
        Entity.entity_type,
        Entity.properties,
        Entity.source_asset_kind,
        Entity.source_asset_id,
        Entity.source_locator,
        Entity.source_materialization_id,
        Entity.projection_run_id,
    ).where(
        col(Entity.project_id) == project_id,
        col(Entity.archived_at).is_(None),
    )
    if entity_type_name is not None:
        statement = statement.where(col(Entity.entity_type) == entity_type_name)
    if tenant_id is None:
        statement = statement.where(col(Entity.tenant_id).is_(None))
    else:
        statement = statement.where(col(Entity.tenant_id) == tenant_id)
    yield from session.exec(statement.execution_options(yield_per=_SOURCE_ROW_FETCH_SIZE))


def iter_contribution_claim_sources(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
) -> Iterator[ContributionClaimSourceRow]:
    """Stream only contribution columns used to derive identifier claims."""

    statement = select(  # type: ignore[call-overload,misc]
        OntologyEntityContribution.canonical_entity_id,
        OntologyEntityContribution.entity_type,
        OntologyEntityContribution.entity_properties,
        OntologyEntityContribution.source_asset_kind,
        OntologyEntityContribution.source_asset_id,
        OntologyEntityContribution.source_locator,
        OntologyEntityContribution.source_materialization_id,
        OntologyEntityContribution.projection_run_id,
        OntologyEntityContribution.id,
    ).where(
        col(OntologyEntityContribution.project_id) == project_id,
        # Ledgered edits are not source rows and carry no identifier claims.
        col(OntologyEntityContribution.source_asset_kind).not_in(LEDGER_KINDS),
    )
    if entity_type_name is not None:
        statement = statement.where(col(OntologyEntityContribution.entity_type) == entity_type_name)
    if tenant_id is None:
        statement = statement.where(col(OntologyEntityContribution.tenant_id).is_(None))
    else:
        statement = statement.where(col(OntologyEntityContribution.tenant_id) == tenant_id)
    yield from session.exec(statement.execution_options(yield_per=_SOURCE_ROW_FETCH_SIZE))


def existing_claim_keys(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
) -> tuple[set[ClaimBaseKey], set[ClaimFullKey]]:
    """Load compact deduplication keys without hydrating claim ORM objects."""

    statement = select(
        EntityIdentifierClaim.entity_id,
        EntityIdentifierClaim.namespace_name,
        EntityIdentifierClaim.normalized_value,
        EntityIdentifierClaim.ontology_entity_contribution_id,
    ).where(
        col(EntityIdentifierClaim.project_id) == project_id,
        col(EntityIdentifierClaim.revoked_at).is_(None),
    )
    if entity_type_name is not None:
        statement = statement.where(col(EntityIdentifierClaim.entity_type_name) == entity_type_name)
    if tenant_id is None:
        statement = statement.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        statement = statement.where(col(EntityIdentifierClaim.tenant_id) == tenant_id)

    base_keys: set[ClaimBaseKey] = set()
    full_keys: set[ClaimFullKey] = set()
    rows = session.exec(statement.execution_options(yield_per=_SOURCE_ROW_FETCH_SIZE))
    for entity_id, namespace_name, normalized_value, contribution_id in rows:
        base_key = (entity_id, namespace_name, normalized_value)
        base_keys.add(base_key)
        full_keys.add((*base_key, contribution_id))
    return base_keys, full_keys


__all__ = [
    "ClaimBaseKey",
    "ClaimFullKey",
    "existing_claim_keys",
    "iter_contribution_claim_sources",
    "iter_entity_claim_sources",
]
