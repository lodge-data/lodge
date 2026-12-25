from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from backend.modules.ontology.identity_resolution.revisions.revision_components import (
    _canonical_entity_id,
    _EntityCanonicalRank,
)

pytestmark = pytest.mark.unit


def test_more_specific_rigid_type_wins_canonical_survivorship() -> None:
    organization_id = uuid.uuid4()
    parish_id = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    ranks = {
        organization_id: _EntityCanonicalRank(
            type_depth=0,
            mention_count=100,
            source_document_count=100,
            created_at=created_at,
            entity_id=organization_id,
            entity_type="organization",
        ),
        parish_id: _EntityCanonicalRank(
            type_depth=1,
            mention_count=1,
            source_document_count=1,
            created_at=created_at,
            entity_id=parish_id,
            entity_type="parish",
        ),
    }

    assert (
        _canonical_entity_id(
            [organization_id, parish_id],
            ranks_by_entity_id=ranks,
        )
        == parish_id
    )


def test_relationship_contract_breaks_equal_depth_type_tie() -> None:
    food_facility_id = uuid.uuid4()
    warehouse_id = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    ranks = {
        food_facility_id: _EntityCanonicalRank(
            type_depth=2,
            mention_count=1,
            source_document_count=0,
            created_at=created_at,
            entity_id=food_facility_id,
            entity_type="food_facility",
        ),
        warehouse_id: _EntityCanonicalRank(
            type_depth=2,
            mention_count=10,
            source_document_count=0,
            created_at=created_at,
            entity_id=warehouse_id,
            entity_type="warehouse",
        ),
    }

    assert (
        _canonical_entity_id(
            [food_facility_id, warehouse_id],
            ranks_by_entity_id=ranks,
            relationship_requirements_by_entity_id={
                food_facility_id: {"food_facility": 1},
            },
            parent_by_type={
                "facility": None,
                "food_facility": "facility",
                "warehouse": "facility",
            },
        )
        == food_facility_id
    )
