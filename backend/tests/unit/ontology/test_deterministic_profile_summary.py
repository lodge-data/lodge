"""The profile summary written without a model names only the record's own details."""

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_profiles.source_loader import empty_profile_sources
from backend.modules.ontology.entity_profiles.summary import deterministic_generated_summary


def _summary(properties: dict) -> str:
    entity = Entity(entity_type="story_character", canonical_name="Maya")
    return deterministic_generated_summary(entity, properties, empty_profile_sources())


def test_lodge_bookkeeping_keys_are_left_out() -> None:
    assert _summary({"_native_shadows": ["occupation"], "age": 34, "occupation": "Pilot"}) == (
        "story character entity. properties: age, occupation"
    )


def test_a_record_with_only_bookkeeping_lists_no_properties() -> None:
    assert _summary({"_native_shadows": []}) == "story character entity"
