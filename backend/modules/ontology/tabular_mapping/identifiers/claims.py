"""Source-defined identifier claims for tabular ontology mappings."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.provenance.properties import datatable_cell_source_locator
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    SOURCE_IDENTITY_CONFIG_KEY,
    is_row_or_fact_entity_type,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
    _normalize_key,
    normalize_identifier_value,
    normalize_namespace_name,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import (
    _EntityEndpointRef,
    is_synthetic_identity_column,
)
from backend.modules.ontology.tabular_mapping.identifiers.checks import (
    mapping_has_missing_source_defined_claims,
)
from backend.modules.ontology.tabular_mapping.identifiers.cleanup import (
    revoke_superseded_source_defined_identifier_claims,
)
from backend.modules.ontology.tabular_mapping.identifiers.namespaces import (
    identifier_namespaces_for_claim_specs,
)
from backend.modules.ontology.tabular_mapping.identifiers.types import (
    TabularIdentifierClaimSpec,
)


def compile_tabular_identifier_claim_specs(
    mapping_config: dict[str, Any],
) -> list[TabularIdentifierClaimSpec]:
    definition = mapping_config.get(SOURCE_IDENTITY_CONFIG_KEY)
    if definition is None:
        return _inferred_identifier_claim_specs(mapping_config)
    if not isinstance(definition, dict):
        raise InvalidResolutionContractError("identity_resolution must be an object")
    if definition.get("enabled") is False:
        return []
    raw_claims = definition.get("identifier_claims") or []
    if not isinstance(raw_claims, list):
        raise InvalidResolutionContractError("identity_resolution.identifier_claims must be a list")

    allowed_columns = _allowed_claim_columns(mapping_config)
    specs: list[TabularIdentifierClaimSpec] = []
    for index, item in enumerate(raw_claims):
        if not isinstance(item, dict):
            raise InvalidResolutionContractError(
                f"identity_resolution.identifier_claims[{index}] must be an object"
            )
        column = str(item.get("column") or item.get("source_column") or "").strip()
        if not column:
            continue
        if column not in allowed_columns:
            raise InvalidResolutionContractError(
                f"identity_resolution.identifier_claims[{index}].column {column!r} "
                "is not mapped by this source definition"
            )
        confidence = _confidence(item.get("confidence", 1.0), index=index)
        specs.append(
            TabularIdentifierClaimSpec(
                namespace_name=normalize_namespace_name(str(item.get("namespace") or "")),
                column=column,
                confidence=confidence,
            )
        )
    return specs


def _inferred_identifier_claim_specs(
    mapping_config: dict[str, Any],
) -> list[TabularIdentifierClaimSpec]:
    entity_type = _normalize_key(str(mapping_config.get("entity_type") or ""))
    if not entity_type:
        return []
    if is_row_or_fact_entity_type(entity_type):
        return []
    specs: list[TabularIdentifierClaimSpec] = []
    for column in mapping_config.get("identity_columns") or []:
        if not isinstance(column, str) or not column.strip():
            continue
        stripped = column.strip()
        if is_synthetic_identity_column(stripped):
            continue
        try:
            namespace = normalize_namespace_name(column)
        except InvalidIdentityNamespaceError:
            continue
        specs.append(
            TabularIdentifierClaimSpec(
                namespace_name=namespace,
                column=stripped,
                confidence=1.0,
                inferred=True,
            )
        )
    return specs


def _resolvable_specs(
    specs: list[TabularIdentifierClaimSpec],
    namespaces: dict[str, IdentityNamespace],
) -> list[TabularIdentifierClaimSpec]:
    """Return specs whose namespace resolved; inferred unknowns are skipped."""
    return [spec for spec in specs if spec.namespace_name in namespaces]


def add_source_defined_identifier_claims_for_row(
    session: Session,
    *,
    specs: list[TabularIdentifierClaimSpec],
    namespaces: dict[str, IdentityNamespace],
    row: dict[str, Any],
    entity: Entity | _EntityEndpointRef,
    contribution: EntityTabularContribution | dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    pending_values: list[dict[str, Any]] | None = None,
) -> int:
    if isinstance(contribution, dict):
        contribution_id = contribution["id"]
        contribution_mapping_id = contribution["mapping_id"]
        contribution_row_key = contribution["row_key"]
        contribution_identity_values = contribution["identity_values"]
        contribution_source_transaction_id = contribution["source_transaction_id"]
    else:
        contribution_id = contribution.id
        contribution_mapping_id = contribution.mapping_id
        contribution_row_key = contribution.row_key
        contribution_identity_values = contribution.identity_values
        contribution_source_transaction_id = contribution.source_transaction_id
    inserted = 0
    # Namespace resolution is run-constant. Avoid allocating a filtered list
    # for every source row; unknown inferred namespaces still retain their
    # historical skip behavior.
    for spec in specs:
        namespace = namespaces.get(spec.namespace_name)
        if namespace is None:
            continue
        for raw_value in _claim_values(row.get(spec.column)):
            try:
                normalized_value = normalize_identifier_value(spec.namespace_name, raw_value)
            except InvalidIdentityNamespaceError:
                continue
            value = _source_defined_claim_value(
                tenant_id=projection_envelope.tenant_id,
                project_id=projection_envelope.project_id,
                project_branch_id=projection_envelope.project_branch_id,
                entity_id=entity.id,
                entity_type_name=_normalize_key(entity.entity_type or ""),
                namespace_id=namespace.id,
                namespace_name=spec.namespace_name,
                raw_value=str(raw_value),
                normalized_value=normalized_value,
                source_asset_kind=projection_envelope.source.asset_kind.value,
                source_asset_id=projection_envelope.source.asset_id,
                source_locator=datatable_cell_source_locator(
                    row_key=contribution_row_key,
                    identity=contribution_identity_values,
                    columns=[spec.column],
                    source_transaction_id=contribution_source_transaction_id,
                ),
                source_materialization_id=projection_envelope.source.materialization_id,
                entity_tabular_contribution_id=contribution_id,
                projection_run_id=projection_envelope.run_id,
                confidence=spec.confidence,
                metadata_json={
                    "source": "tabular_mapping.identity_resolution",
                    "mapping_id": str(contribution_mapping_id),
                    "tabular_contribution_id": str(contribution_id),
                    "source_column": spec.column,
                },
            )
            if pending_values is None:
                session.add(EntityIdentifierClaim(**value))
            else:
                pending_values.append(value)
            inserted += 1
    return inserted


def _source_defined_claim_value(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    entity_id: uuid.UUID | None,
    entity_type_name: str,
    namespace_id: uuid.UUID,
    namespace_name: str,
    raw_value: str,
    normalized_value: str,
    source_asset_kind: str | None,
    source_asset_id: uuid.UUID | None,
    source_locator: dict[str, Any] | None,
    source_materialization_id: uuid.UUID | None,
    entity_tabular_contribution_id: uuid.UUID | None,
    projection_run_id: uuid.UUID | None,
    confidence: float,
    metadata_json: dict[str, Any],
) -> dict[str, Any]:
    timestamp = utcnow()
    return {
        "id": uuid.uuid4(),
        "created_at": timestamp,
        "updated_at": timestamp,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "project_branch_id": project_branch_id,
        "entity_id": entity_id,
        "entity_type_name": entity_type_name,
        "namespace_id": namespace_id,
        "namespace_name": namespace_name,
        "raw_value": raw_value,
        "normalized_value": normalized_value,
        "source_asset_kind": source_asset_kind,
        "source_asset_id": source_asset_id,
        "source_locator": source_locator,
        "source_materialization_id": source_materialization_id,
        "entity_tabular_contribution_id": entity_tabular_contribution_id,
        "projection_run_id": projection_run_id,
        "confidence": confidence,
        "validation_status": "valid",
        "metadata_json": metadata_json,
    }


def backfill_source_defined_identifier_claims_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
) -> int:
    mappings = active_claim_writing_mappings(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
    )
    if not mappings:
        return 0
    existing: set[ClaimKey] | None = None
    inserted_claim_ids: list[uuid.UUID] = []
    inserted = 0
    pending_flush = 0
    for mapping in mappings:
        specs = compile_tabular_identifier_claim_specs(dict(mapping.mapping_config or {}))
        mapping_entity_type = _normalize_key(
            str((mapping.mapping_config or {}).get("entity_type") or "")
        )
        namespaces = identifier_namespaces_for_claim_specs(
            session,
            tenant_id=tenant_id,
            specs=specs,
        )
        if not specs:
            continue
        if not mapping_has_missing_source_defined_claims(
            session,
            tenant_id=tenant_id,
            mapping=mapping,
            entity_type_name=mapping_entity_type,
            specs=specs,
        ):
            continue
        if existing is None:
            existing = _existing_source_defined_claim_keys(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type_name=entity_type_name,
            )
        for contribution in _tabular_entity_contributions(
            session,
            tenant_id=tenant_id,
            mapping_id=mapping.id,
        ):
            inserted += _add_source_defined_claims_for_contribution(
                session,
                specs=specs,
                namespaces=namespaces,
                contribution=contribution,
                entity_type_name=mapping_entity_type,
                existing=existing,
                inserted_claim_ids=inserted_claim_ids,
            )
            pending_flush += 1
            if pending_flush >= 5000:
                session.flush()
                pending_flush = 0
    if pending_flush:
        session.flush()
    revoke_superseded_source_defined_identifier_claims(
        session,
        inserted_claim_ids=inserted_claim_ids,
    )
    return inserted


ClaimKey = tuple[uuid.UUID | None, str, str, str | None]


def _add_source_defined_claims_for_contribution(
    session: Session,
    *,
    specs: list[TabularIdentifierClaimSpec],
    namespaces: dict[str, IdentityNamespace],
    contribution: EntityTabularContribution,
    entity_type_name: str,
    existing: set[ClaimKey],
    inserted_claim_ids: list[uuid.UUID],
) -> int:
    inserted = 0
    row_values = {
        **(contribution.identity_values or {}),
        **(contribution.source_columns or {}),
    }
    for spec in _resolvable_specs(specs, namespaces):
        namespace = namespaces[spec.namespace_name]
        for raw_value in _claim_values(row_values.get(spec.column)):
            try:
                normalized_value = normalize_identifier_value(spec.namespace_name, raw_value)
            except InvalidIdentityNamespaceError:
                continue
            source_key = f"{contribution.id}:{spec.column}"
            key = (contribution.entity_id, spec.namespace_name, normalized_value, source_key)
            if key in existing:
                continue
            claim = EntityIdentifierClaim(
                tenant_id=contribution.tenant_id,
                project_id=contribution.project_id,
                entity_id=contribution.entity_id,
                entity_type_name=entity_type_name,
                namespace_id=namespace.id,
                namespace_name=spec.namespace_name,
                raw_value=str(raw_value),
                normalized_value=normalized_value,
                source_asset_kind=contribution.source_asset_kind,
                source_asset_id=contribution.source_asset_id,
                source_locator=datatable_cell_source_locator(
                    row_key=contribution.row_key,
                    identity=contribution.identity_values,
                    columns=[spec.column],
                    source_transaction_id=contribution.source_transaction_id,
                ),
                source_materialization_id=contribution.source_materialization_id,
                entity_tabular_contribution_id=contribution.id,
                projection_run_id=contribution.projection_run_id,
                confidence=spec.confidence,
                validation_status="valid",
                metadata_json={
                    "source": "tabular_mapping.identity_resolution.backfill",
                    "mapping_id": str(contribution.mapping_id),
                    "tabular_contribution_id": str(contribution.id),
                    "source_column": spec.column,
                },
            )
            session.add(claim)
            inserted_claim_ids.append(claim.id)
            existing.add(key)
            inserted += 1
    return inserted


def active_claim_writing_mappings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
) -> list[TabularOntologyMapping]:
    """Active mappings of the project (and type) whose rows write identifier claims."""

    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project_id)
        .where(col(TabularOntologyMapping.status) == "active")
    )
    if entity_type_name is not None:
        stmt = stmt.where(
            TabularOntologyMapping.mapping_config["entity_type"].astext
            == _normalize_key(entity_type_name)
        )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)
    return [
        mapping
        for mapping in session.exec(stmt).all()
        if compile_tabular_identifier_claim_specs(dict(mapping.mapping_config or {}))
    ]


def _tabular_entity_contributions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    mapping_id: uuid.UUID,
) -> Iterable[EntityTabularContribution]:
    stmt = (
        select(EntityTabularContribution)
        .where(col(EntityTabularContribution.mapping_id) == mapping_id)
        .where(col(EntityTabularContribution.entity_id).is_not(None))
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityTabularContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTabularContribution.tenant_id) == tenant_id)
    return session.exec(stmt)


def _existing_source_defined_claim_keys(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None,
) -> set[ClaimKey]:
    stmt = select(EntityIdentifierClaim).where(
        col(EntityIdentifierClaim.project_id) == project_id,
        col(EntityIdentifierClaim.revoked_at).is_(None),
    )
    if entity_type_name is not None:
        stmt = stmt.where(
            col(EntityIdentifierClaim.entity_type_name) == _normalize_key(entity_type_name)
        )
    if tenant_id is None:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == tenant_id)
    keys: set[ClaimKey] = set()
    for claim in session.exec(stmt):
        metadata = dict(claim.metadata_json or {})
        source_key = None
        tabular_contribution_id = claim.entity_tabular_contribution_id or metadata.get(
            "tabular_contribution_id"
        )
        if tabular_contribution_id and metadata.get("source_column"):
            source_key = f"{tabular_contribution_id}:{metadata['source_column']}"
        keys.add((claim.entity_id, claim.namespace_name, claim.normalized_value, source_key))
    return keys


def _allowed_claim_columns(mapping_config: dict[str, Any]) -> set[str]:
    columns = {
        str(column).strip()
        for column in mapping_config.get("identity_columns") or []
        if isinstance(column, str) and column.strip()
    }
    for item in mapping_config.get("property_mappings") or []:
        if isinstance(item, dict) and item.get("column"):
            columns.add(str(item["column"]).strip())
    return columns


def _claim_values(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [item for item in value if item not in (None, "")]
    return [value]


def _confidence(value: Any, *, index: int) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidResolutionContractError(
            f"identity_resolution.identifier_claims[{index}].confidence must be a number"
        ) from exc
    if not 0 <= confidence <= 1:
        raise InvalidResolutionContractError(
            f"identity_resolution.identifier_claims[{index}].confidence must be between 0 and 1"
        )
    return confidence
