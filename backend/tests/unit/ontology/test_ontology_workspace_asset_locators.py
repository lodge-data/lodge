from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.asset_locators import (
    LocatorValidationError,
    format_locator_breadcrumb,
    validate_locator_references,
)
from backend.modules.assets import AssetKind

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("kind", [AssetKind.ONTOLOGY_WORKSPACE, AssetKind.ONTOLOGY_STUDIO])
def test_ontology_workspace_locator_formats_and_checks_project_references(
    db_session: Session,
    project: Project,
    kind: AssetKind,
) -> None:
    workspace = OntologyWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Operations",
    )
    object_type = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="campaign",
        display_name="Campaign",
        stratum=STRATUM_OPERATIONAL,
    )
    case_type = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="case",
        display_name="Case",
        stratum=STRATUM_OPERATIONAL,
    )
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="approve_campaign",
        display_name="Approve campaign",
        target_entity_type="campaign",
    )
    second_operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="approve_case",
        display_name="Approve case",
        target_entity_type="case",
    )
    relationship_type = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="campaign_owner",
        display_name="Campaign owner",
        from_entity_type="campaign",
        to_entity_type="owner",
        cardinality="many_to_one",
    )
    second_relationship_type = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="case_owner",
        display_name="Case owner",
        from_entity_type="case",
        to_entity_type="owner",
        cardinality="many_to_one",
    )
    db_session.add_all(
        [
            workspace,
            object_type,
            case_type,
            operation_type,
            second_operation_type,
            relationship_type,
            second_relationship_type,
        ]
    )
    db_session.flush()
    asset_id = project.id if kind == AssetKind.ONTOLOGY_STUDIO else workspace.id

    locator = {
        "surface": "action",
        "object_type": "campaign",
        "relationship_type": "campaign_owner",
        "action_type": "approve_campaign",
        "operation_type_id": str(operation_type.id),
    }

    assert (
        validate_locator_references(
            db_session,
            kind=kind,
            asset_id=asset_id,
            locator=locator,
            tenant_id=workspace.tenant_id,
        )
        == locator
    )
    assert (
        format_locator_breadcrumb(kind, locator)
        == "Ontology > action > object campaign > relationship campaign_owner > "
        "action approve_campaign > "
        f"operation {str(operation_type.id)[:8]}"
    )

    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.flush()
    other_operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        name="other_action",
        display_name="Other action",
        target_entity_type="campaign",
    )
    db_session.add(other_operation_type)
    db_session.flush()

    with pytest.raises(LocatorValidationError, match="operation_type_id does not belong"):
        validate_locator_references(
            db_session,
            kind=kind,
            asset_id=asset_id,
            locator={"operation_type_id": str(other_operation_type.id)},
            tenant_id=workspace.tenant_id,
        )

    with pytest.raises(LocatorValidationError, match="operation_type_id does not match"):
        validate_locator_references(
            db_session,
            kind=kind,
            asset_id=asset_id,
            locator={
                "action_type": second_operation_type.name,
                "operation_type_id": str(operation_type.id),
            },
            tenant_id=workspace.tenant_id,
        )

    with pytest.raises(LocatorValidationError, match="does not target object_type"):
        validate_locator_references(
            db_session,
            kind=kind,
            asset_id=asset_id,
            locator={"object_type": "campaign", "action_type": second_operation_type.name},
            tenant_id=workspace.tenant_id,
        )

    with pytest.raises(LocatorValidationError, match="does not include object_type"):
        validate_locator_references(
            db_session,
            kind=kind,
            asset_id=asset_id,
            locator={"object_type": "campaign", "relationship_type": second_relationship_type.name},
            tenant_id=workspace.tenant_id,
        )

    for missing_id, tenant in ((uuid.uuid4(), project.tenant_id), (asset_id, uuid.uuid4())):
        with pytest.raises(LocatorValidationError, match="does not belong"):
            validate_locator_references(
                db_session,
                kind=kind,
                asset_id=missing_id,
                locator={"surface": "action", "object_type": "campaign"},
                tenant_id=tenant,
            )
