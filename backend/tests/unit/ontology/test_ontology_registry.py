import uuid
from unittest.mock import MagicMock

from backend.core.ontology.registry.core import merge_entity
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.candidates.reranker_rendering import (
    render_entity_for_learned_scorer,
)
from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope


def _envelope(project_id: uuid.UUID) -> ProjectionEnvelope:
    return ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=None,
        source=AssetSelection(asset_kind=AssetKind.DOCUMENT, asset_id=uuid.uuid4()),
        projector_id="test_projector",
        write_scope=f"test:{project_id}",
    )


def _entity(source_documents: list[str] | None = None) -> Entity:
    return Entity(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        entity_type="person",
        canonical_name="Ada Lovelace",
        aliases=["Ada Lovelace"],
        properties={},
        mention_count=3,
        source_documents=source_documents or [],
        context_summary="first context",
    )


def test_merge_entity_does_not_increment_existing_source_document() -> None:
    document_id = str(uuid.uuid4())
    entity = _entity([document_id])

    merge_entity(
        MagicMock(),
        entity,
        "Ada",
        new_context="same document context",
        source_document_id=document_id,
        projection_envelope=_envelope(entity.project_id),
    )

    assert entity.mention_count == 3
    assert entity.source_documents == [document_id]
    assert entity.context_summary == "first context"
    assert "Ada" in entity.aliases


def test_merge_entity_increments_new_source_document_once() -> None:
    first_document_id = str(uuid.uuid4())
    second_document_id = str(uuid.uuid4())
    entity = _entity([first_document_id])

    merge_entity(
        MagicMock(),
        entity,
        "Ada Lovelace",
        new_context="second document context",
        source_document_id=second_document_id,
        projection_envelope=_envelope(entity.project_id),
    )

    assert entity.mention_count == 4
    assert entity.source_documents == sorted([first_document_id, second_document_id])
    assert entity.context_summary == "first context | second document context"


def test_merge_entity_without_source_document_preserves_legacy_counting() -> None:
    entity = _entity()

    merge_entity(
        MagicMock(),
        entity,
        "Ada Lovelace",
        source_document_id="",
        projection_envelope=_envelope(entity.project_id),
    )

    assert entity.mention_count == 4


def test_merge_mention_preserves_temporal_classification_and_identity() -> None:
    entity = _entity()
    entity.properties = {"_tabular": {"mapping_id": "identity"}, "license": "ABC"}
    incoming = {
        "_tabular": {"mapping_id": "observations", "time_series_properties": ["output"]},
        "output": 999,
    }
    for _ in range(2):
        merge_entity(
            MagicMock(),
            entity,
            "Ada",
            new_properties=incoming,
            projection_envelope=_envelope(entity.project_id),
        )
    assert entity.properties["_tabular"] == {
        "mapping_id": "identity",
        "time_series_properties": ["output"],
    }
    assert entity.properties["output"] == 999
    rendered = render_entity_for_learned_scorer(entity, render_version=7)
    assert "ABC" in rendered
    assert "999" not in rendered
    assert incoming["_tabular"]["mapping_id"] == "observations"


def test_merge_entity_preserves_complete_context() -> None:
    entity = _entity()
    incoming = "Complete evidence " * 200
    merge_entity(
        MagicMock(),
        entity,
        "Ada",
        new_context=incoming,
        projection_envelope=_envelope(entity.project_id),
    )
    assert entity.context_summary == "first context | " + incoming
