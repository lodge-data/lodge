"""Cancellation boundaries for bulk typed-property indexing."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.service import (
    sync_property_values_for_entity_ids,
    sync_property_values_for_new_entity_ids,
)

pytestmark = pytest.mark.integration


def _bulk_entities(
    db_session: Session, project: Project, *, count: int, properties: dict[str, str]
) -> list[Entity]:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=f"Chunked facility {number}",
            properties=properties,
        )
        for number in range(count)
    ]
    db_session.add_all(entities)
    db_session.commit()
    return entities


def _cancel_after(limit: int, checkpoints: list[tuple[int, int]]) -> Callable[[int, int], None]:
    def callback(processed: int, total: int) -> None:
        checkpoints.append((processed, total))
        if processed == limit:
            raise RuntimeError(f"cancel after {limit}")

    return callback


@pytest.mark.parametrize(
    ("new_only", "count", "expected_chunk", "definition"),
    [
        (False, 501, 500, {"name": "label", "value_type": "string"}),
        (
            True,
            5_001,
            5_000,
            {
                "name": "tier",
                "value_type": "enum",
                "enum_values": ["gold"],
                "value_aliases": {"Gold": "gold"},
            },
        ),
    ],
)
def test_bulk_sync_can_cancel_between_real_chunks(
    db_session: Session,
    project: Project,
    new_only: bool,
    count: int,
    expected_chunk: int,
    definition: dict,
) -> None:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            **definition,
        )
    )
    entities = _bulk_entities(
        db_session,
        project,
        count=count,
        properties={definition["name"]: "Gold" if new_only else "value"},
    )
    checkpoints: list[tuple[int, int]] = []
    sync = (
        sync_property_values_for_new_entity_ids if new_only else sync_property_values_for_entity_ids
    )

    with pytest.raises(RuntimeError, match=f"after {expected_chunk}"):
        sync(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_ids=[entity.id for entity in entities],
            chunk_callback=_cancel_after(expected_chunk, checkpoints),
        )

    assert checkpoints == [(0, count), (expected_chunk, count)]
    assert (
        db_session.scalar(select(text("count(*)")).select_from(OntologyPropertyValue))
        == expected_chunk
    )
