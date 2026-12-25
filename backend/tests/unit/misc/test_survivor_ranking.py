"""The survivor ranking is one tuple that both election paths are generated from."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from backend.modules.ontology.identity_resolution.revisions.survivor_ranking import (
    SURVIVOR_RANK_CRITERIA,
    compatible_required_types,
    survivor_precedes_sql,
    survivor_rank_key,
    survivor_rank_row_sql,
)
from backend.modules.ontology.identity_resolution.type_scope import same_or_descendant_type

pytestmark = pytest.mark.unit

_EPOCH = datetime(2024, 1, 1, tzinfo=UTC)
_BASE = {
    "relationship_penalty": 0,
    "type_depth": 0,
    "mention_count": 0,
    "source_document_count": 0,
    "created_at": _EPOCH,
    "entity_id": uuid.UUID(int=5),
}


def _key(**changes: object) -> tuple:
    return survivor_rank_key(**{**_BASE, **changes})


def test_each_criterion_outranks_the_ones_after_it() -> None:
    assert _key(relationship_penalty=0, type_depth=0) < _key(relationship_penalty=1, type_depth=9)
    assert _key(type_depth=2, mention_count=0) < _key(type_depth=1, mention_count=99)
    assert _key(mention_count=3, source_document_count=0) < _key(
        mention_count=2, source_document_count=99
    )
    assert _key(source_document_count=3) < _key(source_document_count=2)
    assert _key(created_at=_EPOCH) < _key(created_at=datetime(2025, 1, 1, tzinfo=UTC))
    assert _key(entity_id=uuid.UUID(int=1)) < _key(entity_id=uuid.UUID(int=2))


def test_sql_row_lists_every_criterion_in_order() -> None:
    columns = {criterion.name: f"x_{criterion.name}" for criterion in SURVIVOR_RANK_CRITERIA}
    row = survivor_rank_row_sql(columns)
    positions = [row.index(f"x_{criterion.name}") for criterion in SURVIVOR_RANK_CRITERIA]
    assert positions == sorted(positions)
    assert "-(x_mention_count)" in row
    assert "-(x_relationship_penalty)" not in row
    assert survivor_precedes_sql(columns, columns).count("<=") == 1


def test_sql_row_refuses_a_missing_criterion() -> None:
    with pytest.raises(ValueError, match="missing columns"):
        survivor_rank_row_sql({"type_depth": "d"})


def test_compatible_types_answer_exactly_as_the_python_check_does() -> None:
    parent_by_type = {
        "organization": None,
        "food_facility": "organization",
        "bakery": "food_facility",
        "place": None,
        "pavilion": "place",
    }
    entity_types = ["Organization", "food_facility", "Bakery", "pavilion", "unlisted"]
    table = compatible_required_types(entity_types, parent_by_type=parent_by_type)
    targets = [*parent_by_type, "unlisted", "never_defined"]
    for entity_type in entity_types:
        for target in targets:
            assert (target in table[entity_type]) == same_or_descendant_type(
                entity_type, target, parent_by_type=parent_by_type
            ), (entity_type, target)
