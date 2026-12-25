"""Config and credential normalization for college sports data connectors."""

from __future__ import annotations

from typing import Any, Optional

from backend.core.connectors.sources.college_sports_data.contracts import (
    _MAX_DEFAULT_RECORDS,
    _MAX_REQUESTS_PER_STREAM,
    _PARTITION_ALIASES,
    CollegeSportsDataConfigError,
    CollegeSportsStreamSpec,
)


def _normalize_api_key(credentials: dict[str, Any]) -> str:
    raw = credentials.get("api_key")
    if not isinstance(raw, str) or not raw.strip():
        raise CollegeSportsDataConfigError("credentials.api_key is required")
    token = raw.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise CollegeSportsDataConfigError("credentials.api_key is required")
    return token


def _normalize_year(
    value: Any,
    *,
    field: str,
    minimum: int = 1869,
    maximum: int = 2100,
) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool):
        raise CollegeSportsDataConfigError(f"{field} must be a four-digit year")
    try:
        year = int(value)
    except (TypeError, ValueError) as exc:
        raise CollegeSportsDataConfigError(f"{field} must be a four-digit year") from exc
    if year < minimum or year > maximum:
        raise CollegeSportsDataConfigError(f"{field} must be between {minimum} and {maximum}")
    return year


def _optional_int(config: dict[str, Any], key: str) -> Optional[int]:
    raw = config.get(key)
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise CollegeSportsDataConfigError(f"config.{key} must be an integer")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise CollegeSportsDataConfigError(f"config.{key} must be an integer") from exc


def _optional_float(config: dict[str, Any], key: str) -> Optional[float]:
    raw = config.get(key)
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise CollegeSportsDataConfigError(f"config.{key} must be a number")
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise CollegeSportsDataConfigError(f"config.{key} must be a number") from exc


def _optional_bool(config: dict[str, Any], key: str) -> Optional[bool]:
    raw = config.get(key)
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
    raise CollegeSportsDataConfigError(f"config.{key} must be a boolean")


def _optional_str(config: dict[str, Any], key: str) -> Optional[str]:
    raw = config.get(key)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise CollegeSportsDataConfigError(f"config.{key} must be a string")
    value = raw.strip()
    return value or None


def _optional_enum(config: dict[str, Any], key: str, allowed: tuple[str, ...]) -> Optional[str]:
    value = _optional_str(config, key)
    if value is None:
        return None
    normalized = value.lower()
    canonical = {item.lower(): item for item in allowed}
    if normalized not in canonical:
        raise CollegeSportsDataConfigError(f"config.{key} must be one of {', '.join(allowed)}")
    return canonical[normalized]


def _raw_partition_values(config: dict[str, Any], key: str) -> list[Any]:
    raw = config.get(key)
    if raw in (None, ""):
        partitions = config.get("partitions")
        if isinstance(partitions, dict):
            raw = partitions.get(_PARTITION_ALIASES.get(key, key))
    if raw in (None, ""):
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        return [item.strip() for item in raw.split(",") if item.strip()]
    return [raw]


def _optional_int_values(
    config: dict[str, Any],
    key: str,
    *,
    field: str,
    minimum: int,
    maximum: int,
) -> tuple[int, ...]:
    values: list[int] = []
    seen: set[int] = set()
    for raw in _raw_partition_values(config, key):
        if raw in (None, ""):
            continue
        if isinstance(raw, bool):
            raise CollegeSportsDataConfigError(f"{field} must contain integers")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise CollegeSportsDataConfigError(f"{field} must contain integers") from exc
        if value < minimum or value > maximum:
            raise CollegeSportsDataConfigError(
                f"{field} values must be between {minimum} and {maximum}"
            )
        if value not in seen:
            seen.add(value)
            values.append(value)
    return tuple(values)


def _optional_str_values(config: dict[str, Any], key: str, *, field: str) -> tuple[str, ...]:
    values: list[str] = []
    seen: set[str] = set()
    for raw in _raw_partition_values(config, key):
        if raw is None:
            continue
        if not isinstance(raw, str):
            raise CollegeSportsDataConfigError(f"{field} must contain strings")
        value = raw.strip()
        if not value or value in seen:
            continue
        seen.add(value)
        values.append(value)
    return tuple(values)


def _normalize_max_records(config: dict[str, Any]) -> int:
    raw = config.get("max_records_per_stream")
    if raw is None or raw == "":
        return _MAX_DEFAULT_RECORDS
    if isinstance(raw, bool):
        raise CollegeSportsDataConfigError("config.max_records_per_stream must be an integer")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise CollegeSportsDataConfigError(
            "config.max_records_per_stream must be an integer"
        ) from exc
    if value < 1 or value > 50_000:
        raise CollegeSportsDataConfigError(
            "config.max_records_per_stream must be between 1 and 50000"
        )
    return value


def _normalize_max_requests(config: dict[str, Any]) -> int:
    raw = config.get("max_requests_per_stream")
    if raw is None or raw == "":
        return _MAX_REQUESTS_PER_STREAM
    if isinstance(raw, bool):
        raise CollegeSportsDataConfigError("config.max_requests_per_stream must be an integer")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise CollegeSportsDataConfigError(
            "config.max_requests_per_stream must be an integer"
        ) from exc
    if value < 1 or value > 2_000:
        raise CollegeSportsDataConfigError(
            "config.max_requests_per_stream must be between 1 and 2000"
        )
    return value


def _normalize_bool_default(config: dict[str, Any], key: str, *, default: bool) -> bool:
    value = _optional_bool(config, key)
    return default if value is None else value


def _normalize_stream_keys(
    config: dict[str, Any],
    *,
    default_streams: tuple[str, ...],
    stream_defs: dict[str, CollegeSportsStreamSpec],
) -> list[str]:
    raw = config.get("streams")
    if raw in (None, ""):
        keys = list(default_streams)
    elif not isinstance(raw, list) or not raw:
        raise CollegeSportsDataConfigError(
            "config.streams must be a non-empty list of stream names"
        )
    else:
        keys = []
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise CollegeSportsDataConfigError(
                    "config.streams must contain non-empty stream names"
                )
            key = item.strip()
            if key not in stream_defs:
                allowed = ", ".join(sorted(stream_defs))
                raise CollegeSportsDataConfigError(
                    f"Unsupported stream {key!r}; expected one of: {allowed}"
                )
            if key not in keys:
                keys.append(key)

    return keys
