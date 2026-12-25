"""Fast value builders for tabular ontology property provenance."""

from __future__ import annotations

import uuid
from functools import lru_cache
from typing import Any

from backend.core.io.postgres_copy import PreserializedJson, dump_json_cell
from backend.core.ontology.provenance.properties import (
    STATUS_ACTIVE,
    TARGET_ENTITY_PROPERTY,
    TARGET_RELATIONSHIP_PROPERTY,
    value_fingerprint,
    value_type,
)
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    projection_audit_values,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _json_safe,
)
from backend.modules.ontology.tabular_mapping.materialization.canonical_name_provenance import (
    canonical_name_source_columns,
)
from backend.modules.ontology.tabular_mapping.materialization.row_values import (
    mapped_property_value,
)

EntityOutputLocatorCache = dict[str, PreserializedJson]


def preserialize_provenance_json(payload: Any) -> PreserializedJson:
    """Serialize once what the COPY writer would otherwise serialize per row.

    Uses the COPY writer's own ``dump_json_cell`` on the ``_json_safe``d
    payload, so swapping a dict for its preserialized form changes nothing in
    the stored value. Idempotent: an already-preserialized payload passes
    through unchanged.
    """

    if type(payload) is PreserializedJson:
        return payload
    return PreserializedJson(dump_json_cell(_json_safe(payload)))


@lru_cache(maxsize=8192)
def _preserialized_source_columns(columns: tuple[str, ...]) -> PreserializedJson:
    """Column lists come from the mapping's tiny fixed vocabulary; a run fans
    each one out across thousands of provenance rows."""

    return PreserializedJson(dump_json_cell(list(columns)))


def datatable_row_source_locator(*, row_key: str) -> dict[str, Any]:
    """Build the compact DataTable row locator used with typed provenance columns."""

    validated = validate_asset_locator(
        AssetKind.DATATABLE,
        {"row_key": row_key},
        role="source_locator",
    )
    if validated is None:
        raise ValueError("DataTable property provenance row locator must not be empty")
    return validated


def tabular_entity_property_provenance_values(
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    contribution: EntityTabularContribution,
    entity: Entity,
    validation: MappingValidation,
    row: dict[str, Any],
    row_key: str,
    identities: dict[str, Any],
    canonical_name: str,
    tenant_id: uuid.UUID | None,
    emitter: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    output_locator_cache: EntityOutputLocatorCache,
) -> list[dict[str, Any]]:
    entries: list[tuple[str, Any, list[str]]] = []
    name_columns = canonical_name_source_columns(validation, row)
    entries.append(("canonical_name", canonical_name, name_columns))
    for column, value in identities.items():
        entries.append((f"_identity.{column}", value, [column]))
    for item in validation.property_mappings:
        raw_value = row.get(item["column"])
        if raw_value in (None, ""):
            continue
        entries.append(
            (item["property"], mapped_property_value(raw_value, item), [item["column"]])
        )

    audit_values = projection_audit_values(projection_envelope)
    # Serialized ONCE per source row (or once per run for the emitter), then
    # shared by reference across the property fanout — the COPY writer passes
    # PreserializedJson through instead of re-dumping it per provenance row.
    safe_identity = preserialize_provenance_json(dict(identities or {}))
    safe_emitter = preserialize_provenance_json(emitter or {})
    source_locator = preserialize_provenance_json(datatable_row_source_locator(row_key=row_key))
    now = utcnow()
    return [
        _base_property_provenance_values(
            now=now,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            target_kind=TARGET_ENTITY_PROPERTY,
            entity_id=entity.id,
            relationship_id=None,
            property_name=property_name,
            value=value,
            source_id=datatable.id,
            source_locator=source_locator,
            output_locator=_entity_output_locator(property_name, output_locator_cache),
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_tabular_contribution_id=contribution.id,
            source_transaction_id=datatable.live_transaction_id,
            source_columns=_preserialized_source_columns(tuple(str(column) for column in columns)),
            identity_values=safe_identity,
            emitter=safe_emitter,
            confidence=projection_envelope.confidence,
            projection_audit=audit_values,
        )
        for property_name, value, columns in entries
    ]


