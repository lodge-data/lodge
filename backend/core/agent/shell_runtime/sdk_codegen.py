"""Generate the typed Python facade staged into an agent shell session."""

from __future__ import annotations

import json
import keyword
import math
import re
from typing import Any

_RESERVED_MODULE_NAMES = {
    "Any",
    "CAPABILITY_DESCRIPTIONS",
    "FUNCTIONS_BY_CAPABILITY",
    "Literal",
    "UNSET",
    "_invoke",
}


def _literal_value(value: Any) -> bool:
    return (
        value is None
        or isinstance(value, (bool, int, str))
        or (isinstance(value, float) and math.isfinite(value))
    )


def _identifier(value: str, *, used: set[str]) -> str:
    candidate = re.sub(r"\W", "_", value)
    if not candidate or candidate[0].isdigit():
        candidate = f"_{candidate}"
    if keyword.iskeyword(candidate):
        candidate = f"{candidate}_"
    base = candidate
    suffix = 2
    while candidate in used:
        candidate = f"{base}_{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _annotation(schema: Any) -> str:
    if not isinstance(schema, dict):
        return "Any"
    enum = schema.get("enum")
    if isinstance(enum, list) and enum and all(_literal_value(value) for value in enum):
        values = ", ".join(repr(value) for value in enum)
        return f"Literal[{values}]"
    alternatives = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(alternatives, list) and alternatives:
        annotations = list(dict.fromkeys(_annotation(item) for item in alternatives))
        return " | ".join(annotations)
    kind = schema.get("type")
    if isinstance(kind, list):
        annotations = list(dict.fromkeys(_annotation({"type": item}) for item in kind))
        return " | ".join(annotations)
    if kind == "array":
        return f"list[{_annotation(schema.get('items'))}]"
    if kind == "object":
        additional = schema.get("additionalProperties")
        value_type = _annotation(additional) if isinstance(additional, dict) else "Any"
        return f"dict[str, {value_type}]"
    if not isinstance(kind, str):
        return "Any"
    return {
        "boolean": "bool",
        "integer": "int",
        "null": "None",
        "number": "float",
        "string": "str",
    }.get(kind, "Any")


def _function_doc(schema: dict[str, Any], parameters: list[tuple[str, str, dict, bool]]) -> str:
    lines = [" ".join(str(schema.get("description") or "").split())]
    if parameters:
        lines.extend(["", "Keyword arguments:"])
    for original, generated, item, required in parameters:
        description = " ".join(str(item.get("description") or "").split())
        label = original if original == generated else f"{generated} (schema key {original!r})"
        marker = "required" if required else "optional"
        lines.append(f"    {label}: {_annotation(item)}; {marker}. {description}".rstrip())
    return "\n".join(lines).strip()


def render_capability_module(schemas: list[dict[str, Any]]) -> str:
    """Return executable wrappers whose signatures come from ``schemas``."""
    lines = [
        '"""Generated from the active Lodge capability schemas. Do not edit."""',
        "",
        "from typing import Any, Literal",
        "",
        "from . import UNSET, _invoke",
        "",
    ]
    functions: list[tuple[str, str, str]] = []
    used_functions = set(_RESERVED_MODULE_NAMES)
    for schema in schemas:
        capability_name = str(schema["name"])
        function_name = _identifier(capability_name, used=used_functions)
        parameter_schema = schema.get("parameters")
        if not isinstance(parameter_schema, dict):
            parameter_schema = {}
        properties = parameter_schema.get("properties")
        if not isinstance(properties, dict):
            properties = {}
        required_names = {
            str(name) for name in parameter_schema.get("required", []) if isinstance(name, str)
        }
        used_parameters: set[str] = set()
        parameters: list[tuple[str, str, dict, bool]] = []
        signature_parts: list[str] = []
        for original_name, raw_item in properties.items():
            original = str(original_name)
            item = raw_item if isinstance(raw_item, dict) else {}
            generated = _identifier(original, used=used_parameters)
            required = original in required_names
            default = "" if required else " = UNSET"
            signature_parts.append(f"{generated}: {_annotation(item)}{default}")
            parameters.append((original, generated, item, required))
        signature = ", ".join(signature_parts)
        if signature:
            signature = f"*, {signature}"
        lines.append(f"def {function_name}({signature}) -> Any:")
        lines.append("    arguments = {}")
        for original, generated, _item, required in parameters:
            key = json.dumps(original, ensure_ascii=False)
            if required:
                lines.append(f"    arguments[{key}] = {generated}")
            else:
                lines.append(f"    if {generated} is not UNSET:")
                lines.append(f"        arguments[{key}] = {generated}")
        lines.append(f"    return _invoke({capability_name!r}, arguments)")
        lines.append(f"{function_name}.__doc__ = {_function_doc(schema, parameters)!r}")
        lines.append("")
        functions.append((capability_name, function_name, str(schema.get("description") or "")))
    lines.append("FUNCTIONS_BY_CAPABILITY = {")
    for capability_name, function_name, _description in functions:
        lines.append(f"    {capability_name!r}: {function_name},")
    lines.append("}")
    lines.append("CAPABILITY_DESCRIPTIONS = {")
    for capability_name, _function_name, description in functions:
        lines.append(f"    {capability_name!r}: {description!r},")
    lines.append("}")
    exported = [function_name for _name, function_name, _description in functions]
    lines.append(f"__all__ = {exported!r}")
    lines.append("")
    return "\n".join(lines)


__all__ = ["render_capability_module"]
