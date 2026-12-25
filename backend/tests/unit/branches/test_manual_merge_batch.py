from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.resolution import manual_merge_batch
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)


def _entity(
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    name: str,
    entity_type: str = "person",
) -> Entity:
    return Entity(
        id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
        source_documents=[],
        context_summary=name,
    )


def test_merge_entity_batch_merges_every_duplicate_into_selected_keeper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    keeper = _entity(project_id=project_id, tenant_id=tenant_id, name="Jesus")
    duplicates = [
        _entity(project_id=project_id, tenant_id=tenant_id, name="Jesus")
        for _ in range(2)
    ]
    entities = {entity.id: entity for entity in [keeper, *duplicates]}
    session = MagicMock()
    session.get.side_effect = lambda _model, entity_id: entities.get(entity_id)
    decisions = []

    def record(_session, **kwargs):
        decision = SimpleNamespace(id=uuid.uuid4())
        decisions.append((decision, kwargs["duplicate_entity"].id))
        return decision

    accepted = []

    def accept(_session, **kwargs):
        accepted_keeper = keeper.model_copy()
        accepted_keeper.id = uuid.uuid4()
        result = SimpleNamespace(
            decision=SimpleNamespace(id=kwargs["decision_id"]),
            retired_entity_id=decisions[-1][1],
            keeper=accepted_keeper,
        )
        accepted.append((kwargs, result))
        return result

    monkeypatch.setattr(manual_merge_batch, "record_manual_merge_decision", record)
    monkeypatch.setattr(manual_merge_batch, "accept_decision", accept)
    applied = MagicMock()
    monkeypatch.setattr(manual_merge_batch, "apply_accepted_decisions", applied)

    result = manual_merge_batch.merge_entity_batch(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        keeper_entity_id=keeper.id,
        duplicate_entity_ids=[entity.id for entity in duplicates],
        actor_id=uuid.uuid4(),
        canonical_name="Jesus Christ",
        note="same person",
    )

    assert result.keeper is accepted[-1][1].keeper
    assert len(result.merges) == 2
    assert [call[0]["keeper_entity_id"] for call in accepted] == [
        keeper.id,
        accepted[0][1].keeper.id,
    ]
    assert [call[0]["canonical_name"] for call in accepted] == [
        "Jesus Christ",
        "Jesus Christ",
    ]
    # Every accepted decision lands in one revision, so the batch merges
    # together or not at all.
    applied.assert_called_once()
    assert applied.call_args.kwargs["decision_ids"] == [
        decision.id for decision, _duplicate_id in decisions
    ]


def test_merge_entity_batch_validates_all_entities_before_creating_decisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    keeper = _entity(project_id=project_id, tenant_id=tenant_id, name="Jesus")
    duplicate = _entity(
        project_id=project_id,
        tenant_id=tenant_id,
        name="Jesus",
        entity_type="organization",
    )
    entities = {keeper.id: keeper, duplicate.id: duplicate}
    session = MagicMock()
    session.get.side_effect = lambda _model, entity_id: entities.get(entity_id)
    record = MagicMock()
    monkeypatch.setattr(manual_merge_batch, "record_manual_merge_decision", record)

    with pytest.raises(InvalidResolutionDecisionError, match="same type"):
        manual_merge_batch.merge_entity_batch(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            keeper_entity_id=keeper.id,
            duplicate_entity_ids=[duplicate.id],
            actor_id=uuid.uuid4(),
            canonical_name="Jesus",
            note=None,
        )

    record.assert_not_called()
