"""Resolve time-series rows onto existing entities by trusted identifiers."""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy import tuple_
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    _normalize_key,
    normalize_identifier_value,
    normalize_namespace_name,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation, _tenant_filter
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import (
    identifier_namespaces_for_claim_specs,
)
from backend.modules.ontology.tabular_mapping.identifiers.types import (
    TabularIdentifierClaimSpec,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key


class AmbiguousIdentifierTargetError(RuntimeError):
    """An entity-unique identifier does not identify exactly one entity."""


# PostgreSQL recursively plans row-valued ``IN`` expressions. The
# materializer's 10k-row window can therefore exhaust the default 2 MB stack
# before it executes, even though the lookup itself is indexed. Keep the
# source window large for the rest of materialization, but issue bounded
# identifier lookups here.
_CLAIM_LOOKUP_BATCH_SIZE = 1_000


def _claim_key_batches(
    claim_keys: set[tuple[str, str]],
) -> list[list[tuple[str, str]]]:
    keys = list(claim_keys)
    return [
        keys[start : start + _CLAIM_LOOKUP_BATCH_SIZE]
        for start in range(0, len(keys), _CLAIM_LOOKUP_BATCH_SIZE)
    ]


class IdentifierTargetResolver:
    """Bounded resolver for attaching mapped rows to canonical entities."""

    def __init__(
        self,
        session: Session,
        *,
        mapping_config: dict[str, Any],
        specs: list[TabularIdentifierClaimSpec],
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        entity_type: str,
    ) -> None:
        self._session = session
        self._specs = entity_unique_claim_specs(mapping_config, specs)
        self._project_id = project_id
        self._tenant_id = tenant_id
        self._entity_type = entity_type

    @property
    def enabled(self) -> bool:
        return bool(self._specs)

    def resolve(
        self,
        rows: list[dict[str, Any]],
        *,
        datatable_id: uuid.UUID,
        validation: MappingValidation,
    ) -> dict[str, uuid.UUID]:
        rows_by_key = {
            row_key: row
            for row in rows
            if (
                row_key := _safe_row_key(
                    datatable_id=datatable_id,
                    validation=validation,
                    row=row,
                )
            )
            is not None
        }
        return existing_identifier_targets(
            self._session,
            rows_by_key=rows_by_key,
            specs=self._specs,
            project_id=self._project_id,
            tenant_id=self._tenant_id,
            entity_type=self._entity_type,
        )


def prepare(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
) -> tuple[
    list[TabularIdentifierClaimSpec], dict[str, IdentityNamespace], IdentifierTargetResolver
]:
    """Compile claim writers and the pre-create canonical target resolver together."""

    config = dict(mapping.mapping_config or {})
    specs = compile_tabular_identifier_claim_specs(config)
    namespaces = identifier_namespaces_for_claim_specs(session, tenant_id=tenant_id, specs=specs)
    resolver = IdentifierTargetResolver(
        session,
        mapping_config=config,
        specs=specs,
        project_id=mapping.project_id,
        tenant_id=tenant_id,
        entity_type=validation.entity_type,
    )
    return specs, namespaces, resolver


def entity_unique_claim_specs(
    mapping_config: dict[str, Any],
    specs: list[TabularIdentifierClaimSpec],
) -> list[TabularIdentifierClaimSpec]:
    """Return explicit claims declared safe for cross-source entity reuse."""

    resolution = mapping_config.get("identity_resolution")
    if not isinstance(resolution, dict):
        return []
    unique_keys: set[tuple[str, str]] = set()
    for item in resolution.get("identifier_claims") or []:
        if not isinstance(item, dict) or _normalize_key(str(item.get("role") or "")) != (
            "entity_unique"
        ):
            continue
        namespace = str(item.get("namespace") or "").strip()
        column = str(item.get("column") or item.get("source_column") or "").strip()
        if namespace and column:
            unique_keys.add((normalize_namespace_name(namespace), column))
    return [spec for spec in specs if (spec.namespace_name, spec.column) in unique_keys]


#: A claim that still identifies its entity: not revoked, and validated.
LIVE_CLAIM = (
    col(EntityIdentifierClaim.revoked_at).is_(None),
    col(EntityIdentifierClaim.validation_status) == "valid",
)


def claim_holders(
    session: Session,
    *,
    claim_keys: set[tuple[str, str]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> dict[tuple[str, str], set[uuid.UUID]]:
    """The entities holding each ``(namespace, normalized value)`` as a valid, unrevoked claim.

    Bounded batches keep PostgreSQL's row-valued ``IN`` planning shallow; each
    batch is one indexed lookup on (tenant, project, namespace, value).
    """

    claimed_by_key: dict[tuple[str, str], set[uuid.UUID]] = defaultdict(set)
    for claim_key_batch in _claim_key_batches(claim_keys):
        stmt = (
            select(
                EntityIdentifierClaim.namespace_name,
                EntityIdentifierClaim.normalized_value,
                EntityIdentifierClaim.entity_id,
            )
            .where(col(EntityIdentifierClaim.project_id) == project_id)
            .where(col(EntityIdentifierClaim.entity_type_name) == entity_type)
            .where(*LIVE_CLAIM)
            .where(col(EntityIdentifierClaim.entity_id).is_not(None))
            .where(
                tuple_(
                    col(EntityIdentifierClaim.namespace_name),
                    col(EntityIdentifierClaim.normalized_value),
                ).in_(claim_key_batch)
            )
        )
        stmt = _tenant_filter(stmt, EntityIdentifierClaim, tenant_id)
        for namespace, value, entity_id in session.execute(stmt):
            if entity_id is not None:
                claimed_by_key[(str(namespace), str(value))].add(entity_id)
    return claimed_by_key


def live_survivors_by_claim(
    session: Session,
    *,
    claimed_by_key: dict[tuple[str, str], set[uuid.UUID]],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> dict[tuple[str, str], set[uuid.UUID]]:
    """Each claim key's claimed entities, as the live entities that answer for them.

    A merged-away claimant counts as its survivor. A claimant that is archived
    for any other reason, or whose survivor is, does not count.
    """

    claimed_ids = {entity_id for ids in claimed_by_key.values() for entity_id in ids}
    if not claimed_ids:
        return {}
    survivor_of = survivor_ids(session, project_id=project_id, entity_ids=claimed_ids)
    live: set[uuid.UUID] = set()
    survivors = sorted(set(survivor_of.values()), key=str)
    for start in range(0, len(survivors), _CLAIM_LOOKUP_BATCH_SIZE):
        stmt = (
            select(Entity.id)
            .where(col(Entity.id).in_(survivors[start : start + _CLAIM_LOOKUP_BATCH_SIZE]))
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.entity_type) == entity_type)
            .where(col(Entity.archived_at).is_(None))
        )
        live.update(session.exec(_tenant_filter(stmt, Entity, tenant_id)).all())
    by_claim: dict[tuple[str, str], set[uuid.UUID]] = {}
    for key, ids in claimed_by_key.items():
        answering = {survivor_of[entity_id] for entity_id in ids} & live
        if answering:
            by_claim[key] = answering
    return by_claim


def existing_identifier_targets(
    session: Session,
    *,
    rows_by_key: dict[str, dict[str, Any]],
    specs: list[TabularIdentifierClaimSpec],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
) -> dict[str, uuid.UUID]:
    """Return unambiguous existing entity ids for one bounded source window.

    A row is reusable only when every matching unique identifier points to the
    same active entity. A claim held by an entity that was merged away counts
    for its survivor: the merge kept the claim on the member, and the member's
    identifiers still name the merged entity. Missing identifiers leave the
    row on the normal create path; conflicting or duplicated claims fail
    closed and also create no implicit merge.
    """

    if not rows_by_key or not specs:
        return {}
    claim_keys_by_row: dict[str, set[tuple[str, str]]] = {}
    all_claim_keys: set[tuple[str, str]] = set()
    for row_key, row in rows_by_key.items():
        keys: set[tuple[str, str]] = set()
        for spec in specs:
            raw_value = row.get(spec.column)
            if raw_value in (None, ""):
                continue
            try:
                normalized = normalize_identifier_value(spec.namespace_name, raw_value)
            except InvalidIdentityNamespaceError:
                # Claim writers store no claim for a value the namespace
                # rejects, so it can name no existing record either.
                continue
            if normalized:
                keys.add((spec.namespace_name, normalized))
        if keys:
            claim_keys_by_row[row_key] = keys
            all_claim_keys.update(keys)
    if not all_claim_keys:
        return {}

    claimed_by_key = claim_holders(
        session,
        claim_keys=all_claim_keys,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
    )
    entities_by_claim = live_survivors_by_claim(
        session,
        claimed_by_key=claimed_by_key,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
    )

    targets: dict[str, uuid.UUID] = {}
    for row_key, keys in claim_keys_by_row.items():
        matched_sets = [entities_by_claim[key] for key in keys if entities_by_claim.get(key)]
        if not matched_sets:
            continue
        if any(len(entity_ids) != 1 for entity_ids in matched_sets):
            raise AmbiguousIdentifierTargetError(
                "A source row's entity-unique identifiers match multiple entities."
            )
        matched_ids = {next(iter(entity_ids)) for entity_ids in matched_sets}
        if len(matched_ids) != 1:
            raise AmbiguousIdentifierTargetError(
                "A source row's entity-unique identifiers disagree."
            )
        targets[row_key] = matched_ids.pop()
    return targets


__all__ = [
    "AmbiguousIdentifierTargetError",
    "IdentifierTargetResolver",
    "claim_holders",
    "entity_unique_claim_specs",
    "existing_identifier_targets",
    "live_survivors_by_claim",
    "prepare",
]
