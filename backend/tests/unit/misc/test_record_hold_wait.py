"""Tests for interactive record-hold waiting after operation execution."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access import hold_wait


def test_wait_for_record_holds_skips_kick_when_nothing_held(monkeypatch) -> None:
    kicked = []
    monkeypatch.setattr(hold_wait, "_still_held", lambda *_args: set())
    monkeypatch.setattr(
        "backend.workers.access_governance.kick_held_records", lambda: kicked.append(True)
    )

    hold_wait.wait_for_record_holds(uuid.uuid4(), AssetKind.ENTITY, [uuid.uuid4()])

    assert kicked == []


def test_wait_for_record_holds_kicks_and_waits_until_cleared(monkeypatch) -> None:
    entity_id = uuid.uuid4()
    states = iter([{entity_id}, {entity_id}, set()])
    kicked = []
    monkeypatch.setattr(hold_wait, "_still_held", lambda *_args: next(states))
    monkeypatch.setattr(
        "backend.workers.access_governance.kick_held_records", lambda: kicked.append(True)
    )
    monkeypatch.setattr(hold_wait.time, "sleep", lambda _delay: None)

    hold_wait.wait_for_run_entity_holds(
        SimpleNamespace(
            status="succeeded",
            tenant_id=uuid.uuid4(),
            target_entity_id=entity_id,
            target_entity_ids=[],
        )
    )

    assert kicked == [True]


def test_wait_for_run_entity_holds_ignores_non_succeeded_runs(monkeypatch) -> None:
    called = []
    monkeypatch.setattr(hold_wait, "wait_for_record_holds", lambda *args: called.append(args))

    hold_wait.wait_for_run_entity_holds(
        SimpleNamespace(
            status="pending_approval",
            tenant_id=uuid.uuid4(),
            target_entity_id=uuid.uuid4(),
            target_entity_ids=[],
        )
    )

    assert called == []
