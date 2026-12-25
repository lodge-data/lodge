#!/usr/bin/env python3
"""Keep the pinned SDK discriminator templates within their closed-union contract."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _field_rule(schema: dict, components: dict, seen: frozenset = frozenset()) -> dict:
    """Resolve scalar aliases; nested object contents remain with component converters."""
    if not isinstance(schema, dict):
        raise ValueError("SDK discriminator fields require declared schema objects")
    if "$ref" in schema:
        prefix = "#/components/schemas/"
        ref = schema["$ref"]
        if (
            not isinstance(ref, str)
            or not ref.startswith(prefix)
            or ref[len(prefix) :] not in components
            or ref in seen
        ):
            raise ValueError("SDK field rules require resolvable local components")
        return _field_rule(components[ref[len(prefix) :]], components, seen | {ref})
    choices = schema.get("anyOf", schema.get("oneOf"))
    if choices:
        rules = [_field_rule(child, components, seen) for child in choices]
        populated = [rule for rule in rules if rule["types"] != ["null"]]
        result = {
            "types": sorted({kind for rule in rules for kind in rule["types"]}),
            "nullable": any(rule["nullable"] for rule in rules),
        }
        if populated and all("enum" in rule for rule in populated):
            result["enum"] = [item for rule in populated for item in rule["enum"]]
        if any(rule.get("format") == "date-time" for rule in rules):
            result["format"] = "date-time"
        return result
    kinds = schema.get("type", "object" if "properties" in schema else [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if not isinstance(kinds, list) or set(kinds) - {
        "string",
        "boolean",
        "integer",
        "number",
        "array",
        "object",
        "null",
    }:
        raise ValueError("Unsupported SDK discriminator field type")
    result = {"types": kinds or ["any"], "nullable": "null" in kinds or not kinds}
    if "const" in schema:
        result["enum"] = [schema["const"]]
        result["nullable"] = schema["const"] is None
    elif "enum" in schema:
        result["enum"] = schema["enum"]
        result["nullable"] = None in schema["enum"]
    if schema.get("format") == "date-time":
        result["format"] = "date-time"
    return result


def discriminator_context(spec: dict[str, Any]) -> tuple[int, dict]:
    """7.14 loses closed/scalar metadata; retain only declared top-level wire rules."""
    count = 0
    shapes = {}
    components = spec.get("components", {}).get("schemas", {})

    def visit(value: Any) -> None:
        nonlocal count
        if isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, dict):
            if "discriminator" in value:
                discriminator = value["discriminator"]
                if not isinstance(discriminator, dict):
                    raise ValueError("SDK discriminators require a mapping declaration")
                mapping = discriminator.get("mapping")
                tag = discriminator.get("propertyName")
                variants = value.get("oneOf")
                if (
                    not isinstance(tag, str)
                    or not isinstance(mapping, dict)
                    or not mapping
                    or not all(isinstance(ref, str) for ref in mapping.values())
                    or not isinstance(variants, list)
                    or {item.get("$ref") for item in variants if isinstance(item, dict)}
                    != set(mapping.values())
                    or len(variants) != len(mapping)
                ):
                    raise ValueError("SDK discriminators require an exact mapped oneOf")
                for literal, ref in mapping.items():
                    prefix = "#/components/schemas/"
                    if not isinstance(ref, str) or not ref.startswith(prefix):
                        raise ValueError("SDK discriminator mappings require local components")
                    component = (
                        spec.get("components", {}).get("schemas", {}).get(ref[len(prefix) :])
                    )
                    if (
                        not isinstance(component, dict)
                        or component.get("additionalProperties") is not False
                    ):
                        raise ValueError(
                            "SDK discriminator components require additionalProperties:false"
                        )
                    prop = component.get("properties", {}).get(tag, {})
                    if tag not in component.get("required", []) or (
                        prop.get("const") != literal and prop.get("enum") != [literal]
                    ):
                        raise ValueError(
                            "SDK discriminator mappings require exact required literal tags"
                        )
                    shapes[ref[len(prefix) :]] = {
                        name: {
                            **_field_rule(field, components),
                            "required": name in component.get("required", []),
                        }
                        for name, field in component.get("properties", {}).items()
                    }
                count += 1
            for child in value.values():
                visit(child)

    visit(spec)
    return count, shapes


def check_discriminators(spec: dict[str, Any]) -> int:
    return discriminator_context(spec)[0]


def nullable_object_alias_titles(spec: dict[str, Any]) -> list[str]:
    """Disambiguate only canonical free-object/null aliases lost by 7.14 normalization."""
    titles: dict[str, list[str | None]] = {}
    annotations = {
        "title",
        "description",
        "default",
        "deprecated",
        "examples",
        "example",
        "readOnly",
        "writeOnly",
    }

    def family(value: dict) -> str | None:
        structure = set(value) - annotations
        if (
            structure == {"type", "additionalProperties"}
            and value.get("type") == "object"
            and value.get("additionalProperties") is True
        ):
            return "object"
        choices = value.get("anyOf", [])
        if (
            isinstance(choices, list)
            and structure == {"anyOf"}
            and len(choices) == 2
            and all(isinstance(child, dict) for child in choices)
        ):
            if (
                sum(
                    child.get("type") == "null" and set(child) - annotations == {"type"}
                    for child in choices
                )
                == 1
                and sum(family(child) == "object" for child in choices) == 1
            ):
                return "nullable_object"
        return None

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            title = value.get("title")
            if isinstance(title, str):
                titles.setdefault(title, []).append(family(value))
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(spec)
    return sorted(
        title
        for title, families in titles.items()
        if "nullable_object" in families
        and all(item in {"object", "nullable_object"} for item in families)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("--generator-config", type=Path)
    args = parser.parse_args()
    try:
        spec = json.loads(args.spec.read_text())
        count, shapes = discriminator_context(spec)
        nullable_objects = nullable_object_alias_titles(spec)
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    if args.generator_config:
        args.generator_config.write_text(
            json.dumps(
                {
                    "additionalProperties": {
                        "sdkDiscriminatorShapesJson": json.dumps(shapes),
                        "sdkNullableObjectAliasTitlesJson": json.dumps(nullable_objects),
                        "sdkNullableObjectAliasTitleTypes": " | ".join(
                            json.dumps(title) for title in nullable_objects
                        )
                        or "never",
                    }
                }
            )
        )
    print(f"Validated {count} closed SDK discriminator unions")


if __name__ == "__main__":
    main()
