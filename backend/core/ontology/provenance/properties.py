"""Helpers for ontology property-level provenance."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Iterable

from sqlalchemy import update
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_dml_clause, owner_of_label
from backend.core.ontology.provenance.read import (
    list_entity_property_provenance,
    list_relationship_property_provenance,
    summarize_entity_property_provenance,
)
from backend.core.ontology.provenance.tabular_cleanup import (
    delete_document_property_provenance,
    delete_stale_tabular_property_provenance,
)
from backend.core.ontology.provenance.values import json_safe as _json_safe
from backend.core.ontology.provenance.values import value_fingerprint, value_type
from backend.models.base import utcnow
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.asset_locators import datatable_cell_locator, validate_asset_locator
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.shared import PROFILE_STALE
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    projection_audit_values,
    require_projection_envelope,
)

TARGET_ENTITY_PROPERTY = "entity_property"
TARGET_RELATIONSHIP_PROPERTY = "relationship_property"
STATUS_ACTIVE = "active"
STATUS_STALE = "stale"
STATUS_ARCHIVED = "archived"

_PROPERTY_PROVENANCE_STATUSES = frozenset({STATUS_ACTIVE, STATUS_STALE, STATUS_ARCHIVED})


def datatable_cell_source_locator(
    *,
    row_key: str,
    identity: Mapping[str, Any],
    columns: Iterable[str],
    source_transaction_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Build a locator for the DataTable cells that produced a value."""

    return datatable_cell_locator(
        row_key=row_key,
        identity=identity,
        columns=[str(column) for column in columns if str(column)],
        transaction_id=source_transaction_id,
    )


def document_chunk_source_locator(
    *,
    chunk_id: uuid.UUID | None = None,
) -> dict[str, Any] | None:
    """Build a document locator when extraction evidence includes a chunk."""

    if chunk_id is None:
        return None
    return validate_asset_locator(
        AssetKind.DOCUMENT,
        {"chunk_id": str(chunk_id)},
        role="source_locator",
    )


def record_entity_property_provenance(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
    property_name: str,
    value: Any,
    source_kind: AssetKind,
    source_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_locator: Mapping[str, Any] | None = None,
    mapping_id: uuid.UUID | None = None,
    materialization_run_id: uuid.UUID | None = None,
    entity_tabular_contribution_id: uuid.UUID | None = None,
    entity_document_contribution_id: uuid.UUID | None = None,
    source_transaction_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    document_chunk_id: uuid.UUID | None = None,
    source_columns: Iterable[str] = (),
    identity_values: Mapping[str, Any] | None = None,
    emitter: Mapping[str, Any] | None = None,
    confidence: float | None = None,
    status: str = STATUS_ACTIVE,
    projection_envelope: ProjectionEnvelope | None = None,
    quote: str | None = None,
    quote_verification: Mapping[str, Any] | None = None,
    invalidate_profile: bool = True,
) -> OntologyPropertyProvenance:
    """Record where an entity's property value came from.

    ``invalidate_profile`` is false for a source that confirms a value the
    entity already holds: its profile describes that same value.
    """
    projection_envelope = require_projection_envelope(projection_envelope)
    row = OntologyPropertyProvenance(
        **build_entity_property_provenance_values(
            project_id=project_id,
            entity_id=entity_id,
            property_name=property_name,
            value=value,
            source_kind=source_kind,
            source_id=source_id,
            tenant_id=tenant_id,
            source_locator=source_locator,
            mapping_id=mapping_id,
            materialization_run_id=materialization_run_id,
            entity_tabular_contribution_id=entity_tabular_contribution_id,
            entity_document_contribution_id=entity_document_contribution_id,
            source_transaction_id=source_transaction_id,
            document_id=document_id,
            document_chunk_id=document_chunk_id,
            source_columns=source_columns,
            identity_values=identity_values,
            emitter=emitter,
            confidence=confidence,
            status=status,
            projection_envelope=projection_envelope,
            quote=quote,
            quote_verification=quote_verification,
        )
    )
    session.add(row)
    if invalidate_profile:
        _invalidate_entity_profile(
            session,
            entity_id=entity_id,
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=current_project_branch_id(),
        )
    return row


