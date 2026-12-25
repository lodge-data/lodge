"""Source-defined unresolved endpoint projection for tabular relationships."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    generated_entity_projection_column_values,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _direct_target_identity,
    _json_safe,
)
from backend.modules.ontology.tabular_mapping.foreign_targets import TARGET_PROJECT_KEY
from backend.modules.ontology.tabular_mapping.materialization.entities import (
    upsert_tabular_entity,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContribution,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entities import (
    ExistingEntityCache,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    PendingTabularEntityLineage,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

UNRESOLVED_TARGET_POLICY_KEY = "unresolved_target_policy"
UNRESOLVED_TARGET_MODE_SCOPED_ENTITY = "scoped_entity"


def unresolved_target_entity_types(relationships: list[dict[str, Any]]) -> set[str]:
    entity_types: set[str] = set()
    for relationship in relationships:
        policy = _scoped_policy(relationship)
        if policy is None:
            continue
        entity_type = str(policy.get("entity_type") or relationship.get("target_entity_type") or "")
        if entity_type:
            entity_types.add(entity_type)
    return entity_types


def unresolved_target_row_key(
    *,
    row: dict[str, Any],
    datatable_id: uuid.UUID,
    relationship: dict[str, Any],
) -> str | None:
    """Return the scoped fallback key only when this row can create/reuse it."""

    policy = _scoped_policy(relationship)
    if policy is None or not _target_identity_missing(_direct_target_identity(relationship, row)):
        return None
    identity = _policy_identity(row=row, policy=policy)
    if identity is None or not _policy_name(row=row, policy=policy, identity=identity):
        return None
    entity_type = str(policy.get("entity_type") or relationship.get("target_entity_type") or "")
    if not entity_type:
        return None
    return _unresolved_target_row_key(
        datatable_id=datatable_id,
        relationship=relationship,
        policy=policy,
        identity=identity,
    )


def resolve_unresolved_relationship_target(
    session: Session,
    *,
    row: dict[str, Any],
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run_id: uuid.UUID,
    relationship: dict[str, Any],
    target_identity: dict[str, Any],
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    lineage_emitter: Any,
    projection_envelope: ProjectionEnvelope,
    existing: dict[str, ExistingContribution],
    existing_entities_by_id: ExistingEntityCache,
    result: MaterializedRows,
) -> tuple[Entity, bool] | None:
    policy = _scoped_policy(relationship)
    if policy is None or not _target_identity_missing(target_identity):
        return None
    identity = _policy_identity(row=row, policy=policy)
    if identity is None:
        return None
    name = _policy_name(row=row, policy=policy, identity=identity)
    if not name:
        return None
    entity_type = str(policy.get("entity_type") or relationship.get("target_entity_type") or "")
    if not entity_type:
        return None
    fallback_row_key = _unresolved_target_row_key(
        datatable_id=datatable.id,
        relationship=relationship,
        policy=policy,
        identity=identity,
    )
    result.seen_entity_keys.add(fallback_row_key)
    properties = _policy_properties(row=row, policy=policy)
    properties["_tabular"] = {
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "row_key": fallback_row_key,
        "identity": identity,
        "source_transaction_id": str(datatable.live_transaction_id)
        if datatable.live_transaction_id
        else None,
        "unresolved_target": True,
        "relationship_type": relationship.get("relationship_type"),
    }
    prior = existing.get(fallback_row_key)
    validation_stub = MappingValidation(
        entity_type=entity_type,
        identity_columns=[],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
    )
    entity, created = upsert_tabular_entity(
        session,
        mapping=mapping,
        datatable=datatable,
        validation=validation_stub,
        tenant_id=tenant_id,
        prior=prior,
        existing_entities_by_id=existing_entities_by_id,
        canonical_name=name,
        properties=properties,
        projection_envelope=projection_envelope,
    )
    existing[fallback_row_key] = EntityTabularContribution(
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        project_branch_id=projection_envelope.project_branch_id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        materialization_run_id=run_id,
        entity_id=entity.id,
        source_transaction_id=datatable.live_transaction_id,
        row_key=fallback_row_key,
        source_columns={column: _json_safe(row.get(column)) for column in identity},
        identity_values=identity,
    )
    existing_entities_by_id.pin(entity)
    contribution = EntityTabularContribution(
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        project_branch_id=projection_envelope.project_branch_id,
        datatable_id=datatable.id,
        mapping_id=mapping.id,
        materialization_run_id=run_id,
        entity_id=entity.id,
        source_transaction_id=datatable.live_transaction_id,
        row_key=fallback_row_key,
        source_columns=_policy_source_columns(row=row, policy=policy, identity=identity),
        identity_values=identity,
        **generated_entity_projection_column_values(
            projection_envelope,
            properties=sorted([*properties.keys(), "canonical_name"]),
        ),
    )
    result.pending_tabular_contributions.append(contribution)
    result.entity_count += 1
    if created:
        result.pending_new_entities.append(entity)
        result.pending_entity_lineage.append(
            PendingTabularEntityLineage(
                datatable_id=datatable.id,
                entity_id=entity.id,
                row_key=fallback_row_key,
                identities=identity,
                mapping_id=mapping.id,
                materialization_run_id=run_id,
                entity_type=entity_type,
                tenant_id=tenant_id,
                actor_id=actor_id,
                emitter=lineage_emitter,
            )
        )
    return entity, created


def _scoped_policy(relationship: dict[str, Any]) -> dict[str, Any] | None:
    # A target in another project is never created here: the placeholder would be
    # a new entity in a project this run does not write. The target stays unresolved.
    if relationship.get(TARGET_PROJECT_KEY):
        return None
    policy = relationship.get(UNRESOLVED_TARGET_POLICY_KEY)
    if not isinstance(policy, dict):
        return None
    if str(policy.get("mode") or "") != UNRESOLVED_TARGET_MODE_SCOPED_ENTITY:
        return None
    return policy


def _target_identity_missing(target_identity: dict[str, Any]) -> bool:
    return any(value in (None, "") for value in target_identity.values())


def _policy_identity(row: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any] | None:
    raw_columns = policy.get("identity_columns")
    if not isinstance(raw_columns, list) or not all(
        isinstance(column, str) for column in raw_columns
    ):
        return None
    identity = {column: _json_safe(row.get(column)) for column in raw_columns}
    if any(value in (None, "") for value in identity.values()):
        return None
    return identity


def _policy_name(
    *,
    row: dict[str, Any],
    policy: dict[str, Any],
    identity: dict[str, Any],
) -> str | None:
    name_column = policy.get("name_column")
    if isinstance(name_column, str):
        value = row.get(name_column)
        if value not in (None, ""):
            return str(value)
    return " / ".join(str(value) for value in identity.values() if value not in (None, ""))


def _policy_properties(row: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for item in policy.get("property_mappings") or []:
        if not isinstance(item, dict):
            continue
        prop = str(item.get("property") or "").strip()
        column = item.get("column")
        if not prop or not isinstance(column, str):
            continue
        value = row.get(column)
        if value not in (None, ""):
            properties[prop] = _json_safe(value)
    return properties


def _policy_source_columns(
    *,
    row: dict[str, Any],
    policy: dict[str, Any],
    identity: dict[str, Any],
) -> dict[str, Any]:
    columns = set(identity)
    name_column = policy.get("name_column")
    if isinstance(name_column, str):
        columns.add(name_column)
    for item in policy.get("property_mappings") or []:
        if isinstance(item, dict) and isinstance(item.get("column"), str):
            columns.add(str(item["column"]))
    return {column: _json_safe(row.get(column)) for column in sorted(columns)}


def _unresolved_target_row_key(
    *,
    datatable_id: uuid.UUID,
    relationship: dict[str, Any],
    policy: dict[str, Any],
    identity: dict[str, Any],
) -> str:
    scoped_identity = {
        "_unresolved_target": str(
            policy.get("key")
            or relationship.get("relationship_type")
            or relationship.get("target_entity_type")
            or "target"
        ),
        **identity,
    }
    return _row_key(datatable_id, scoped_identity)
