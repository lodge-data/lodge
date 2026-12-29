"""Buttons on a Slack message, and the short form a button opens.

A button names a Lodge action, the record it runs on, the inputs already known,
and the inputs to ask for. The message's write receipt keeps that definition, so
what travels through Slack is only an encrypted pointer to the receipt: nothing in
a click can change which action runs, on what, or with which preset inputs.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cryptography.fernet import InvalidToken

from backend.core.connectors.security.crypto import decrypt_string, encrypt_string
from backend.core.connectors.writers import ConnectorWriteError

MAX_BUTTONS = 5
MAX_ASKED = 10
SECTION_TEXT = 3000
_LABEL = 24  # Slack's limit for a form title, which repeats the button's label.
_OPTIONS = 100
_KIND = "slack_button"
_KEYS = {"label", "action", "record", "values", "ask", "keep"}
_ASK_KEYS = {"name", "label", "choose", "optional"}

#: ``(id, name)`` of the records a person may choose from, for one record type.
Choices = Callable[[str], list[tuple[str, str]]]


@dataclass(frozen=True)
class Pointer:
    """Which button of which sent message. Only Lodge can make or read one."""

    tenant_id: uuid.UUID | None
    connector_id: uuid.UUID
    receipt_id: uuid.UUID
    index: int

    def seal(self) -> str:
        tenant = str(self.tenant_id) if self.tenant_id else None
        return encrypt_string(
            json.dumps(
                [_KIND, tenant, str(self.connector_id), str(self.receipt_id), self.index],
                separators=(",", ":"),
            )
        )

    @classmethod
    def unseal(cls, sealed: Any) -> Pointer | None:
        try:
            kind, tenant, connector, receipt, index = json.loads(decrypt_string(sealed))
            if kind != _KIND or type(index) is not int:
                return None
            tenant_id = uuid.UUID(tenant) if tenant else None
            return cls(tenant_id, uuid.UUID(connector), uuid.UUID(receipt), index)
        except (InvalidToken, AttributeError, TypeError, ValueError):
            return None


def _refuse(message: str) -> None:
    raise ConnectorWriteError(message)


def validate_buttons(raw: Any) -> list[dict[str, Any]]:
    """The message's buttons, or a refusal that names what is wrong."""
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_BUTTONS:
        _refuse(f"buttons must be a list of at most {MAX_BUTTONS}.")
    for button in raw:
        if not isinstance(button, dict) or set(button) - _KEYS:
            _refuse(f"Each button takes {', '.join(sorted(_KEYS))}.")
        label = button.get("label")
        if not isinstance(label, str) or not 0 < len(label.strip()) <= _LABEL:
            _refuse(f"Each button needs a label of at most {_LABEL} characters.")
        if not isinstance(button.get("action"), str) or not button["action"].strip():
            _refuse(f"The {label} button needs the name of the action it runs.")
        try:
            uuid.UUID(str(button.get("record")))
        except ValueError:
            _refuse(f"The {label} button needs the ID of the record its action runs on.")
        if not isinstance(button.get("values", {}), dict):
            _refuse(f"The {label} button's values must be a set of named inputs.")
        _validate_asked(label, button.get("ask", []))
    return raw


def _validate_asked(label: str, asked: Any) -> None:
    if not isinstance(asked, list) or len(asked) > MAX_ASKED:
        _refuse(f"The {label} button can ask for at most {MAX_ASKED} inputs.")
    names = set()
    for item in asked:
        if (
            not isinstance(item, dict)
            or set(item) - _ASK_KEYS
            or not isinstance(item.get("name"), str)
            or not item["name"]
            or item["name"] in names
        ):
            _refuse(f"Each input the {label} button asks for needs its own name.")
        names.add(item["name"])


def text_blocks(text: str) -> list[dict[str, Any]]:
    """The whole message as sections, split between lines where one is too long."""
    blocks = []
    rest = text
    while rest:
        cut = len(rest)
        if cut > SECTION_TEXT:
            cut = rest.rfind("\n", 1, SECTION_TEXT) + 1 or rest.rfind(" ", 1, SECTION_TEXT) + 1
            cut = cut or SECTION_TEXT
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": rest[:cut]}})
        rest = rest[cut:]
    return blocks


def message_blocks(
    text: str,
    buttons: list[dict[str, Any]],
    *,
    tenant_id: uuid.UUID | None,
    connector_id: uuid.UUID,
    receipt_id: uuid.UUID,
) -> list[dict[str, Any]]:
    elements = [
        {
            "type": "button",
            "action_id": f"lodge_{index}",
            "text": {"type": "plain_text", "text": button["label"].strip()},
            "value": Pointer(tenant_id, connector_id, receipt_id, index).seal(),
            **({"style": "primary"} if index == 0 else {}),
        }
        for index, button in enumerate(buttons)
    ]
    return [*text_blocks(text), {"type": "actions", "elements": elements}]