def tabular_relationship_property_provenance_values(
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    contribution: EntityTabularContribution,
    relationship: EntityRelationship,
    source_entity_id: uuid.UUID,
    relationship_type: str,
    source_columns: list[str],
    row_key: str,
    identities: dict[str, Any],
    tenant_id: uuid.UUID | None,
    emitter: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
) -> dict[str, Any]:
    audit_values = projection_audit_values(projection_envelope)
    return _base_property_provenance_values(
        now=utcnow(),
        tenant_id=tenant_id,
        project_id=mapping.project_id,
        target_kind=TARGET_RELATIONSHIP_PROPERTY,
        entity_id=source_entity_id,
        relationship_id=relationship.id,
        property_name="relationship_type",
        value=relationship_type,
        source_id=datatable.id,
        source_locator=preserialize_provenance_json(datatable_row_source_locator(row_key=row_key)),
        output_locator=validate_asset_locator(
            AssetKind.ENTITY,
            {
                "relationship_id": str(relationship.id),
                "relationship_property": "relationship_type",
            },
            role="output_locator",
        ),
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_tabular_contribution_id=contribution.id,
        source_transaction_id=datatable.live_transaction_id,
        source_columns=_preserialized_source_columns(
            tuple(str(column) for column in source_columns)
        ),
        identity_values=preserialize_provenance_json(dict(identities or {})),
        emitter=preserialize_provenance_json(emitter or {}),
        confidence=projection_envelope.confidence,
        projection_audit=audit_values,
    )


def _base_property_provenance_values(
    *,
    now: Any,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    target_kind: str,
    entity_id: uuid.UUID,
    relationship_id: uuid.UUID | None,
    property_name: str,
    value: Any,
    source_id: uuid.UUID,
    source_locator: dict[str, Any] | PreserializedJson | None,
    output_locator: dict[str, Any] | PreserializedJson | None,
    mapping_id: uuid.UUID,
    materialization_run_id: uuid.UUID,
    entity_tabular_contribution_id: uuid.UUID,
    source_transaction_id: uuid.UUID | None,
    source_columns: list[str] | PreserializedJson,
    identity_values: dict[str, Any] | PreserializedJson,
    emitter: dict[str, Any] | PreserializedJson,
    confidence: float | None,
    projection_audit: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4(),
        "created_at": now,
        "updated_at": now,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "target_kind": target_kind,
        "entity_id": entity_id,
        "relationship_id": relationship_id,
        "property_name": property_name,
        "value_fingerprint": value_fingerprint(value),
        "value_type": value_type(value),
        "source_kind": AssetKind.DATATABLE.value,
        "source_id": source_id,
        "source_locator": source_locator,
        "output_locator": output_locator,
        "mapping_id": mapping_id,
        "materialization_run_id": materialization_run_id,
        "entity_tabular_contribution_id": entity_tabular_contribution_id,
        "entity_document_contribution_id": None,
        "source_transaction_id": source_transaction_id,
        "document_id": None,
        "document_chunk_id": None,
        "source_columns": (
            source_columns
            if type(source_columns) is PreserializedJson
            else [str(column) for column in source_columns]
        ),
        "identity_values": identity_values,
        "emitter": emitter,
        "confidence": confidence,
        "status": STATUS_ACTIVE,
        **projection_audit,
    }


def _entity_output_locator(
    property_name: str,
    cache: EntityOutputLocatorCache,
) -> PreserializedJson:
    cached = cache.get(property_name)
    if cached is not None:
        return cached
    locator = validate_asset_locator(
        AssetKind.ENTITY,
        {"property": property_name},
        role="output_locator",
    )
    if locator is None:
        raise ValueError("entity property provenance output locator must not be empty")
    serialized = preserialize_provenance_json(locator)
    cache[property_name] = serialized
    return serialized
