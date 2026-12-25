"""Database-backed reference checks for asset locators."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Optional

from sqlmodel import Session, select

from backend.modules.asset_locators.validation import LocatorValidationError, validate_asset_locator
from backend.modules.assets import AssetKind


def validate_locator_references(
    session: Session,
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    locator: Mapping[str, Any] | None,
    tenant_id: Optional[uuid.UUID],
    role: str = "locator",
) -> dict[str, Any] | None:
    """Validate a locator and, where the locator names sub-asset rows,
    verify those rows still belong to ``asset_id`` and ``tenant_id``.

    This is intentionally partial: row numbers, paragraph ids, and cell
    addresses are snapshot coordinates, so there is no stable row to
    check. UUID-bearing sub-assets such as document chunks and entity relationships are
    checked here before user-authored citations persist.
    """

    normalized = validate_asset_locator(kind, locator, role=role)
    if normalized is None:
        return None

    if kind == AssetKind.DOCUMENT and "chunk_id" in normalized:
        from backend.models.documents.documents import DocumentChunk

        chunk = session.get(DocumentChunk, uuid.UUID(normalized["chunk_id"]))
        if (
            chunk is None
            or chunk.document_id != asset_id
            or not _tenant_matches(chunk.tenant_id, tenant_id)
        ):
            raise LocatorValidationError(f"{role}.chunk_id does not belong to this document")

    if kind == AssetKind.ENTITY and "relationship_id" in normalized:
        from backend.models.knowledge.entities import EntityRelationship

        rel = session.get(EntityRelationship, uuid.UUID(normalized["relationship_id"]))
        if (
            rel is None
            or not _tenant_matches(rel.tenant_id, tenant_id)
            or asset_id not in {rel.from_entity_id, rel.to_entity_id}
        ):
            raise LocatorValidationError(f"{role}.relationship_id does not belong to this entity")

    if kind == AssetKind.NETWORK_WORKSPACE:
        from backend.models.knowledge.entities import Entity
        from backend.models.workspaces.network import NetworkWorkspace
        from backend.models.workspaces.network_entities import NetworkWorkspaceEntity

        workspace = session.get(NetworkWorkspace, asset_id)
        if workspace is None or not _tenant_matches(workspace.tenant_id, tenant_id):
            raise LocatorValidationError(f"{role} does not belong to this network workspace")

        entity_uuid: uuid.UUID | None = None
        entity_id = normalized.get("entity_id")
        if entity_id is not None:
            entity_uuid = uuid.UUID(entity_id)
            entity = session.get(Entity, entity_uuid)
            if (
                entity is None
                or entity.project_id != workspace.project_id
                or not _tenant_matches(entity.tenant_id, tenant_id)
            ):
                raise LocatorValidationError(
                    f"{role}.entity_id does not belong to this network workspace"
                )

        pin_id = normalized.get("pin_id")
        if pin_id is not None:
            pin = session.get(NetworkWorkspaceEntity, uuid.UUID(pin_id))
            if (
                pin is None
                or pin.workspace_id != asset_id
                or not _tenant_matches(pin.tenant_id, tenant_id)
            ):
                raise LocatorValidationError(
                    f"{role}.pin_id does not belong to this network workspace"
                )
            if entity_uuid is not None and pin.entity_id != entity_uuid:
                raise LocatorValidationError(f"{role}.pin_id does not point at {role}.entity_id")

    if kind in {AssetKind.ONTOLOGY_WORKSPACE, AssetKind.ONTOLOGY_STUDIO}:
        # The object/action/relationship reference checks the Operations
        # workspace carried, retargeted at the kind that absorbed it. Only
        # the legacy Operations spellings are checked here; the ontology
        # grammar's own keys were never reference-validated and gaining a
        # check now would reject stored locators for types since renamed.
        from backend.models.knowledge.entity_type_definitions import (
            STRATUM_OPERATIONAL,
            EntityTypeDefinition,
        )
        from backend.models.knowledge.ontology_operations import (
            OntologyOperationTypeDefinition,
        )
        from backend.models.knowledge.relationship_type_definitions import (
            RelationshipTypeDefinition,
        )
        from backend.models.projects.projects import Project
        from backend.models.workspaces.ontology import OntologyWorkspace

        ontology_workspace: Project | OntologyWorkspace | None = (
            session.get(Project, asset_id)
            if kind == AssetKind.ONTOLOGY_STUDIO
            else session.get(OntologyWorkspace, asset_id)
        )
        if ontology_workspace is None or not _tenant_matches(
            ontology_workspace.tenant_id,
            tenant_id,
        ):
            raise LocatorValidationError(f"{role} does not belong to this ontology workspace")

        project_id = (
            ontology_workspace.id
            if isinstance(ontology_workspace, Project)
            else ontology_workspace.project_id
        )

        operation_type = None
        action_definition = None
        relationship_definition = None

        operation_type_id = normalized.get("operation_type_id")
        if operation_type_id is not None:
            operation_type = session.get(
                OntologyOperationTypeDefinition,
                uuid.UUID(operation_type_id),
            )
            if (
                operation_type is None
                or operation_type.project_id != project_id
                or not _tenant_matches(operation_type.tenant_id, tenant_id)
            ):
                raise LocatorValidationError(
                    f"{role}.operation_type_id does not belong to this ontology workspace"
                )

        object_type = normalized.get("object_type")
        if object_type is not None:
            object_definition = session.scalar(
                select(EntityTypeDefinition).where(
                    EntityTypeDefinition.project_id == project_id,
                    EntityTypeDefinition.name == object_type,
                    EntityTypeDefinition.stratum == STRATUM_OPERATIONAL,
                )
            )
            if object_definition is None or not _tenant_matches(
                object_definition.tenant_id,
                tenant_id,
            ):
                raise LocatorValidationError(
                    f"{role}.object_type does not belong to this ontology workspace"
                )

        action_type = normalized.get("action_type")
        if action_type is not None:
            action_definition = session.scalar(
                select(OntologyOperationTypeDefinition).where(
                    OntologyOperationTypeDefinition.project_id == project_id,
                    OntologyOperationTypeDefinition.name == action_type,
                )
            )
            if action_definition is None or not _tenant_matches(
                action_definition.tenant_id,
                tenant_id,
            ):
                raise LocatorValidationError(
                    f"{role}.action_type does not belong to this ontology workspace"
                )

        relationship_type = normalized.get("relationship_type")
        if relationship_type is not None:
            relationship_definition = session.scalar(
                select(RelationshipTypeDefinition).where(
                    RelationshipTypeDefinition.project_id == project_id,
                    RelationshipTypeDefinition.name == relationship_type,
                )
            )
            if relationship_definition is None or not _tenant_matches(
                relationship_definition.tenant_id,
                tenant_id,
            ):
                raise LocatorValidationError(
                    f"{role}.relationship_type does not belong to this ontology workspace"
                )

        if operation_type is not None and action_type is not None:
            if operation_type.name != action_type:
                raise LocatorValidationError(f"{role}.operation_type_id does not match action_type")

        action_target = None
        if operation_type is not None:
            action_target = operation_type.target_entity_type
        elif action_definition is not None:
            action_target = action_definition.target_entity_type
        if object_type is not None and action_target is not None and action_target != object_type:
            raise LocatorValidationError(f"{role}.action_type does not target object_type")

        if object_type is not None and relationship_definition is not None:
            relationship_endpoints = {
                relationship_definition.from_entity_type,
                relationship_definition.to_entity_type,
            }
            if object_type not in relationship_endpoints:
                raise LocatorValidationError(
                    f"{role}.relationship_type does not include object_type"
                )

    return normalized


def _tenant_matches(
    row_tenant_id: Optional[uuid.UUID],
    expected_tenant_id: Optional[uuid.UUID],
) -> bool:
    return row_tenant_id == expected_tenant_id


__all__ = ["validate_locator_references"]
