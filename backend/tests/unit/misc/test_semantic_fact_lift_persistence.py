"""Semantic fact-lift persistence buffer regressions."""

from __future__ import annotations

from typing import Any

import backend.modules.ontology.semantic_fact_lift.persistence as persistence
from backend.modules.ontology.semantic_fact_lift.summary import (
    SemanticFactLiftProjectionSummary,
)


def test_persist_semantic_fact_lift_outputs_clears_all_chunk_buffers(monkeypatch) -> None:
    calls: dict[str, int] = {}

    def persist_relationships(_session, *, relationships: list[dict[str, Any]]) -> None:
        calls["relationships"] = len(relationships)

    def persist_contributions(_session, pending_values: list[dict[str, Any]]) -> None:
        calls["contributions"] = len(pending_values)

    def flush_updates(_session, pending_updates: list[dict[str, Any]]) -> None:
        calls["updates"] = len(pending_updates)

    monkeypatch.setattr(
        persistence,
        "persist_relationship_insert_values",
        persist_relationships,
    )
    monkeypatch.setattr(
        persistence,
        "persist_relationship_contribution_insert_values",
        persist_contributions,
    )
    monkeypatch.setattr(
        persistence,
        "flush_relationship_contribution_updates",
        flush_updates,
    )
    pending_relationship_values = [{"relationship": "created"}]
    pending_contribution_values = [{"contribution": "inserted"}]
    pending_contribution_updates = [{"contribution": "updated"}]

    persistence.persist_semantic_fact_lift_outputs(
        object(),
        pending_relationship_values=pending_relationship_values,
        pending_contribution_values=pending_contribution_values,
        pending_contribution_updates=pending_contribution_updates,
        summary=SemanticFactLiftProjectionSummary(),
    )

    assert calls == {
        "relationships": 1,
        "contributions": 1,
        "updates": 1,
    }
    assert pending_relationship_values == []
    assert pending_contribution_values == []
    assert pending_contribution_updates == []
