"""JSON-safety and provider tool-call extra-content helpers."""

import json
from collections.abc import Mapping
from typing import Any


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _json_safe(model_dump(exclude_none=True))
        except TypeError:
            return _json_safe(model_dump())

    attrs = getattr(value, "__dict__", None)
    if isinstance(attrs, dict):
        return _json_safe(attrs)

    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)


def _provider_tool_call_extra_content(tool_call: Any) -> Any | None:
    extra_content = _provider_extra_content_from_value(tool_call, seen=set())
    if extra_content is not None:
        return extra_content
    return None


def _provider_extra_content_from_value(
    value: Any,
    *,
    seen: set[int],
) -> Any | None:
    if value is None:
        return None
    value_id = id(value)
    if value_id in seen:
        return None
    seen.add(value_id)

    direct = getattr(value, "extra_content", None)
    if direct is not None:
        return _json_safe(direct)

    model_extra = getattr(value, "model_extra", None)
    if isinstance(model_extra, Mapping):
        nested = _provider_extra_content_from_mapping(model_extra, seen=seen)
        if nested is not None:
            return nested

    if isinstance(value, Mapping):
        nested = _provider_extra_content_from_mapping(value, seen=seen)
        if nested is not None:
            return nested

    function = getattr(value, "function", None)
    if function is not None:
        nested = _provider_extra_content_from_value(function, seen=seen)
        if nested is not None:
            return nested

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump(exclude_none=True)
        except TypeError:
            dumped = model_dump()
        if isinstance(dumped, Mapping):
            nested = _provider_extra_content_from_mapping(dumped, seen=seen)
            if nested is not None:
                return nested

    return None


def _provider_extra_content_from_mapping(
    value: Mapping[Any, Any],
    *,
    seen: set[int],
) -> Any | None:
    if value.get("extra_content") is not None:
        return _json_safe(value["extra_content"])
    function = value.get("function")
    if function is not None:
        nested = _provider_extra_content_from_value(function, seen=seen)
        if nested is not None:
            return nested
    for provider_key in ("google", "gemini"):
        provider_payload = value.get(provider_key)
        if isinstance(provider_payload, Mapping) and provider_payload.get(
            "thought_signature"
        ) is not None:
            return {provider_key: _json_safe(provider_payload)}
    if value.get("thought_signature") is not None:
        return _json_safe(value)
    return None
