"""Primitive validation shared by external world-scene ingestion."""

from __future__ import annotations

import math
import uuid
from pathlib import PurePosixPath


def asset_path(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("world asset path is invalid")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("world asset path is invalid")
    return path.as_posix()


def uuid_string(value: object, *, label: str) -> str:
    try:
        parsed = uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a UUID") from exc
    if str(parsed) != str(value):
        raise ValueError(f"{label} must use canonical UUID form")
    return str(parsed)


def vector(value: object, *, length: int, label: str) -> list[float]:
    if not isinstance(value, list) or len(value) != length:
        raise ValueError(f"{label} must contain {length} values")
    result = [float(component) for component in value]
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"{label} must be finite")
    return result


def positive_vector(value: object, *, label: str) -> list[float]:
    result = vector(value, length=3, label=label)
    if not all(component > 0 for component in result):
        raise ValueError(f"{label} must be positive")
    return result


def quaternion(value: object) -> list[float]:
    result = vector(value, length=4, label="entity orientation")
    norm = math.sqrt(sum(component * component for component in result))
    if abs(norm - 1.0) > 1e-5:
        raise ValueError("entity orientation must be a unit quaternion")
    return result


def is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


__all__ = ["asset_path", "is_sha256", "positive_vector", "quaternion", "uuid_string", "vector"]
