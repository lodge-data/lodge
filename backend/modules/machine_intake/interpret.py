"""Apply a source's mapping to decoded messages. Pure: no database, no clock."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Sequence

from backend.modules.machine_intake.config import (
    FieldSpec,
    IntakeMapping,
    SelectorSpec,
    StreamSpec,
    template_tokens,
)
from backend.modules.machine_intake.decode import PAYLOAD_TOO_DEEP, Decoded
from backend.modules.machine_intake.topics import filter_matches

NO_MATCHING_STREAM = "no_matching_stream"
NO_MAPPED_VALUES = "no_mapped_values"
GROUP_NOT_ALLOWED = "group_not_allowed"
MISSING_IDENTITY = "missing_identity"
MISSING_TIMESTAMP = "missing_timestamp"
INVALID_TIMESTAMP = "invalid_timestamp"
_MIN_YEAR, _MAX_YEAR = 2000, 2100
MAX_IDENTITY_LENGTH = 255

Disposition = Literal["accepted", "ignored", "rejected"]


@dataclass(frozen=True)
class Outcome:
    decoded: Decoded
    disposition: Disposition
    code: str | None = None
    captured_at: datetime | None = None
    rows: tuple[tuple[str, dict[str, Any]], ...] = ()
    unmapped_metrics: int = 0
    invalid_values: int = 0


@dataclass
class _Failure:
    code: str


def interpret(mapping: IntakeMapping, messages: Sequence[Decoded]) -> list[Outcome]:
    return [_interpret_one(mapping, message) for message in messages]


def _interpret_one(mapping: IntakeMapping, message: Decoded) -> Outcome:
    try:
        return _map_message(mapping, message)
    except RecursionError:
        # A body that parsed but is too deep to walk or serialize is a bad message,
        # never a crash of the request or the worker.
        return Outcome(message, "rejected", PAYLOAD_TOO_DEEP)


def _map_message(mapping: IntakeMapping, message: Decoded) -> Outcome:
    if message.kind == "undecodable":
        return Outcome(message, "ignored" if message.ignored else "rejected", message.code)
    if (
        message.sparkplug is not None
        and mapping.allowed_groups
        and message.sparkplug.group not in mapping.allowed_groups
    ):
        return Outcome(message, "rejected", GROUP_NOT_ALLOWED)

    rows: list[tuple[str, dict[str, Any]]] = []
    failures: list[str] = []
    matched = False
    captured: datetime | None = None
    invalid_values = 0
    used_metrics: set[str] = set()
    for stream in mapping.streams:
        selector = next((s for s in stream.selectors if _selects(s, message)), None)
        if selector is None:
            continue
        matched = True
        stamp = _timestamp(selector, message)
        if isinstance(stamp, _Failure):
            failures.append(stamp.code)
            continue
        captured = stamp
        context = _context(message, selector)
        key = _render(stream.identity, context)
        if key is None or len(key) > MAX_IDENTITY_LENGTH:
            failures.append(MISSING_IDENTITY)
            continue
        values, bad = _field_values(stream, message, context, used_metrics)
        invalid_values += bad
        if all(value is None for value in values.values()):
            continue
        name = _render(stream.name_template, context) if stream.name_template else None
        for row_key in _identities(stream, context, key):
            rows.append(
                (
                    stream.name,
                    {
                        "entity_key": row_key,
                        "entity_name": (name if row_key == key else None) or row_key,
                        "observed_at": stamp.isoformat(timespec="milliseconds"),
                        "source_message_key": message.message_key,
                        **values,
                    },
                )
            )
    unmapped = _unmapped_metrics(message, used_metrics)
    if rows:
        return Outcome(message, "accepted", None, captured, tuple(rows), unmapped, invalid_values)
    if failures:
        return Outcome(message, "rejected", failures[0], captured)
    if matched:
        return Outcome(message, "ignored", NO_MAPPED_VALUES, captured, (), unmapped)
    return Outcome(message, "ignored", NO_MATCHING_STREAM)


def _identities(stream: StreamSpec, context: dict[str, str], key: str) -> list[str]:
    """The primary identity, then each extra one that renders, without repeats."""

    keys = [key]
    for template in stream.extra_identities:
        extra = _render(template, context)
        if extra is not None and len(extra) <= MAX_IDENTITY_LENGTH and extra not in keys:
            keys.append(extra)
    return keys


def _selects(selector: SelectorSpec, message: Decoded) -> bool:
    if selector.kind == "sparkplug":
        return message.sparkplug is not None and message.sparkplug.verb in selector.verbs
    if message.kind != "json" or not filter_matches(selector.topic or "", message.delivery.topic):
        return False
    if not selector.event_types:
        return True
    return _event_type(selector, message) in selector.event_types


def _event_type(selector: SelectorSpec, message: Decoded) -> str | None:
    value = (message.body or {}).get(selector.event_type_field)
    return value if isinstance(value, str) and value else None


def _timestamp(selector: SelectorSpec, message: Decoded) -> datetime | _Failure:
    body = message.body or {}
    if message.sparkplug is not None:
        candidates: list[Any] = [body.get("timestamp")]
        candidates += [m.get("timestamp") for m in body.get("metrics", [])]
        raw = next((c for c in candidates if c is not None), None)
    else:
        raw = next((body[f] for f in selector.timestamp_fields if body.get(f) is not None), None)
    if raw is None:
        return _Failure(MISSING_TIMESTAMP)
    parsed = _parse_time(raw)
    return parsed if parsed is not None else _Failure(INVALID_TIMESTAMP)


def _parse_time(raw: Any) -> datetime | None:
    try:
        if isinstance(raw, bool):
            return None
        if isinstance(raw, (int, float)):
            if not math.isfinite(raw) or raw < 0:
                return None
            seconds = raw / 1000 if raw >= 1e11 else float(raw)
            stamp = datetime.fromtimestamp(seconds, tz=timezone.utc)
        elif isinstance(raw, str) and raw.strip():
            stamp = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            stamp = stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp
            stamp = stamp.astimezone(timezone.utc)
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    return stamp if _MIN_YEAR <= stamp.year <= _MAX_YEAR else None


def _context(message: Decoded, selector: SelectorSpec) -> dict[str, str]:
    body = message.body or {}
    context: dict[str, str] = {}
    if message.sparkplug is not None:
        topic = message.sparkplug
        context.update(group=topic.group, node=topic.node, verb=topic.verb)
        if topic.device:
            context["device"] = topic.device
        seq = body.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            context["seq"] = str(seq)
    else:
        for name, value in body.items():
            text = _scalar_text(value)
            if text is not None:
                context[name] = text
        event_type = _event_type(selector, message)
        if event_type:
            context["event_type"] = event_type
        event_id = body.get(selector.event_id_field)
        if isinstance(event_id, (str, int)) and not isinstance(event_id, bool):
            context["event_id"] = str(event_id)
    context["topic"] = message.delivery.topic
    return context


def _scalar_text(value: Any) -> str | None:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return (
            None if isinstance(value, float) and not math.isfinite(value) else _number_text(value)
        )
    if isinstance(value, str):
        return value
    return None


def _number_text(value: int | float) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _render(template: str | None, context: dict[str, str]) -> str | None:
    if template is None:
        return None
    values = {token: context.get(token, "").strip() for token in template_tokens(template)}
    if any(not value for value in values.values()):
        return None
    return template.format_map(values).strip() or None


def _field_values(
    stream: StreamSpec, message: Decoded, context: dict[str, str], used_metrics: set[str]
) -> tuple[dict[str, Any], int]:
    metrics = _metrics(message)
    verb = message.sparkplug.verb if message.sparkplug is not None else None
    values: dict[str, Any] = {}
    invalid = 0
    for spec in stream.fields:
        raw: Any = None
        if verb is not None and verb in spec.verb_values:
            raw = spec.verb_values[verb]
        else:
            raw = _first_source(spec, message, context, metrics, used_metrics)
        value, ok = _coerce(raw, spec.type)
        invalid += 0 if ok else 1
        values[spec.column] = value
    return values, invalid


def _first_source(
    spec: FieldSpec,
    message: Decoded,
    context: dict[str, str],
    metrics: dict[str, Any],
    used_metrics: set[str],
) -> Any:
    for source in spec.sources:
        kind, _, rest = source.partition(":")
        if kind == "metric":
            if rest in metrics:
                used_metrics.add(rest)
                return metrics[rest]
        elif kind == "json":
            if message.kind == "json":
                found = _path(message.body or {}, rest)
                if found is not None:
                    return found
        elif rest in context and kind == "ctx":
            return context[rest]
    return None


def _path(body: dict[str, Any], path: str) -> Any:
    current: Any = body
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _metrics(message: Decoded) -> dict[str, Any]:
    if message.sparkplug is None:
        return {}
    return {
        m["name"]: m.get("value")
        for m in (message.body or {}).get("metrics", [])
        if m.get("isNull") is not True and m.get("value") is not None
    }


def _unmapped_metrics(message: Decoded, used: set[str]) -> int:
    return len(set(_metrics(message)) - used)


def _coerce(raw: Any, value_type: str) -> tuple[Any, bool]:
    """``(value, ok)``: ``ok`` is False only when a present value could not be read."""

    if raw is None:
        return None, True
    if value_type == "number":
        if isinstance(raw, bool):
            return None, False
        try:
            number = float(raw)
        except (TypeError, ValueError):
            return None, False
        return (number, True) if math.isfinite(number) else (None, False)
    if value_type == "boolean":
        if isinstance(raw, bool):
            return raw, True
        if isinstance(raw, str) and raw.strip().lower() in ("true", "false"):
            return raw.strip().lower() == "true", True
        return None, False
    if isinstance(raw, bool):
        return ("true" if raw else "false"), True
    if isinstance(raw, (dict, list)):
        return json.dumps(raw, sort_keys=True, separators=(",", ":")), True
    text = _number_text(raw) if isinstance(raw, (int, float)) else str(raw)
    return (text.strip() or None), True


__all__ = [
    "GROUP_NOT_ALLOWED",
    "INVALID_TIMESTAMP",
    "MISSING_IDENTITY",
    "MISSING_TIMESTAMP",
    "NO_MAPPED_VALUES",
    "NO_MATCHING_STREAM",
    "Outcome",
    "interpret",
]
