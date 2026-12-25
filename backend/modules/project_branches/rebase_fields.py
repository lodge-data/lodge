"""Explicit, side-only field choices for reviewed branch resolutions."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from typing import Any

from backend.core.ontology.branch_fingerprint import UNMERGEABLE_COLUMNS


def field_paths(choices: Mapping[str, str]) -> dict[tuple[str, ...], str]:
    """Decode bounded JSON pointers; arrays remain atomic and paths cannot overlap."""
    if len(choices) > 100:
        raise ValueError("select at most 100 field choices per change")
    paths: dict[tuple[str, ...], str] = {}
    for pointer, side in choices.items():
        if (
            not pointer.startswith("/")
            or len(pointer) > 1024
            or re.search(r"~(?![01])", pointer)
            or side not in {"main", "branch"}
        ):
            raise ValueError("field choices require a JSON pointer and Main or branch")
        path = tuple(part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/"))
        if not path[0] or path[0] in UNMERGEABLE_COLUMNS:
            raise ValueError("identity and scope fields cannot be resolved")
        if any(path[: len(other)] == other or other[: len(path)] == path for other in paths):
            raise ValueError("field choices cannot overlap")
        paths[path] = side
    return paths


def resolved_field_updates(
    *,
    working: Any,
    main: Any,
    columns: set[str],
    updates: Mapping[str, Any],
    choices: Mapping[str, str],
) -> dict[str, Any]:
    """Return a detached plan, never changing either ORM row during validation.

    A choice copies an existing value from the named side, not caller-supplied
    content. Selecting an absent dictionary key explicitly removes that key;
    selecting a path absent on both sides is rejected as a likely typo.
    """
    result = copy.deepcopy(dict(updates))
    for path, side in field_paths(choices).items():
        column, *keys = path
        if column not in columns:
            raise ValueError("unknown resolution field")
        source = getattr(main if side == "main" else working, column)
        other = getattr(working if side == "main" else main, column)
        if not keys:
            result[column] = copy.deepcopy(source)
            continue
        if column not in result:
            result[column] = copy.deepcopy(getattr(working, column))
        target = result[column]
        for key in keys[:-1]:
            if not all(
                isinstance(value, dict) and key in value for value in (source, other, target)
            ):
                raise ValueError("nested field parents must exist as objects on both sides")
            source, other, target = source[key], other[key], target[key]
        if not all(isinstance(value, dict) for value in (source, other, target)):
            raise ValueError("field choices cannot traverse arrays or scalar values")
        key = keys[-1]
        if key not in source and key not in other:
            raise ValueError("resolution field is absent on both sides")
        if key in source:
            target[key] = copy.deepcopy(source[key])
        else:
            target.pop(key, None)
    return result
