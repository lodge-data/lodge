from __future__ import annotations

import uuid

from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.modules.ontology.read_models.metadata import shared_metadata
from backend.modules.ontology.read_models.service import relationship_dataframe_row


def test_relationship_metadata_uses_contribution_source_locator_fallback() -> None:
    project_id = uuid.uuid4()
    source_asset_id = uuid.uuid4()
    relationship = EntityRelationship(
        project_id=project_id,
        from_entity_id=uuid.uuid4(),
        to_entity_id=uuid.uuid4(),
        relationship_type="authored",
        source_asset_kind="datatable",
        source_asset_id=source_asset_id,
        source_locator=None,
    )
    contribution = OntologyRelationshipContribution(
        project_id=project_id,
        source_asset_kind="datatable",
        source_asset_id=source_asset_id,
        source_locator={
            "row_key": "row-1",
            "cell": {"column": "author_id", "row_key": "row-1"},
        },
        evidence_locator={"row_key": "row-1"},
        contribution_key="row-1:authored",
        relationship_type="authored",
        relationship_id=relationship.id,
        status="active",
    )

    metadata = shared_metadata(
        relationship,
        evidence_rows=[contribution],
        proposal_rows=[],
    )

    expected_locator = {
        "row_key": "row-1",
        "cell": {"column": "author_id", "row_key": "row-1"},
    }
    assert metadata["source"]["locator"] == expected_locator
    assert metadata["locators"]["source"] == expected_locator
    assert metadata["locators"]["evidence"] == [{"row_key": "row-1"}]


def test_relationship_dataframe_row_uses_read_model_source_locator_fallback() -> None:
    project_id = uuid.uuid4()
    source_asset_id = uuid.uuid4()
    relationship = EntityRelationship(
        project_id=project_id,
        from_entity_id=uuid.uuid4(),
        to_entity_id=uuid.uuid4(),
        relationship_type="authored",
        source_asset_kind="datatable",
        source_asset_id=source_asset_id,
        source_locator=None,
    )
    contribution = OntologyRelationshipContribution(
        project_id=project_id,
        source_asset_kind="datatable",
        source_asset_id=source_asset_id,
        source_locator=None,
        evidence_locator={"row_key": "row-1", "column": "author_id"},
        contribution_key="row-1:authored",
        relationship_type="authored",
        relationship_id=relationship.id,
        status="active",
    )
    rendered = {
        "id": str(relationship.id),
        "from_entity_id": str(relationship.from_entity_id),
        "to_entity_id": str(relationship.to_entity_id),
        "relationship_type": relationship.relationship_type,
        "properties": {},
    }
    metadata = shared_metadata(
        relationship,
        evidence_rows=[contribution],
        proposal_rows=[],
    )

    row = relationship_dataframe_row(
        relationship,
        rendered=rendered,
        metadata=metadata,
    )

    assert metadata["source"]["locator"] == {"row_key": "row-1", "column": "author_id"}
    assert row["source_locator"] == {"row_key": "row-1", "column": "author_id"}
    assert row["evidence_count"] == 1


def test_relationship_dataframe_row_takes_the_interval_from_the_render() -> None:
    from datetime import datetime, timezone

    from backend.modules.ontology.record_rendering import relationship_fields

    relationship = EntityRelationship(
        project_id=uuid.uuid4(),
        from_entity_id=uuid.uuid4(),
        to_entity_id=uuid.uuid4(),
        relationship_type="banks_with",
        properties={"amount": 5},
        valid_from=datetime(2021, 3, 4, tzinfo=timezone.utc),
        valid_to=datetime(2022, 8, 9, tzinfo=timezone.utc),
    )
    rendered = {**relationship_fields(relationship), "properties": {}}
    metadata = shared_metadata(relationship, evidence_rows=[], proposal_rows=[])

    row = relationship_dataframe_row(relationship, rendered=rendered, metadata=metadata)

    # The render is the admitted shape: its interval and its (here withheld)
    # properties are what the kernel row carries, never the raw row's.
    assert row["valid_from"] == datetime(2021, 3, 4, tzinfo=timezone.utc)
    assert row["valid_to"] == datetime(2022, 8, 9, tzinfo=timezone.utc)
    assert row["properties"] == {}