def record_relationship_property_provenance(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
    relationship_id: uuid.UUID,
    property_name: str,
    value: Any,
    source_kind: AssetKind,
    source_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_locator: Mapping[str, Any] | None = None,
    mapping_id: uuid.UUID | None = None,
    materialization_run_id: uuid.UUID | None = None,
    entity_tabular_contribution_id: uuid.UUID | None = None,
    entity_document_contribution_id: uuid.UUID | None = None,
    source_transaction_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    document_chunk_id: uuid.UUID | None = None,
    source_columns: Iterable[str] = (),
    identity_values: Mapping[str, Any] | None = None,
    emitter: Mapping[str, Any] | None = None,
    confidence: float | None = None,
    status: str = STATUS_ACTIVE,
    projection_envelope: ProjectionEnvelope | None = None,
) -> OntologyPropertyProvenance:
    projection_envelope = require_projection_envelope(projection_envelope)
    row = OntologyPropertyProvenance(
        **build_relationship_property_provenance_values(
            project_id=project_id,
            entity_id=entity_id,
            relationship_id=relationship_id,
            property_name=property_name,
            value=value,
            source_kind=source_kind,
            source_id=source_id,
            tenant_id=tenant_id,
            source_locator=source_locator,
            mapping_id=mapping_id,
            materialization_run_id=materialization_run_id,
            entity_tabular_contribution_id=entity_tabular_contribution_id,
            entity_document_contribution_id=entity_document_contribution_id,
            source_transaction_id=source_transaction_id,
            document_id=document_id,
            document_chunk_id=document_chunk_id,
            source_columns=source_columns,
            identity_values=identity_values,
            emitter=emitter,
            confidence=confidence,
            status=status,
            projection_envelope=projection_envelope,
        )
    )
    session.add(row)
    return row


