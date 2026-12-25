"""merge_entity accumulates aliases, documents and the mention count as a set.

The row a sequence of mentions produces must not depend on the order they were
processed in, and applying a mention twice must change nothing, because a
rebuild from the contributions reaches the row without that order.
"""

from __future__ import annotations

import itertools
import uuid
from unittest.mock import MagicMock

import pytest

from backend.core.ontology.registry.core import merge_entity
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import AssetSelection, ProjectionEnvelope

pytestmark = pytest.mark.unit

_DOCS = [str(uuid.UUID(int=n)) for n in (1, 2, 3)]
_MENTIONS = [
    ("Acme Corp", _DOCS[0]),
    ("ACME", _DOCS[1]),
    ("Acme Incorporated", _DOCS[1]),
    ("Acme", _DOCS[2]),
]


def _envelope(project_id: uuid.UUID) -> ProjectionEnvelope:
    return ProjectionEnvelope(
        run_id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=None,
        source=AssetSelection(asset_kind=AssetKind.DOCUMENT, asset_id=uuid.uuid4()),
        projector_id="test_projector",
        write_scope="test",
    )


def _entity() -> Entity:
    return Entity(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        entity_type="organization",
        canonical_name="Acme Corp",
        aliases=["Acme Corp"],
        properties={},
        mention_count=1,
        source_documents=[_DOCS[0]],
        context_summary="",
    )


def _apply(order: tuple[tuple[str, str], ...], repeat: int = 1) -> tuple:
    entity = _entity()
    envelope = _envelope(entity.project_id)
    for _ in range(repeat):
        for name, document in order:
            merge_entity(
                MagicMock(),
                entity,
                name,
                source_document_id=document,
                projection_envelope=envelope,
            )
    return tuple(entity.aliases), tuple(entity.source_documents), entity.mention_count


def test_every_processing_order_gives_the_same_row() -> None:
    results = {_apply(order) for order in itertools.permutations(_MENTIONS)}
    assert len(results) == 1
    aliases, documents, count = results.pop()
    assert list(aliases) == sorted(aliases)
    assert set(aliases) == {name for name, _ in _MENTIONS}
    assert list(documents) == sorted(_DOCS)
    assert count == 3


def test_applying_the_mentions_again_changes_nothing() -> None:
    assert _apply(tuple(_MENTIONS), repeat=1) == _apply(tuple(_MENTIONS), repeat=3)
