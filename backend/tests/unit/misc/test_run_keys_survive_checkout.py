"""A live run must stay reachable when the agent checks out a branch.

Production and local symptom: the agent starts a turn on Main, calls
control_project_branch create, and the conversation moves to the new branch
along with the whole project UI. From that moment every
``GET /research/stream/{id}/attach`` returned 404, so the client rendered the
persisted history and showed nothing new, while the run kept calling the model
every few seconds and finished into a stream nobody was reading.

The run keys were built with ``branch_mutable_key``, which namespaces by the
selected branch. That helper is for state derived from *inherited* asset ids,
where the same id can be live in Main and in a branch at once. A conversation
is the opposite: it exists in one scope and checkout moves it, so the
namespace changed the key out from under a run that was already going.
"""

from __future__ import annotations

import uuid

import pytest

from backend.api.research.run_manager import (
    _active_key,
    _cancel_key,
    _stream_key,
)
from backend.core.agent.approvals import (
    _conversation_key as approval_conversation_key,
)
from backend.core.agent.steering import _active_key as steering_active_key
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.sandbox.egress import _allow_key as egress_allow_key

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "build_key",
    [
        _active_key,
        _stream_key,
        _cancel_key,
        approval_conversation_key,
        steering_active_key,
        lambda conversation_id: egress_allow_key(str(conversation_id)),
    ],
)
def test_run_keys_are_identical_on_main_and_inside_a_branch(build_key) -> None:
    """The key a run registers under must be the key attach looks under."""

    conversation_id = uuid.uuid4()

    on_main = build_key(conversation_id)
    with selected_branch_scope(uuid.uuid4()):
        in_branch = build_key(conversation_id)
    with selected_branch_scope(uuid.uuid4()):
        in_another_branch = build_key(conversation_id)

    assert on_main == in_branch == in_another_branch
    # And the conversation is still what makes it unique.
    assert str(conversation_id) in on_main


def test_two_conversations_still_get_distinct_keys() -> None:
    """Dropping the branch segment must not collapse separate runs."""

    assert _active_key(uuid.uuid4()) != _active_key(uuid.uuid4())
