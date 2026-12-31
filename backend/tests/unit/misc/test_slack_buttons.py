"""Slack message buttons: what may be sent, the form built, and the answers read back."""

import hashlib
import hmac
import uuid
from dataclasses import replace

import pytest

from backend.core.connectors.providers.slack.buttons import (
    CHOICES_READ,
    Pointer,
    answered_values,
    form_view,
    message_blocks,
    record_options,
    refilled,
    text_blocks,
    validate_buttons,
)
from backend.core.connectors.providers.slack.signing import valid_signature
from backend.core.connectors.security.crypto import encrypt_string
from backend.core.connectors.writers import ConnectorWriteError

RECORD = str(uuid.uuid4())
BUTTON = {"label": "Done", "action": "end_task", "record": RECORD}
SCHEMA = {
    "type": "object",
    "required": ["owner_ids"],
    "properties": {
        "note": {"type": "string", "maxLength": 4000},
        "title": {"type": "string", "maxLength": 100},
        "owner_ids": {"type": "array", "maxItems": 1},
        "watcher_ids": {"type": "array"},
        "due": {"type": "string", "format": "date"},
        "count": {"type": "integer"},
        "urgent": {"type": "boolean"},
        "stage": {"type": "string", "enum": ["in_review", "sent"]},
        "extra": {"type": "object"},
    },
}


@pytest.mark.parametrize(
    ("buttons", "message"),
    [
        ([BUTTON] * 6, "at most 5"),
        ([{**BUTTON, "url": "https://x"}], "Each button takes"),
        ([{**BUTTON, "label": "x" * 25}], "at most 24"),
        ([{**BUTTON, "action": ""}], "name of the action"),
        ([{**BUTTON, "record": "none"}], "ID of the record"),
        ([{**BUTTON, "values": []}], "named inputs"),
        ([{**BUTTON, "ask": [{"name": "a"}, {"name": "a"}]}], "own name"),
        ("Done", "at most 5"),
    ],
)
def test_a_button_that_could_not_work_is_refused_before_sending(buttons, message):
    with pytest.raises(ConnectorWriteError, match=message):
        validate_buttons(buttons)


def test_a_pointer_survives_the_trip_and_nothing_else_passes_for_one():
    pointer = Pointer(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), 2)

    form = Pointer(None, uuid.uuid4(), uuid.uuid4())
    seen = Pointer(None, form.connector_id, form.source, viewer=("U1", "p"))
    assert Pointer.unseal(pointer.seal()) == pointer
    assert Pointer.unseal(form.seal()) == form
    assert Pointer.unseal(form.seal(viewer=("U1", "p"))) == seen
    on_branch = replace(form, branch_id=uuid.uuid4())
    assert Pointer.unseal(on_branch.seal()) == on_branch
    assert Pointer.unseal(on_branch.seal(viewer=("U1", "p"))) == replace(
        on_branch, viewer=("U1", "p")
    )
    for forged in ["", "x", None, 7, encrypt_string("{}"), encrypt_string('["other",1,2,3,4]')]:
        assert Pointer.unseal(forged) is None


def test_long_text_is_split_into_sections_without_losing_any():
    text = "\n".join(f"line {n} " + "word " * 30 for n in range(100))

    parts = [block["text"]["text"] for block in text_blocks(text)]

    assert "".join(parts) == text
    assert max(map(len, parts)) <= 3000


def test_message_buttons_carry_only_a_sealed_pointer():
    blocks = message_blocks(
        "Call her back",
        [{**BUTTON, "values": {"note": "private"}}],
        tenant_id=None,
        connector_id=uuid.uuid4(),
        receipt_id=uuid.uuid4(),
    )

    button = blocks[-1]["elements"][0]
    assert "private" not in str(blocks) and RECORD not in str(blocks)
    assert len(button["value"]) <= 2000


def _form(ask, choices=lambda kind, typed: [("1", "Ana"), ("2", "Ben")], values=None):
    button = {**BUTTON, "ask": ask, "values": values or {}}
    return form_view(button, SCHEMA, sealed="s", choices=choices)["blocks"]


