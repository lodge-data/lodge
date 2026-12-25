"""Value-buffer helpers for high-volume tabular relationship projection."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeVar, cast

from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_mapping_rows, copy_insert_values
from backend.models.base import utcnow
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.projection.contract import (
    ProjectionContractError,
    ProjectionEnvelope,
    generated_entity_projection_column_values,
    require_projection_envelope,
)
from backend.modules.ontology.relationship_contributions.service import (
    RelationshipContributionEdgeRef,
    relationship_contribution_values,
    relationship_source_locator,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_rows,
)

_INSERT_CHUNK_SIZE = 20_000
_T = TypeVar("_T")
_CONTRIBUTION_COLUMN_NAMES = tuple(
    column.name for column in cast(Any, EntityTabularContribution).__table__.columns
)

_RELATIONSHIP_INSERT_COLUMNS = (
    "id",
    "created_at",
    "updated_at",
    "tenant_id",
    "project_id",
    "project_branch_id",
    "from_entity_id",
    "to_entity_id",
    "relationship_type",
    "properties",
    # Must stay in sync with append_relationship_insert_value's dict keys:
    # a key missing here is silently dropped by COPY.
    "valid_from",
    "valid_to",
    "source_chunk_id",
    "projection_run_id",
    "source_asset_kind",
    "source_asset_id",
    "source_materialization_id",
    "source_locator",
    "output_locator",
    "projector_id",
    "write_scope",
    "confidence",
    "review_status",
)

_RELATIONSHIP_CONTRIBUTION_INSERT_COLUMNS = (
    "id",
    "created_at",
    "updated_at",
    "tenant_id",
    "project_id",
    "project_branch_id",
    "source_asset_kind",
    "source_asset_id",
    "source_locator",
    "source_materialization_id",
    "contribution_key",
    "relationship_type",
    "relationship_properties",
    "evidence_locator",
    "evidence_summary",
    "from_entity_id",
    "to_entity_id",
    "relationship_id",
    "status",
    "polarity",
    "projection_run_id",
    "output_locator",
    "projector_id",
    "write_scope",
    "confidence",
    "review_status",
)

_RELATIONSHIP_JSON_COLUMNS = frozenset({"properties", "source_locator", "output_locator"})
_RELATIONSHIP_CONTRIBUTION_JSON_COLUMNS = frozenset(
    {
        "source_locator",
        "relationship_properties",
        "evidence_locator",
        "output_locator",
    }
)


@dataclass(slots=True)
class PendingTabularRelationship:
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str
    properties: dict[str, Any]
    projection_values: dict[str, Any]
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    # The dict already appended to pending_new_relationship_values for this
    # edge. A later row in the same batch that WIDENS the valid window
    # mutates the dataclass; without this back-reference the widened bounds
    # never reach the row actually inserted.
    insert_value: dict[str, Any] | None = None
    # Set once a drain has written insert_value: from then on the dataclass
    # is a stale copy of a stored row, and a later batch's widen must go to
    # the database through the ORM row instead.
    persisted: bool = False

    def sync_interval_to_insert_value(self) -> None:
        if self.insert_value is not None:
            self.insert_value["valid_from"] = self.valid_from
            self.insert_value["valid_to"] = self.valid_to


TabularRelationshipRef = EntityRelationship | PendingTabularRelationship


def pending_tabular_relationship(
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_type: str,
    properties: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    source_locator: Mapping[str, Any] | None = None,
    source_locator_validated: bool = False,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    relationship_id: uuid.UUID | None = None,
) -> PendingTabularRelationship:
    relationship_id = relationship_id or uuid.uuid4()
    now = utcnow()
    projection_values = generated_entity_projection_column_values(
        projection_envelope,
        relationship_id=relationship_id,
    )
    if source_locator is not None:
        projection_values["source_locator"] = relationship_source_locator(
            projection_envelope=projection_envelope,
            source_locator=source_locator,
            source_locator_validated=source_locator_validated,
        )
    projection_values["output_locator"] = None
    return PendingTabularRelationship(
        id=relationship_id,
        created_at=now,
        updated_at=now,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=projection_envelope.project_branch_id,
        from_entity_id=from_entity_id,
        to_entity_id=to_entity_id,
        relationship_type=relationship_type,
        properties=properties,
        projection_values=projection_values,
        valid_from=valid_from,
        valid_to=valid_to,
    )


def append_relationship_insert_value(
    pending_values: list[dict[str, Any]],
    edge: PendingTabularRelationship,
) -> None:
    edge.insert_value = {
        "id": edge.id,
        "created_at": edge.created_at,
        "updated_at": edge.updated_at,
        "tenant_id": edge.tenant_id,
        "project_id": edge.project_id,
        "project_branch_id": edge.project_branch_id,
        "from_entity_id": edge.from_entity_id,
        "to_entity_id": edge.to_entity_id,
        "relationship_type": edge.relationship_type,
        "properties": edge.properties,
        "valid_from": edge.valid_from,
        "valid_to": edge.valid_to,
        **edge.projection_values,
    }
    pending_values.append(edge.insert_value)


def persist_relationship_insert_values(
    session: Session,
    *,
    relationships: list[dict[str, Any]],
) -> int:
    if not relationships:
        return 0
    if session.get_bind().dialect.name == "postgresql":
        for chunk in _chunks(relationships, _INSERT_CHUNK_SIZE):
            with materialization_input_rows(session, "relationship", chunk):
                copy_insert_mapping_rows(
                    session,
                    table_name="entity_relationships",
                    column_names=_RELATIONSHIP_INSERT_COLUMNS,
                    rows=chunk,
                    json_columns=_RELATIONSHIP_JSON_COLUMNS,
                )
    else:
        table = cast(Any, EntityRelationship).__table__
        for chunk in _chunks(relationships, _INSERT_CHUNK_SIZE):
            with materialization_input_rows(session, "relationship", chunk):
                copy_insert_values(session, table=table, values=chunk)
    _record_relationship_branch_changes(session, relationships)
    return len(relationships)


def _record_relationship_branch_changes(
    session: Session,
    relationships: list[dict[str, Any]],
) -> None:
    if not relationships or relationships[0].get("project_branch_id") is None:
        return
    from backend.modules.project_branches.created_changes import record_created_branch_changes

    first = relationships[0]
    record_created_branch_changes(
        session,
        project_id=first["project_id"],
        tenant_id=first.get("tenant_id"),
        rows=[
            {
                "resource_kind": "relationship",
                "resource_id": relationship["id"],
                "display_name": str(relationship["relationship_type"]),
                "details": {
                    "from_entity_id": relationship["from_entity_id"],
                    "to_entity_id": relationship["to_entity_id"],
                    "relationship_type": relationship["relationship_type"],
                },
            }
            for relationship in relationships
        ],
    )


def append_relationship_contribution_insert_value(
    *,
    pending_values: list[dict[str, Any]],
    project_id: uuid.UUID,
    relationship: RelationshipContributionEdgeRef,
    contribution_key: str,
    relationship_type: str,
    from_entity_id: uuid.UUID,
    to_entity_id: uuid.UUID,
    relationship_properties: Mapping[str, Any] | None = None,
    source_locator: Mapping[str, Any] | None = None,
    source_locator_validated: bool = False,
    evidence_locator: Mapping[str, Any] | None = None,
    evidence_locator_validated: bool = False,
    evidence_summary: str | None = None,
    projection_envelope: ProjectionEnvelope | None = None,
    existing_contribution_ids_by_key: dict[str, uuid.UUID] | None = None,
) -> uuid.UUID:
    if (
        existing_contribution_ids_by_key is not None
        and contribution_key in existing_contribution_ids_by_key
    ):
        return existing_contribution_ids_by_key[contribution_key]

    envelope = require_projection_envelope(projection_envelope)
    if envelope.project_id != project_id or relationship.project_id != project_id:
        raise ProjectionContractError(
            "relationship contribution project_id must match the projection envelope"
        )
    if relationship.id is None:
        raise ProjectionContractError("relationship must be flushed before contribution write")
    if relationship_type != relationship.relationship_type:
        raise ProjectionContractError("relationship contribution type does not match edge type")
    contribution_key = str(contribution_key or "").strip()
    if not contribution_key:
        raise ProjectionContractError("relationship contribution_key must be nonempty")

    contribution_id = uuid.uuid4()
    now = utcnow()
    pending_values.append(
        {
            "id": contribution_id,
            "created_at": now,
            "updated_at": now,
            **relationship_contribution_values(
                project_id=project_id,
                relationship=relationship,
                contribution_key=contribution_key,
                relationship_type=relationship_type,
                from_entity_id=from_entity_id,
                to_entity_id=to_entity_id,
                relationship_properties=relationship_properties,
                source_locator=source_locator,
                source_locator_validated=source_locator_validated,
                evidence_locator=evidence_locator,
                evidence_locator_validated=evidence_locator_validated,
                evidence_summary=evidence_summary,
                projection_envelope=envelope,
            ),
        }
    )
    if existing_contribution_ids_by_key is not None:
        existing_contribution_ids_by_key[contribution_key] = contribution_id
    return contribution_id


def persist_relationship_contribution_insert_values(
    session: Session,
    values: list[dict[str, Any]],
) -> int:
    if not values:
        return 0
    if session.get_bind().dialect.name == "postgresql":
        for chunk in _chunks(values, _INSERT_CHUNK_SIZE):
            copy_insert_mapping_rows(
                session,
                table_name="ontology_relationship_contributions",
                column_names=_RELATIONSHIP_CONTRIBUTION_INSERT_COLUMNS,
                rows=chunk,
                json_columns=_RELATIONSHIP_CONTRIBUTION_JSON_COLUMNS,
            )
        return len(values)
    table = cast(Any, OntologyRelationshipContribution).__table__
    for chunk in _chunks(values, _INSERT_CHUNK_SIZE):
        copy_insert_values(session, table=table, values=chunk)
    return len(values)


def entity_tabular_relationship_contribution_value(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    mapping_id: uuid.UUID,
    materialization_run_id: uuid.UUID,
    relationship_id: uuid.UUID,
    source_transaction_id: uuid.UUID | None,
    row_key: str,
    relationship_key: str,
    source_columns: dict[str, Any],
    identity_values: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
) -> dict[str, Any]:
    now = utcnow()
    return {
        "id": uuid.uuid4(),
        "created_at": now,
        "updated_at": now,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "project_branch_id": projection_envelope.project_branch_id,
        "datatable_id": datatable_id,
        "mapping_id": mapping_id,
        "materialization_run_id": materialization_run_id,
        "relationship_id": relationship_id,
        "source_transaction_id": source_transaction_id,
        "row_key": row_key,
        "relationship_key": relationship_key,
        "source_columns": source_columns,
        "identity_values": identity_values,
        **generated_entity_projection_column_values(
            projection_envelope,
            relationship_id=relationship_id,
        ),
    }


def entity_tabular_entity_contribution_value(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    mapping_id: uuid.UUID,
    materialization_run_id: uuid.UUID,
    entity_id: uuid.UUID,
    source_transaction_id: uuid.UUID | None,
    row_key: str,
    source_columns: dict[str, Any],
    identity_values: dict[str, Any],
    projection_envelope: ProjectionEnvelope,
    output_properties: Iterable[str],
    contribution_id: uuid.UUID | None = None,
    projection_column_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utcnow()
    return {
        "id": contribution_id or uuid.uuid4(),
        "created_at": now,
        "updated_at": now,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "project_branch_id": projection_envelope.project_branch_id,
        "datatable_id": datatable_id,
        "mapping_id": mapping_id,
        "materialization_run_id": materialization_run_id,
        "entity_id": entity_id,
        "relationship_id": None,
        "source_transaction_id": source_transaction_id,
        "row_key": row_key,
        "relationship_key": None,
        "source_columns": source_columns,
        "identity_values": identity_values,
        "error": None,
        **(
            projection_column_values
            if projection_column_values is not None
            else generated_entity_projection_column_values(
                projection_envelope,
                properties=output_properties,
            )
        ),
    }


def entity_tabular_contribution_value(
    contribution: EntityTabularContribution,
) -> dict[str, Any]:
    state = getattr(contribution, "__dict__", {})
    if all(name in state for name in _CONTRIBUTION_COLUMN_NAMES):
        return {name: state[name] for name in _CONTRIBUTION_COLUMN_NAMES}
    return {
        column.name: getattr(contribution, column.name)
        for column in cast(Any, EntityTabularContribution).__table__.columns
    }


def _chunks(values: Iterable[_T], size: int) -> Iterable[list[_T]]:
    batch: list[_T] = []
    for value in values:
        batch.append(value)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
