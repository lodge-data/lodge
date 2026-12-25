"""One rule pass verifies its input approvals once, not once per admitted record.

Verifying an approval re-checks the approver's authority and the approved
mapping row. A classification pass admits inputs for every record and every
related record it traverses while holding the project's access lock, so
verifying on each call stalled every pipeline in a project with many records.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest

from backend.modules.permissions.data_access import input_approvals
from backend.modules.permissions.data_access.input_approvals import approval_admitter

KEPT, WITHDRAWN = uuid.uuid4(), uuid.uuid4()
SESSION = cast(Any, object())
RULE = cast(Any, SimpleNamespace(rule=SimpleNamespace(model_dump_json=lambda: "{}")))


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    seen: dict[str, Any] = {"verified": 0, "evidenced": []}

    def current_approvals(session: object, stored: object) -> list[uuid.UUID]:
        seen["verified"] += 1
        return [KEPT, WITHDRAWN]

    def evidenced(session, stored, definition, kind, records, approvals):
        seen["evidenced"].append((kind, approvals))
        return list(records)

    monkeypatch.setattr(input_approvals, "current_approvals", current_approvals)
    monkeypatch.setattr(input_approvals, "_evidenced", evidenced)
    return seen


def test_a_pass_verifies_its_approvals_once(calls):
    admit = approval_admitter(SESSION, RULE)
    for index in range(50):
        assert admit("entity", [{"id": str(index)}]) == [{"id": str(index)}]
    assert calls["verified"] == 1
    assert len(calls["evidenced"]) == 50


def test_a_pass_that_admits_nothing_verifies_nothing(calls):
    assert approval_admitter(SESSION, RULE)("entity", []) == []
    assert calls["verified"] == 0


def test_withdrawn_approvals_are_left_out_of_every_call(calls):
    admit = approval_admitter(SESSION, RULE, withdrawn=frozenset({WITHDRAWN}))
    admit("entity", [{"id": "a"}])
    admit("relationship", [{"id": "b"}])
    assert [approvals for _, approvals in calls["evidenced"]] == [[KEPT], [KEPT]]


def test_each_pass_verifies_for_itself(calls):
    for _ in range(3):
        approval_admitter(SESSION, RULE)("entity", [{"id": "a"}])
    assert calls["verified"] == 3
