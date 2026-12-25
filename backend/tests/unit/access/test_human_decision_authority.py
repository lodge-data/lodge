"""Only a signed-in person's browser session may override or discard human decisions."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from backend.api.admin_entity.human_decision_authority import person_override
from backend.core.auth.base import AuthUser


def _user(**extra) -> AuthUser:
    return AuthUser(user_id=str(uuid.uuid4()), email="p@test.local", display_name="p", **extra)


@pytest.mark.parametrize(
    "principal",
    [
        {"api_key_id": uuid.uuid4(), "granted_scopes": ["write:entities"]},
        {"granted_scopes": []},
        {"granted_scopes": ["read:entities"], "public_app_viewer": True},
        {"principal_kind": "service_account"},
    ],
    ids=["api_key", "delegated_project", "app_viewer", "service_account"],
)
def test_only_a_browser_session_may_override(principal: dict) -> None:
    with pytest.raises(HTTPException) as refused:
        person_override(
            _user(**principal), actor_id=uuid.uuid4(), decision_ids=[uuid.uuid4()], note=None
        )
    assert refused.value.status_code == 403


def test_a_person_names_the_decisions_they_override() -> None:
    decision_id = uuid.uuid4()
    actor_id = uuid.uuid4()

    override = person_override(_user(), actor_id=actor_id, decision_ids=[decision_id], note="same")

    assert override is not None
    assert (override.actor_id, override.decision_ids, override.note) == (
        actor_id,
        frozenset({decision_id}),
        "same",
    )
    assert person_override(_user(), actor_id=actor_id, decision_ids=[], note=None) is None
