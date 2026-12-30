"""A picture a tool returns stays part of that tool's result."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest

from backend.core.agent.compact import estimate_tokens
from backend.core.agent.loop.messages import build_tool_history_content
from backend.core.agent.loop.responses_checkpoint import (
    build_checkpoint_state,
    has_prefix,
    restored_delta,
)
from backend.core.agent.loop.responses_items import flat_input
from backend.core.agent.loop.vision import (
    MAX_KEPT_IMAGES,
    chat_messages,
    drop_older_images,
    newest_output_images,
    tool_images,
)

pytestmark = pytest.mark.unit

PICTURE = "data:image/png;base64," + "A" * 40_000


def _turn(call_id: str, *, pictures: int = 1) -> list[dict[str, Any]]:
    result = {"_vision_images": [PICTURE] * pictures, "_vision_caption": "The app as it rendered."}
    return [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": call_id, "type": "function", "function": {"name": "look", "arguments": "{}"}}
            ],
        },
        {
            "role": "tool",
            "tool_call_id": call_id,
            "content": '{"ok": true}',
            **tool_images(result),
        },
    ]


ASK = {"role": "user", "content": "Finish the app"}


def test_responses_gets_the_picture_inside_the_tool_output() -> None:
    items = flat_input([ASK, *_turn("c1")])

    assert [item.get("role") for item in items] == ["user", None, None]
    assert items[-1]["output"] == [
        {"type": "input_text", "text": '{"ok": true}'},
        {"type": "input_text", "text": "The app as it rendered."},
        {"type": "input_image", "image_url": PICTURE},
    ]


def test_chat_completions_gets_it_after_the_whole_batch_and_from_lodge() -> None:
    calls = [_turn("c1"), _turn("c2")]
    batch = [
        {**calls[0][0], "tool_calls": [calls[0][0]["tool_calls"][0], calls[1][0]["tool_calls"][0]]},
        calls[0][1],
        calls[1][1],
    ]
    sent = chat_messages([ASK, *batch, {"role": "assistant", "content": "Looking."}])

    assert [message["role"] for message in sent] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "user",
        "assistant",
    ]
    assert not any({"images", "images_note", "images_omitted"} & set(message) for message in sent)
    assert sent[4]["content"][0]["text"].startswith("Lodge sent this, not the person")
    assert sum(part["type"] == "image_url" for part in sent[4]["content"]) == 2


def test_history_without_pictures_is_sent_as_it_is() -> None:
    messages = [ASK, {"role": "assistant", "content": "Done."}]

    assert chat_messages(messages) is messages


def test_dropping_an_old_picture_keeps_the_provider_context() -> None:
    messages = [ASK]
    for index in range(MAX_KEPT_IMAGES):
        messages += _turn(f"c{index}")
    before = flat_input(messages)
    state = build_checkpoint_state(
        provider="azure_openai",
        model="m",
        canonical_items=before,
        canonical_is_standalone_compaction=False,
        previous_response_id="resp_1",
        request_signature="s",
        consumed_items=before,
        active_context_tokens=1,
    )
    assert state is not None

    kept = copy.deepcopy(messages)
    messages += _turn("last")
    drop_older_images(messages)

    assert "images" not in messages[2]
    assert messages[2]["images_omitted"] == 1
    assert messages[-1]["images"] == [PICTURE]
    assert kept[2]["images"] == [PICTURE]
    after = flat_input(messages)
    assert "no longer attached" in after[2]["output"][1]["text"]
    assert has_prefix(after, before)
    delta = restored_delta(
        after,
        consumed_count=state["consumed_flat_count"],
        prefix_digest=state["consumed_prefix_digest"],
        normalized_prefix_digest=state["consumed_normalized_prefix_digest"],
    )
    assert delta == after[len(before) :]


def test_a_changed_result_is_still_a_different_history() -> None:
    before = flat_input([ASK, *_turn("c1")])
    changed = copy.deepcopy(before)
    changed[-1]["output"][0]["text"] = '{"ok": false}'

    assert not has_prefix(changed, before)


def test_a_full_replay_carries_only_the_newest_pictures() -> None:
    messages = [ASK]
    for index in range(MAX_KEPT_IMAGES + 3):
        messages += _turn(f"c{index}")
    items = flat_input(messages)
    sent = newest_output_images(items)

    assert json.dumps(sent).count("input_image") == MAX_KEPT_IMAGES
    assert json.dumps(items).count("input_image") == MAX_KEPT_IMAGES + 3
    assert has_prefix(sent, items)


def test_a_picture_counts_as_a_picture_not_as_its_bytes() -> None:
    messages = [ASK, *_turn("c1")]

    assert estimate_tokens(messages) < 1_000
    assert 800 < estimate_tokens(flat_input(messages)) < 1_000


def test_the_result_never_says_its_picture_was_cut() -> None:
    result = {"ok": True, "_vision_images": [PICTURE], "_vision_caption": "The app."}
    content, report = build_tool_history_content(
        result, json.dumps(result), is_error=False, llm_override=None, tool_name="look"
    )

    assert json.loads(content) == {"ok": True}
    assert not report.get("collections")