def test_the_form_follows_the_actions_own_inputs():
    names = ["note", "title", "due", "count", "urgent", "stage"]
    blocks = _form(
        [{"name": n} for n in names]
        + [{"name": "owner_ids", "choose": "staff"}, {"name": "watcher_ids", "choose": "staff"}]
    )

    kinds = {b["block_id"]: b["element"]["type"] for b in blocks}
    assert kinds == {
        "note": "plain_text_input",
        "title": "plain_text_input",
        "due": "datepicker",
        "count": "number_input",
        "urgent": "static_select",
        "stage": "static_select",
        "owner_ids": "static_select",
        "watcher_ids": "multi_static_select",
    }
    assert {b["block_id"]: b["optional"] for b in blocks}["owner_ids"] is False
    assert blocks[0]["element"]["multiline"] and not blocks[1]["element"]["multiline"]


def test_more_records_than_slack_lists_are_searched_as_the_person_types():
    many = [(str(n), f"Person {n}") for n in range(CHOICES_READ)]

    one, several = _form(
        [{"name": "owner_ids", "choose": "staff"}, {"name": "watcher_ids", "choose": "staff"}],
        choices=lambda kind, typed: many,
    )

    assert one["element"]["type"] == "external_select"
    assert several["element"]["type"] == "multi_external_select"
    assert len(record_options(many)) == 100


def test_known_inputs_are_already_in_the_form():
    values = {"note": "Hi", "due": "2026-01-02", "stage": "sent", "watcher_ids": ["2"], "count": 3}
    asked = [{"name": n} for n in ("note", "due", "stage", "count")]
    blocks = _form([*asked, {"name": "watcher_ids", "choose": "staff"}], values=values)

    shown = {b["block_id"]: b["element"] for b in blocks}
    assert shown["note"]["initial_value"] == "Hi"
    assert shown["due"]["initial_date"] == "2026-01-02"
    assert shown["stage"]["initial_option"]["value"] == "sent"
    assert shown["count"]["initial_value"] == "3"
    assert [o["value"] for o in shown["watcher_ids"]["initial_options"]] == ["2"]


def test_a_form_that_comes_back_keeps_every_answer():
    blocks = _form([{"name": n} for n in ("note", "due", "stage")], values={"note": "Preset"})
    option = {"text": {"type": "plain_text", "text": "Sent"}, "value": "sent"}
    warning = {"type": "section", "text": {"type": "mrkdwn", "text": "Earlier reason"}}

    again = refilled(
        [warning, *blocks],
        {
            "note": {"value": {"type": "plain_text_input", "value": "Typed"}},
            "due": {"value": {"selected_date": None}},
            "stage": {"value": {"selected_option": option}},
        },
    )

    assert [b["block_id"] for b in again] == ["note", "due", "stage"]
    assert again[0]["element"]["initial_value"] == "Typed"
    assert "initial_date" not in again[1]["element"]
    assert again[2]["element"]["initial_option"] == option


@pytest.mark.parametrize("name", ["extra", "missing"])
def test_an_input_slack_cannot_ask_for_is_refused_by_name(name):
    with pytest.raises(ConnectorWriteError, match=name):
        _form([{"name": name}])


def test_answers_fill_only_what_was_asked():
    button = {
        **BUTTON,
        "values": {"watcher_ids": [], "title": "Preset"},
        "ask": [{"name": n} for n in ["note", "owner_ids", "count", "urgent", "due"]],
    }
    state = {
        "note": {"value": {"value": "Spoke to her"}},
        "owner_ids": {"value": {"selected_option": {"value": "1"}}},
        "count": {"value": {"value": "3"}},
        "urgent": {"value": {"selected_option": {"value": "false"}}},
        "due": {"value": {"selected_date": None}},
        "title": {"value": {"value": "Injected"}},
    }

    assert answered_values(button, SCHEMA, state) == {
        "watcher_ids": [],
        "title": "Preset",
        "note": "Spoke to her",
        "owner_ids": ["1"],
        "count": 3,
        "urgent": False,
    }


def test_only_a_recent_signature_over_this_body_is_accepted():
    body, stamp = b"payload=%7B%7D", "1700000000"
    good = "v0=" + hmac.new(b"secret", b"v0:" + stamp.encode() + b":" + body, "sha256").hexdigest()

    def check(secret="secret", body=body, timestamp=stamp, signature=good, now=1700000010.0):
        return valid_signature(secret, body=body, timestamp=timestamp, signature=signature, now=now)

    assert check()
    assert not check(secret="other")
    assert not check(secret=None)
    assert not check(body=body + b"x")
    assert not check(now=1700000301.0)
    assert not check(timestamp="soon")
    assert not check(signature="v0=\u00e9")
    assert not check(signature="v0=" + hashlib.sha256(body).hexdigest())
