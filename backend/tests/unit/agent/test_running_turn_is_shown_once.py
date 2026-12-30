"""A reload shows the running turn from its stream, so its saved copy is left out."""

from __future__ import annotations

import uuid

from backend.api.research.message_helpers import TURN_IN_PROGRESS_KEY
from backend.api.research.messages import _checkpoint_index
from backend.models.communications.conversations import Message

CHAT = uuid.uuid4()


def _message(role: str, **metadata: object) -> Message:
    return Message(conversation_id=CHAT, role=role, content="x", metadata_json=metadata)


def test_the_running_turn_is_found_behind_messages_steered_into_it() -> None:
    ask, turn = _message("user"), _message("assistant", **{TURN_IN_PROGRESS_KEY: True})
    steer = _message("user", steering=True)
    assert _checkpoint_index([ask, turn]) == 1
    assert _checkpoint_index([ask, turn, steer, steer]) == 1


def test_a_finished_turn_or_an_older_one_is_kept() -> None:
    ask, turn = _message("user"), _message("assistant", **{TURN_IN_PROGRESS_KEY: True})
    assert _checkpoint_index([]) is None
    assert _checkpoint_index([ask, _message("assistant")]) is None
    # A new question means the unfinished turn above it belongs to a run that is gone.
    assert _checkpoint_index([ask, turn, ask]) is None
