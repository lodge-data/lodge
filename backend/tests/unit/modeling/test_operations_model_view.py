from __future__ import annotations

import uuid

import pytest

from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.operations.model_view import build_operational_model

pytestmark = pytest.mark.unit


def test_build_operational_model_links_actions_objects_and_world_types() -> None:
    project_id = uuid.uuid4()
    campaign = EntityTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="campaign",
        display_name="Campaign",
        stratum=STRATUM_OPERATIONAL,
        operational_config={
            "enabled": True,
            "states": [
                {"name": "draft", "display_name": "Draft", "color": "#2563eb"},
                {"name": "ready", "display_name": "Ready", "terminal": True},
            ],
        },
    )
    person = EntityTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="person",
        display_name="Person",
        stratum=STRATUM_WORLD,
    )
    relationship = RelationshipTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="campaign_contact",
        display_name="Campaign contact",
        from_entity_type="campaign",
        to_entity_type="person",
        cardinality="one_to_many",
    )
    operation = OntologyOperationTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="add_contact",
        display_name="Add contact",
        target_entity_type="campaign",
        effect_schema={
            "version": 1,
            "effects": [
                {"kind": "create_entity", "ref": "contact", "entity_type": "person"},
                {
                    "kind": "create_relationship",
                    "relationship_type": "campaign_contact",
                    "from_ref": "target",
                    "to_ref": "created:contact",
                },
            ],
        },
    )
    world_operation = OntologyOperationTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="approve_person",
        display_name="Approve person",
        target_entity_type="person",
    )

    model = build_operational_model(
        [campaign, person],
        [operation, world_operation],
        [relationship],
    )

    assert [row["name"] for row in model["objects"]] == ["campaign"]
    assert model["objects"][0]["enabled"] is True
    assert model["objects"][0]["states"][0]["color"] == "#2563eb"
    assert [row["name"] for row in model["world_types"]] == ["person"]
    assert [row["name"] for row in model["actions"]] == ["add_contact", "approve_person"]
    assert model["actions"][0]["effects"][0]["target"]["entity_type"] == "person"
    edge_targets = {(edge["kind"], edge["target"]) for edge in model["edges"]}
    assert ("operates_on", "object:campaign") in edge_targets
    assert ("mutates", "world:person") in edge_targets
    assert ("operates_on", "world:person") in edge_targets


def test_build_operational_model_resolves_related_entity_collection() -> None:
    project_id = uuid.uuid4()
    parish = EntityTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="parish",
        display_name="Parish",
        stratum=STRATUM_OPERATIONAL,
        operational_config={"enabled": True, "states": [{"name": "unprofiled"}]},
    )
    person = EntityTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="person",
        display_name="Person",
        stratum=STRATUM_WORLD,
    )
    relationship = RelationshipTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="staff_member_of",
        display_name="Staff member of",
        from_entity_type="person",
        to_entity_type="parish",
        cardinality="many_to_one",
    )
    operation = OntologyOperationTypeDefinition(
        tenant_id=None,
        project_id=project_id,
        name="profile_parish_contacts",
        display_name="Profile parish contacts",
        target_entity_type="parish",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "upsert_related_entities",
                    "parameter": "contacts",
                    "entity_type": "person",
                    "identity_field": "email",
                    "canonical_name_field": "name",
                    "relationship_type": "staff_member_of",
                    "direction": "related_to_target",
                }
            ],
        },
    )

    model = build_operational_model([parish, person], [operation], [relationship])

    effect = model["actions"][0]["effects"][0]
    assert effect["verb"] == "upsert_related_entities"
    assert effect["target"]["entity_type"] == "person"
    assert effect["from_target"]["entity_type"] == "person"
    assert effect["to_target"]["entity_type"] == "parish"
    assert ("mutates", "world:person") in {
        (edge["kind"], edge["target"]) for edge in model["edges"]
    }
