"""Drain persistence keeps ORM flushes proportional to ORM work."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.modules.ontology.tabular_mapping.materialization import inserts
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

pytestmark = pytest.mark.unit


def test_relationship_contribution_lane_does_not_flush_a_clean_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contribution = SimpleNamespace(
        entity_id=None,
        relationship_id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        project_branch_id=None,
    )
    session = MagicMock()
    session.new = set()
    session.dirty = set()
    session.deleted = set()
    _patch_empty_lanes(monkeypatch)

    inserts.persist_materialized_row_inserts(
        session,
        MaterializedRows(pending_tabular_contributions=[contribution]),
    )

    session.flush.assert_not_called()


def test_relationship_contribution_lane_flushes_pending_orm_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contribution = SimpleNamespace(
        entity_id=None,
        relationship_id=uuid.uuid4(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        project_branch_id=None,
    )
    session = MagicMock()
    session.new = set()
    session.dirty = {object()}
    session.deleted = set()
    _patch_empty_lanes(monkeypatch)

    inserts.persist_materialized_row_inserts(
        session,
        MaterializedRows(pending_tabular_contributions=[contribution]),
    )

    session.flush.assert_called_once_with()


def _patch_empty_lanes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inserts, "acquire_identifier_claim_scope_locks", lambda *_args: None)
    monkeypatch.setattr(inserts, "persist_new_tabular_entities", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(
        inserts, "persist_existing_tabular_entity_updates", lambda *_args, **_kwargs: []
    )
    monkeypatch.setattr(inserts, "persist_new_tabular_relationships", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(inserts, "persist_relationship_insert_values", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(
        inserts, "persist_relationship_contribution_inserts", lambda *_args, **_kwargs: 0
    )
    monkeypatch.setattr(
        inserts, "persist_relationship_contribution_insert_values", lambda *_args, **_kwargs: 0
    )
    monkeypatch.setattr(inserts, "persist_materialization_identifier_claims", lambda *_args: 0)


def test_relationship_lanes_publish_before_writes_and_after_completion(monkeypatch):
    _patch_empty_lanes(monkeypatch)
    events = []
    monkeypatch.setattr(
        inserts,
        "persist_relationship_insert_values",
        lambda *a, **k: events.append("relationships"),
    )
    monkeypatch.setattr(
        inserts,
        "persist_relationship_contribution_insert_values",
        lambda *a, **k: events.append("evidence"),
    )
    result = MaterializedRows(
        pending_new_relationship_values=[{"id": uuid.uuid4()}],
        pending_relationship_contribution_values=[{"id": uuid.uuid4()}],
    )
    inserts.persist_materialized_row_inserts(
        MagicMock(),
        result,
        progress_callback=lambda stage, done, total: events.append((stage, done, total)),
    )
    assert events == [
        ("persisting_relationships", 0, 1),
        "relationships",
        ("persisting_relationships", 1, 1),
        ("persisting_relationship_evidence", 0, 1),
        "evidence",
        ("persisting_relationship_evidence", 1, 1),
    ]


def test_cancellation_before_relationship_insert_prevents_the_write(monkeypatch):
    _patch_empty_lanes(monkeypatch)
    persist = MagicMock()
    monkeypatch.setattr(inserts, "persist_relationship_insert_values", persist)

    def cancel(stage, done, total):
        if stage == "persisting_relationships":
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        inserts.persist_materialized_row_inserts(
            MagicMock(),
            MaterializedRows(pending_new_relationship_values=[{"id": uuid.uuid4()}]),
            progress_callback=cancel,
        )
    persist.assert_not_called()
