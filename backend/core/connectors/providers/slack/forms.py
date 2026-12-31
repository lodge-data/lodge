"""An action offered under ``/lodge`` in Slack, and the form it opens.

The setting is part of the action: ``x-slack-form`` in its input schema. So it is edited,
branched, merged and copied with the action, and it is off until someone sets it. An empty
setting offers the action with every input Slack can ask for.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.core.connectors.providers.slack.buttons import (
    MAX_ASKED,
    Choices,
    Pointer,
    form_view,
    text_blocks,
)
from backend.core.connectors.writers import ConnectorWriteError

SETTING = "x-slack-form"
#: The form field for the record the action runs on. No input can have this name.
RECORD = "lodge:record"
_KEYS = {"label", "record_label", "ask", "values"}
_ASK_KEYS = {"name", "label", "choose", "optional"}
_LABEL = 24
_PER_ROW = 5
_PLACEHOLDER = re.compile(r"\{\{\s*([\w.-]+)\s*\}\}")
_NOTHING: Choices = lambda entity_type, typed: [("", "")]  # noqa: E731


def slack_form(
    parameter_schema: dict[str, Any] | None, *, name: str, title: str, target: tuple[str, str]
) -> dict[str, Any] | None:
    """The button that opens this action's form, or ``None`` when Slack does not offer it.

    ``target`` is the type of record the action runs on, and what people call one.
    """
    schema = parameter_schema or {}
    setting = schema.get(SETTING)
    if not isinstance(setting, dict):
        return None
    label = str(setting.get("label") or title).strip()
    properties = schema.get("properties") or {}
    values = setting.get("values") or {}
    asked = setting.get("ask")
    if asked is None:
        asked = [
            {"name": item}
            for item in properties
            if item not in values and _can_ask({"name": item}, properties[item])
        ]
    record = {
        "name": RECORD,
        "label": setting.get("record_label") or target[1],
        "choose": target[0],
        "optional": False,
    }
    return {
        "label": label if len(label) <= _LABEL else label[: _LABEL - 1] + "…",
        "action": name,
        "values": values,
        "ask": [record, *asked],
    }


def with_record(parameter_schema: dict[str, Any] | None) -> dict[str, Any]:
    """The action's inputs, plus the form's own field for the record."""
    schema = parameter_schema or {}
    properties = {**(schema.get("properties") or {}), RECORD: {"type": "string"}}
    return {**schema, "properties": properties}


def _can_ask(asked: dict[str, Any], schema: Any) -> bool:
    button = {"label": "x", "ask": [asked]}
    try:
        form_view(button, {"properties": {asked["name"]: schema}}, sealed="", choices=_NOTHING)
    except (AttributeError, ConnectorWriteError, TypeError, ValueError):
        return False
    return True


def validate_slack_form(parameter_schema: dict[str, Any] | None) -> None:
    """Refuse a form Slack could not show or Lodge could not run, when the action is saved."""
    schema = parameter_schema or {}
    if SETTING not in schema:
        return
    setting = schema[SETTING]
    if not isinstance(setting, dict) or set(setting) - _KEYS:
        raise ValueError(f"The Slack form takes only {', '.join(sorted(_KEYS))}.")
    for key in ("label", "record_label"):
        if not isinstance(setting.get(key, ""), str):
            raise ValueError(f"The Slack form's {key} must be text.")
    if len(setting.get("label", "").strip()) > _LABEL:
        raise ValueError(f"The Slack form's label can have at most {_LABEL} characters.")
    properties = schema.get("properties") or {}
    values = setting.get("values", {})
    if not isinstance(values, dict) or set(values) - set(properties):
        raise ValueError("The Slack form's values must be inputs of this action.")
    for name in _PLACEHOLDER.findall(" ".join(v for v in values.values() if isinstance(v, str))):
        if name not in properties and name not in ("today", "record"):
            raise ValueError(f"The Slack form cannot fill in {{{{{name}}}}}.")
    asked = setting.get("ask")
    if asked is not None:
        if not isinstance(asked, list) or len(asked) > MAX_ASKED:
            raise ValueError(f"The Slack form can ask for at most {MAX_ASKED} inputs.")
        for item in asked:
            if not isinstance(item, dict) or set(item) - _ASK_KEYS:
                raise ValueError(f"Each asked input takes {', '.join(sorted(_ASK_KEYS))}.")
            if item.get("name") not in properties:
                raise ValueError(f"The Slack form asks for {item.get('name')}, not an input here.")
            if not _can_ask(item, properties[item["name"]]):
                raise ValueError(
                    f"Slack cannot ask for {item['name']}. For a record, set choose to its type."
                )
        if len({item["name"] for item in asked}) != len(asked):
            raise ValueError("The Slack form asks for the same input twice.")
    form = slack_form(schema, name="", title="x", target=("", ""))
    assert form is not None
    if len(form["ask"]) > MAX_ASKED + 1:
        raise ValueError(f"The Slack form can ask for at most {MAX_ASKED} inputs. List them.")
    given = {item["name"] for item in form["ask"]} | set(values)
    missing = [name for name in schema.get("required") or [] if name not in given]
    if missing:
        raise ValueError(
            f"The Slack form must ask for {', '.join(missing)}, or set a value for it."
        )


def filled(values: dict[str, Any], facts: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """The set values with ``{{today}}``, ``{{record}}`` and ``{{an_answer}}`` put in.

    ``facts`` holds those by name. What a person typed is only ever put in, never read for
    placeholders. A value whose placeholder has no answer is left out, so the action's own
    rules decide whether it can run without it.
    """
    properties = schema.get("properties") or {}

    def shown(name: str) -> str:
        value = facts.get(name)
        text = "" if value is None or isinstance(value, (list, dict)) else str(value)
        listed = isinstance((properties.get(name) or {}).get("enum"), list)
        return text.replace("_", " ").capitalize() if listed else text

    out = {}
    for key, value in values.items():
        if not isinstance(value, str):
            out[key] = value
        elif all(shown(name) for name in _PLACEHOLDER.findall(value)):
            out[key] = _PLACEHOLDER.sub(lambda match: shown(match[1]), value)
    return out


def menu_blocks(
    sections: list[tuple[str, list[tuple[str, Pointer]]]], *, named: bool = False
) -> list[dict[str, Any]]:
    """The forms someone can open, under each heading when there are several or it is asked."""
    blocks: list[dict[str, Any]] = []
    number = 0
    for heading, forms in sections:
        blocks += text_blocks(heading if named or len(sections) > 1 else "What do you want to do?")
        for start in range(0, len(forms), _PER_ROW):
            row = []
            for label, pointer in forms[start : start + _PER_ROW]:
                row.append(
                    {
                        "type": "button",
                        "action_id": f"lodge_{number}",
                        "text": {"type": "plain_text", "text": label},
                        "value": pointer.seal(),
                    }
                )
                number += 1
            blocks.append({"type": "actions", "elements": row})
    return blocks


def respond(response_url: str, body: dict[str, Any]) -> None:
    """Answer only the person who typed the command or clicked, wherever they did it."""
    if urlsplit(response_url)[:2] != ("https", "hooks.slack.com"):
        raise ConnectorWriteError("Slack gave no address to answer.")
    try:
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            response = client.post(response_url, json=body)
    except httpx.RequestError as exc:
        raise ConnectorWriteError("Slack did not take the answer.") from exc
    if response.status_code != 200:
        raise ConnectorWriteError("Slack did not take the answer.")


__all__ = [
    "RECORD",
    "SETTING",
    "filled",
    "menu_blocks",
    "respond",
    "slack_form",
    "validate_slack_form",
    "with_record",
]
