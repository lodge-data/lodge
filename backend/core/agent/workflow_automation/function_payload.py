"""Payload normalization for generated functions."""

from __future__ import annotations

import json
import re
from typing import Any

from backend.core.sandbox.package_requirements import parse_requirements


def settings_schema(value: Any) -> dict[str, Any]:
    schema = dict_or_empty(value)
    if not schema:
        return {}
    if schema.get("type") == "object":
        return schema
    if "properties" in schema:
        return {"type": "object", **schema}
    return {"type": "object", "properties": schema}


def interface_schema(value: Any, field: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, str):
        parsed = json_value(value)
        if parsed is None:
            text = value.strip()
            return [{"name": text}] if text else []
        value = parsed
    if isinstance(value, dict):
        if value.get("type") == "object" and isinstance(value.get("properties"), dict):
            value = [
                {"name": name, **item}
                if isinstance(item, dict)
                else {"name": name, "description": str(item)}
                for name, item in value["properties"].items()
            ]
        elif "items" in value and isinstance(value["items"], list):
            value = value["items"]
        else:
            value = [
                {"name": name, **item}
                if isinstance(item, dict)
                else {"name": name, "description": str(item)}
                for name, item in value.items()
            ]
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list, object, or JSON string")
    if not all(isinstance(item, dict) for item in value):
        value = [{"name": str(item)} for item in value]
    return value


def list_of_strings(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            parse_requirements([value])
        except ValueError:
            if "[" in value or re.search(r",\s*[<>=!~]", value):
                raise ValueError("use a list for package requirements containing commas") from None
            value = [part.strip() for part in value.split(",")]
        else:
            value = [value]
    if not isinstance(value, list):
        raise ValueError("package_requirements must be a list or comma-separated string")
    return [str(item).strip() for item in value if str(item).strip()]


def dict_or_empty(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, str):
        parsed = json_value(value)
        if parsed is None:
            return {"description": value.strip()} if value.strip() else {}
        value = parsed
    if not isinstance(value, dict):
        raise ValueError("expected object")
    return value


def json_value(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None