def _option(text: str, value: str) -> dict[str, Any]:
    shown = text if len(text) <= 75 else text[:74] + "…"
    return {"text": {"type": "plain_text", "text": shown or value}, "value": value}


def _select(options: list[dict[str, Any]], *, many: bool) -> dict[str, Any]:
    kind = "multi_static_select" if many else "static_select"
    if len(options) <= _OPTIONS:
        return {"type": kind, "options": options}
    if len(options) > _OPTIONS * _OPTIONS:
        _refuse("There are too many records to choose from in Slack. Do this one in Lodge.")
    groups = [options[start : start + _OPTIONS] for start in range(0, len(options), _OPTIONS)]
    return {
        "type": kind,
        "option_groups": [
            {
                "label": _option(f"{g[0]['text']['text'][:30]} – {g[-1]['text']['text'][:30]}", "")[
                    "text"
                ],
                "options": g,
            }
            for g in groups
        ],
    }


def _types(schema: dict[str, Any]) -> set[Any]:
    kind = schema.get("type")
    return set(kind if isinstance(kind, list) else [kind]) - {"null", None}


def _element(asked: dict[str, Any], schema: dict[str, Any], choices: Choices) -> dict[str, Any]:
    kinds = _types(schema)
    if asked.get("choose"):
        found = choices(str(asked["choose"]))
        if not found:
            _refuse("There is nothing you can choose here.")
        many = "array" in kinds and schema.get("maxItems") != 1
        return _select([_option(name, value) for value, name in found], many=many)
    if isinstance(schema.get("enum"), list) and all(isinstance(v, str) for v in schema["enum"]):
        return _select(
            [_option(v.replace("_", " ").capitalize(), v) for v in schema["enum"]], many=False
        )
    if kinds == {"boolean"}:
        return _select([_option("Yes", "true"), _option("No", "false")], many=False)
    if kinds and kinds <= {"integer", "number"}:
        return {"type": "number_input", "is_decimal_allowed": "number" in kinds}
    if kinds == {"string"} and schema.get("format") == "date":
        return {"type": "datepicker"}
    if kinds == {"string"} and not schema.get("format"):
        longest = min(int(schema.get("maxLength") or SECTION_TEXT), SECTION_TEXT)
        return {"type": "plain_text_input", "multiline": longest > 300, "max_length": longest}
    _refuse(f"Slack cannot ask for {asked['name']}. Do this one in Lodge.")
    raise AssertionError  # pragma: no cover


def form_view(
    button: dict[str, Any], schema: dict[str, Any], *, sealed: str, choices: Choices
) -> dict[str, Any]:
    """The Slack form for a button's asked inputs, built from the action's own inputs."""
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    preset = button.get("values") or {}
    blocks = []
    for asked in button["ask"]:
        name = asked["name"]
        if name not in properties:
            _refuse(f"This action no longer takes {name}. Do this one in Lodge.")
        label = asked.get("label") or properties[name].get("title") or name.replace("_", " ")
        blocks.append(
            {
                "type": "input",
                "block_id": name,
                "optional": asked.get("optional", name not in required or name in preset) is True,
                "label": {"type": "plain_text", "text": str(label)[:1].upper() + str(label)[1:]},
                "element": {**_element(asked, properties[name], choices), "action_id": "value"},
            }
        )
    plain = lambda text: {"type": "plain_text", "text": text}  # noqa: E731
    return {
        "type": "modal",
        "callback_id": "lodge_action",
        "title": plain(button["label"].strip()),
        "submit": plain("Save"),
        "close": plain("Cancel"),
        "private_metadata": sealed,
        "blocks": blocks,
    }


def _answer(state: Any, schema: dict[str, Any]) -> Any:
    if not isinstance(state, dict):
        return None
    if isinstance(state.get("selected_options"), list):
        return [option["value"] for option in state["selected_options"]]
    selected = state.get("selected_option")
    value = selected.get("value") if isinstance(selected, dict) else None
    value = value or state.get("selected_date") or state.get("value")
    if value in (None, ""):
        return None
    kinds = _types(schema)
    if "array" in kinds:
        return [value]
    if kinds == {"boolean"}:
        return value == "true"
    if kinds and kinds <= {"integer", "number"}:
        return int(value) if kinds == {"integer"} else float(value)
    return value


def answered_values(
    button: dict[str, Any], schema: dict[str, Any], state: dict[str, Any]
) -> dict[str, Any]:
    """The run's inputs: the presets, then the answers to what was asked and nothing else."""
    values = dict(button.get("values") or {})
    properties = schema.get("properties") or {}
    for asked in button.get("ask") or []:
        name = asked["name"]
        given = _answer((state.get(name) or {}).get("value"), properties.get(name) or {})
        if given not in (None, []):
            values[name] = given
    return values


__all__ = [
    "Pointer",
    "answered_values",
    "form_view",
    "message_blocks",
    "text_blocks",
    "validate_buttons",
]