def build_entity_property_provenance_values(
    *,
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
    property_name: str,
    value: Any,
    source_kind: AssetKind,
    source_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_locator: Mapping[str, Any] | None = None,
    mapping_id: uuid.UUID | None = None,
    materialization_run_id: uuid.UUID | None = None,
    entity_tabular_contribution_id: uuid.UUID | None = None,
    entity_document_contribution_id: uuid.UUID | None = None,
    source_transaction_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    document_chunk_id: uuid.UUID | None = None,
    source_columns: Iterable[str] = (),
    identity_values: Mapping[str, Any] | None = None,
    emitter: Mapping[str, Any] | None = None,
    confidence: float | None = None,
    status: str = STATUS_ACTIVE,
    projection_envelope: ProjectionEnvelope | None = None,
    quote: str | None = None,
    quote_verification: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Column values for one entity property provenance row.

    ``quote`` and ``quote_verification`` come together, from a value asserted
    with a cited document passage; they are left out of the dict otherwise so
    the bulk COPY path carries no extra columns.
    """

    projection_envelope = require_projection_envelope(projection_envelope)
    _validate_status(status)
    if (quote is None) != (quote_verification is None):
        raise ValueError("quote and quote_verification are recorded together")
    if quote is not None and source_kind != AssetKind.DOCUMENT:
        raise ValueError("only a document source carries a quote")
    now = utcnow()
    quoted = (
        {"quote": quote, "quote_verification": _json_safe(dict(quote_verification or {}))}
        if quote is not None
        else {}
    )
    return {
        **quoted,
        "id": uuid.uuid4(),
        "created_at": now,
        "updated_at": now,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "target_kind": TARGET_ENTITY_PROPERTY,
        "entity_id": entity_id,
        "relationship_id": None,
        "property_name": property_name,
        "value_fingerprint": value_fingerprint(value),
        "value_type": value_type(value),
        "source_kind": source_kind.value,
        "source_id": source_id,
        "source_locator": validate_asset_locator(
            source_kind, source_locator, role="source_locator"
        ),
        "output_locator": validate_asset_locator(
            AssetKind.ENTITY,
            {"property": property_name},
            role="output_locator",
        ),
        "mapping_id": mapping_id,
        "materialization_run_id": materialization_run_id,
        "entity_tabular_contribution_id": entity_tabular_contribution_id,
        "entity_document_contribution_id": entity_document_contribution_id,
        "source_transaction_id": source_transaction_id,
        "document_id": document_id,
        "document_chunk_id": document_chunk_id,
        "source_columns": [str(column) for column in source_columns],
        "identity_values": _json_safe(dict(identity_values or {})),
        "emitter": _json_safe(dict(emitter or {})),
        "confidence": confidence if confidence is not None else projection_envelope.confidence,
        "status": status,
        **projection_audit_values(projection_envelope),
    }


def build_relationship_property_provenance_values(
    *,
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
    relationship_id: uuid.UUID,
    property_name: str,
    value: Any,
    source_kind: AssetKind,
    source_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_locator: Mapping[str, Any] | None = None,
    mapping_id: uuid.UUID | None = None,
    materialization_run_id: uuid.UUID | None = None,
    entity_tabular_contribution_id: uuid.UUID | None = None,
    entity_document_contribution_id: uuid.UUID | None = None,
    source_transaction_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    document_chunk_id: uuid.UUID | None = None,
    source_columns: Iterable[str] = (),
    identity_values: Mapping[str, Any] | None = None,
    emitter: Mapping[str, Any] | None = None,
    confidence: float | None = None,
    status: str = STATUS_ACTIVE,
    projection_envelope: ProjectionEnvelope | None = None,
) -> dict[str, Any]:
    projection_envelope = require_projection_envelope(projection_envelope)
    _validate_status(status)
    now = utcnow()
    return {
        "id": uuid.uuid4(),
        "created_at": now,
        "updated_at": now,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "target_kind": TARGET_RELATIONSHIP_PROPERTY,
        "entity_id": entity_id,
        "relationship_id": relationship_id,
        "property_name": property_name,
        "value_fingerprint": value_fingerprint(value),
        "value_type": value_type(value),
        "source_kind": source_kind.value,
        "source_id": source_id,
        "source_locator": validate_asset_locator(
            source_kind, source_locator, role="source_locator"
        ),
        "output_locator": validate_asset_locator(
            AssetKind.ENTITY,
            {
                "relationship_id": str(relationship_id),
                "relationship_property": property_name,
            },
            role="output_locator",
        ),
        "mapping_id": mapping_id,
        "materialization_run_id": materialization_run_id,
        "entity_tabular_contribution_id": entity_tabular_contribution_id,
        "entity_document_contribution_id": entity_document_contribution_id,
        "source_transaction_id": source_transaction_id,
        "document_id": document_id,
        "document_chunk_id": document_chunk_id,
        "source_columns": [str(column) for column in source_columns],
        "identity_values": _json_safe(dict(identity_values or {})),
        "emitter": _json_safe(dict(emitter or {})),
        "confidence": confidence if confidence is not None else projection_envelope.confidence,
        "status": status,
        **projection_audit_values(projection_envelope),
    }


#: Columns holding JSON documents, which COPY must receive as serialized text.
_PROVENANCE_JSON_COLUMNS = (
    "source_locator",
    "output_locator",
    "source_columns",
    "identity_values",
    "emitter",
)


def insert_property_provenance_values(
    session: Session,
    values: list[dict[str, Any]],
    *,
    chunk_size: int = 1000,
) -> None:
    """Bulk insert pre-validated property provenance dictionaries via COPY.

    This is the single hottest write in a materialization run: one row per
    entity per property, so a 475k-row mapping with 17 properties emits ~8
    million of them, and production spent hours in ``writing_property_provenance``.

    The cost was not Postgres. Profiling a 400-row x 20-property run showed
    272,000 SQLAlchemy bind parameters constructed and ~2s inside the
    statement compiler against ~1.2s of query execution -- an executemany of
    dicts pays compilation per row. COPY streams the same rows as text with
    no bind parameters, so per-row Python cost collapses and the insert
    becomes bandwidth-bound instead of compiler-bound.

    A plain INSERT (no upsert), so the rows go straight to the table with no
    staging step. Column list is derived from the batch rather than hardcoded
    because the projection-audit tail is conditional; a key that is not a real
    column raises in the helper rather than being silently dropped.
    """
    from backend.core.io.postgres_copy import copy_insert_mapping_rows

    if not values:
        return
    scope = current_project_branch_id()
    # The previous per-chunk `{**value, ...}` copy plus per-chunk key
    # scan cost a dict copy and a full key walk per row — measurable seconds
    # per million provenance rows. The rows are builder-private throwaway
    # dicts, so stamping in place is safe; the union over all rows keeps the
    # conditional projection-audit tail correct.
    column_union: set[str] = set()
    for value in values:
        value["project_branch_id"] = scope
        column_union.update(value.keys())
    column_names = sorted(column_union)
    json_columns = [c for c in _PROVENANCE_JSON_COLUMNS if c in column_union]
    for start in range(0, len(values), chunk_size):
        chunk = values[start : start + chunk_size]
        if not chunk:
            continue
        copy_insert_mapping_rows(
            session,
            table_name=OntologyPropertyProvenance.__tablename__,
            column_names=column_names,
            rows=chunk,
            json_columns=json_columns,
        )
    scopes: dict[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None], set[uuid.UUID]] = {}
    for value in values:
        entity_id = value.get("entity_id")
        project_id = value.get("project_id")
        if entity_id is None or project_id is None:
            continue
        scopes.setdefault(
            (project_id, value.get("tenant_id"), value.get("project_branch_id")), set()
        ).add(entity_id)
    for (project_id, tenant_id, project_branch_id), entity_ids in scopes.items():
        session.execute(
            update(EntityProfile)
            .where(
                col(EntityProfile.entity_id).in_(entity_ids),
                col(EntityProfile.tenant_id).is_not_distinct_from(tenant_id),
                col(EntityProfile.project_id) == project_id,
                owned_by_dml_clause(
                    EntityProfile,
                    owner_of_label(project_branch_id, table="entity_profiles", session=session),
                    session,
                ),
                col(EntityProfile.freshness_status).is_distinct_from(PROFILE_STALE),
            )
            .values(freshness_status=PROFILE_STALE)
        )


def _invalidate_entity_profile(
    session: Session,
    *,
    entity_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Invalidate one cached summary when its evidence set changes."""

    session.execute(
        update(EntityProfile)
        .where(
            col(EntityProfile.entity_id) == entity_id,
            col(EntityProfile.tenant_id).is_not_distinct_from(tenant_id),
            col(EntityProfile.project_id) == project_id,
            owned_by_dml_clause(
                EntityProfile,
                owner_of_label(project_branch_id, table="entity_profiles", session=session),
                session,
            ),
            col(EntityProfile.freshness_status).is_distinct_from(PROFILE_STALE),
        )
        .values(freshness_status=PROFILE_STALE)
    )


def repoint_relationship_property_provenance(
    session: Session,
    *,
    from_relationship_id: uuid.UUID,
    to_relationship_id: uuid.UUID,
) -> None:
    if from_relationship_id == to_relationship_id:
        return
    session.execute(
        update(OntologyPropertyProvenance)
        .where(col(OntologyPropertyProvenance.relationship_id) == from_relationship_id)
        .values(relationship_id=to_relationship_id, updated_at=utcnow())
    )


def _validate_status(status: str) -> None:
    if status not in _PROPERTY_PROVENANCE_STATUSES:
        raise ValueError(
            f"unknown property provenance status {status!r}; "
            f"allowed: {sorted(_PROPERTY_PROVENANCE_STATUSES)}"
        )


__all__ = [
    "STATUS_ACTIVE",
    "STATUS_ARCHIVED",
    "STATUS_STALE",
    "TARGET_ENTITY_PROPERTY",
    "TARGET_RELATIONSHIP_PROPERTY",
    "build_entity_property_provenance_values",
    "build_relationship_property_provenance_values",
    "datatable_cell_source_locator",
    "delete_document_property_provenance",
    "delete_stale_tabular_property_provenance",
    "document_chunk_source_locator",
    "insert_property_provenance_values",
    "list_entity_property_provenance",
    "list_relationship_property_provenance",
    "record_entity_property_provenance",
    "record_relationship_property_provenance",
    "repoint_relationship_property_provenance",
    "summarize_entity_property_provenance",
    "value_fingerprint",
]
