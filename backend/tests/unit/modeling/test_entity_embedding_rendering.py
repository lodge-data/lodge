from __future__ import annotations

from uuid import uuid4

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.identity_resolution.candidates.embedding_inputs import (
    render_entity_input,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_refresh import (
    EMBEDDING_PROPERTY_VALUE_CHAR_LIMIT,
    render_entity_for_embedding,
)


def test_render_excludes_corpus_sized_scalar_properties_without_mutating_entity() -> None:
    corpus_value = "certified product, " * 300
    entity = Entity(
        project_id=uuid4(),
        entity_type="organization",
        canonical_name="Linden Aromatherapy, Inc.",
        properties={
            "city": "Fairfield",
            "certified_products": corpus_value,
            "active": True,
        },
    )

    rendered = render_entity_for_embedding(entity)

    assert len(corpus_value) > EMBEDDING_PROPERTY_VALUE_CHAR_LIMIT
    assert "city=Fairfield" in rendered
    assert "certified_products" not in rendered
    assert "active=True" in rendered
    assert entity.properties["certified_products"] == corpus_value


def test_source_property_names_are_exactly_the_fields_in_the_unchanged_projection():
    properties = {
        "visible": "Complete scalar value",
        "boolean": True,
        "count": 0,
        "nested": {"secret": "Not rendered"},
        "missing": None,
        "__internal": "Not rendered",
        "large": "x" * (EMBEDDING_PROPERTY_VALUE_CHAR_LIMIT + 1),
    }
    rendered, names = render_entity_input(
        canonical_name="Whole name",
        entity_type="organization",
        aliases=["Z alias", "A alias"],
        properties=properties,
    )
    assert rendered == (
        "Whole name | organization | A alias, Z alias | "
        "boolean=True; count=0; visible=Complete scalar value"
    )
    assert names == ["boolean", "count", "visible"]
    assert len(properties["large"]) == EMBEDDING_PROPERTY_VALUE_CHAR_LIMIT + 1
    assert properties["nested"] == {"secret": "Not rendered"}
