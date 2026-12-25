"""A row that attaches to another writer's record: what its blank cells do."""

from __future__ import annotations

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.tabular_mapping.materialization.entities import (
    contribute_attached_properties,
)


def _entity(properties: dict) -> Entity:
    return Entity(canonical_name="Parcel 1", entity_type="parcel", properties=properties)


def test_a_blank_cell_adds_no_empty_key() -> None:
    entity = _entity({"acres": 4.2})

    contribute_attached_properties(
        entity, properties={"plat_tract": None, "zoning": "A-1"}, reserved=frozenset()
    )

    assert entity.properties == {"acres": 4.2, "zoning": "A-1"}


def test_a_blank_cell_clears_a_value_the_record_holds() -> None:
    entity = _entity({"acres": 4.2, "zoning": "A-1"})

    contribute_attached_properties(entity, properties={"zoning": None}, reserved=frozenset())

    assert entity.properties == {"acres": 4.2, "zoning": None}


def test_a_null_an_earlier_run_left_is_dropped() -> None:
    entity = _entity({"acres": 4.2, "plat_tract": None})

    contribute_attached_properties(entity, properties={"plat_tract": None}, reserved=frozenset())

    assert entity.properties == {"acres": 4.2}


def test_the_owners_keys_stay_the_owners() -> None:
    entity = _entity({"acres": None})

    contribute_attached_properties(
        entity, properties={"acres": None}, reserved=frozenset({"acres"})
    )

    assert entity.properties == {"acres": None}
