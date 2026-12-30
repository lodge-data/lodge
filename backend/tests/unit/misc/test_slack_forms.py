"""An action offered under /lodge: what the setting may say, and the form it makes."""

import uuid

import pytest

from backend.api.connectors.slack_click import _today
from backend.core.connectors.providers.slack.buttons import Pointer
from backend.core.connectors.providers.slack.forms import (
    RECORD,
    SETTING,
    filled,
    menu_blocks,
    respond,
    slack_form,
    validate_slack_form,
)
from backend.core.connectors.writers import ConnectorWriteError
from backend.modules.ontology.operations.run_validation import (
    OperationValidationError,
    _validate_parameter_schema,
)

SCHEMA = {
    "type": "object",
    "required": ["title", "on"],
    "properties": {
        "title": {"type": "string"},
        "on": {"type": "string", "format": "date"},
        "channel": {"type": "string", "enum": ["in_person", "call"]},
        "owner_ids": {"type": "array", "items": {"type": "string"}},
        "extra": {"type": "object"},
    },
}


def _schema(setting):
    return {**SCHEMA, SETTING: setting}


def _form(setting):
    return slack_form(_schema(setting), name="log", title="Log a visit", target=("home", "Home"))


def test_an_action_is_not_in_slack_until_someone_offers_it():
    assert slack_form(SCHEMA, name="log", title="Log", target=("home", "Home")) is None


def test_an_empty_setting_asks_for_the_record_and_everything_slack_can_show():
    form = _form({})

    assert form["label"] == "Log a visit"
    assert form["ask"][0] == {"name": RECORD, "label": "Home", "choose": "home", "optional": False}
    assert [item["name"] for item in form["ask"][1:]] == ["title", "on", "channel"]


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ([], "takes only"),
        ({"text": "x"}, "takes only"),
        ({"label": "x" * 25}, "at most 24"),
        ({"values": {"other": 1}}, "inputs of this action"),
        ({"values": {"title": "{{nobody}}"}}, "cannot fill in {{nobody}}"),
        ({"ask": [{"name": "other"}]}, "asks for other"),
        ({"ask": [{"name": "title", "hint": "x"}]}, "Each asked input"),
        ({"ask": [{"name": "title"}, {"name": "title"}, {"name": "on"}]}, "twice"),
        ({"ask": [{"name": "owner_ids"}]}, "set choose to its type"),
        ({"ask": [{"name": "title"}]}, "must ask for on"),
    ],
)
def test_a_form_that_could_not_work_is_refused_when_the_action_is_saved(setting, message):
    with pytest.raises(ValueError, match=message):
        validate_slack_form(_schema(setting))
    with pytest.raises(OperationValidationError, match=message):
        _validate_parameter_schema(_schema(setting))


def test_a_form_that_works_is_accepted():
    _validate_parameter_schema(SCHEMA)
    _validate_parameter_schema(_schema({}))
    _validate_parameter_schema(
        _schema(
            {
                "values": {"title": "{{channel}} with {{record}}", "on": "{{today}}"},
                "ask": [{"name": "channel"}, {"name": "owner_ids", "choose": "staff"}],
            }
        )
    )


def test_set_values_use_answers_and_never_read_what_was_typed():
    values = {"title": "{{channel}} with {{record}}", "note": "{{missing}}", "ids": []}
    facts = {"channel": "in_person", "record": "{{today}}", "today": "2026-01-02"}

    assert filled(values, facts, SCHEMA) == {"title": "In person with {{today}}", "ids": []}


def test_the_list_names_projects_only_when_there_are_several():
    forms = [(f"Form {n}", Pointer(None, uuid.uuid4(), uuid.uuid4())) for n in range(7)]

    one = menu_blocks([("Sales", forms)])
    two = menu_blocks([("Sales", forms), ("Support", forms[:1])])

    assert [len(b["elements"]) for b in one if b["type"] == "actions"] == [5, 2]
    assert "Sales" not in str(one) and "Support" in str(two)
    ids = [e["action_id"] for b in two if b["type"] == "actions" for e in b["elements"]]
    assert len(set(ids)) == 8


@pytest.mark.parametrize("url", ["", "http://hooks.slack.com/x", "https://hooks.slack.com.evil/x"])
def test_an_answer_goes_only_to_slack(url):
    with pytest.raises(ConnectorWriteError):
        respond(url, {"text": "x"})


def test_today_is_the_date_where_the_person_is():
    """These two zones are 25 hours apart, so their dates always differ."""
    assert _today("Pacific/Kiritimati") > _today("Pacific/Niue")
    assert _today(None) == _today("Nowhere/Else") == _today("UTC")
