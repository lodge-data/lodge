"""Reusable request slicing for API connectors.

Many SaaS and data APIs expose endpoints that cannot be fetched as one
unbounded request. The OpenAPI surface often represents those constraints
as optional query params with prose like "required if team is not provided."
This helper keeps that endpoint-specific knowledge declarative: a source
defines query params plus required fields/groups, and the planner expands
configured or discovered partition values into concrete request params.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RequestParam:
    config_key: str
    query_name: str


@dataclass(frozen=True)
class RequestPlanSpec:
    name: str
    params: tuple[RequestParam, ...] = ()
    required: tuple[str, ...] = ()
    required_any: tuple[tuple[str, ...], ...] = ()
    auto_discover: tuple[str, ...] = ()


@dataclass(frozen=True)
class RequestPartitionField:
    config_key: str
    list_key: str
    title: str
    discoverable: bool = False
    description: str | None = None


class RequestPlanError(ValueError):
    """Connector configuration cannot produce a legal request plan."""


DiscoveryCallback = Callable[
    [str, RequestPlanSpec, Mapping[str, tuple[Any, ...]], Any],
    Awaitable[Sequence[Any]],
]


def has_config_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return bool(value)
    return True


def config_field_list(fields: tuple[str, ...], *, conjunction: str) -> str:
    rendered = [f"config.{field}" for field in fields]
    if len(rendered) == 1:
        return rendered[0]
    if len(rendered) == 2:
        return f" {conjunction} ".join(rendered)
    return f"{', '.join(rendered[:-1])}, {conjunction} {rendered[-1]}"


def request_slicing_feature(
    *,
    streams: Sequence[RequestPlanSpec],
    default_streams: Sequence[str],
    partition_fields: Sequence[RequestPartitionField],
    stream_field: str = "streams",
    partition_field: str = "partitions",
    auto_partition_field: str | None = None,
    max_requests_field: str | None = None,
    max_records_field: str | None = None,
    advanced_fields: Sequence[str] = (),
    stream_titles: Mapping[str, str] | None = None,
    stream_table_names: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Return standardized UI metadata for connectors using RequestPlanner."""

    titles = stream_titles or {}
    table_names = stream_table_names or {}
    return {
        "enabled": True,
        "stream_field": stream_field,
        "default_streams": list(default_streams),
        "partition_field": partition_field,
        "auto_partition_field": auto_partition_field,
        "max_requests_field": max_requests_field,
        "max_records_field": max_records_field,
        "advanced_fields": list(advanced_fields),
        "partition_fields": [
            {
                "config_key": field.config_key,
                "list_key": field.list_key,
                "title": field.title,
                "discoverable": field.discoverable,
                **({"description": field.description} if field.description else {}),
            }
            for field in partition_fields
        ],
        "streams": [
            {
                "key": stream.name,
                "title": titles.get(stream.name, stream.name.replace("_", " ").title()),
                "table_name": table_names.get(stream.name),
                "params": [
                    {"config_key": param.config_key, "query_name": param.query_name}
                    for param in stream.params
                ],
                "required": list(stream.required),
                "required_any": [list(group) for group in stream.required_any],
                "auto_discover": list(stream.auto_discover),
            }
            for stream in streams
        ],
    }


def _non_empty_tuple(values: Sequence[Any]) -> tuple[Any, ...]:
    out: list[Any] = []
    seen: set[str] = set()
    for value in values:
        if not has_config_value(value):
            continue
        marker = json.dumps(value, sort_keys=True, default=str)
        if marker in seen:
            continue
        seen.add(marker)
        out.append(value)
    return tuple(out)


class RequestPlanner:
    """Expand connector config and discovery values into request params."""

    def __init__(
        self,
        *,
        config_values: Mapping[str, Any],
        list_config_keys: Mapping[str, str],
        max_requests: int,
        discover_values: DiscoveryCallback | None = None,
    ) -> None:
        self._config_values = config_values
        self._list_config_keys = list_config_keys
        self._max_requests = max_requests
        self._discover_values = discover_values

    async def build(self, spec: RequestPlanSpec, context: Any = None) -> list[dict[str, Any]]:
        field_values = self._configured_field_values(spec)

        for field in spec.required:
            if field not in field_values:
                discovered = await self._discover(field, spec, field_values, context)
                if discovered:
                    field_values[field] = discovered
                    continue
                fields = config_field_list((field,), conjunction="and")
                raise RequestPlanError(f"Stream {spec.name!r} requires {fields}")

        for group in spec.required_any:
            if any(field in field_values for field in group):
                continue
            discovered_field: str | None = None
            discovered_values: tuple[Any, ...] = ()
            for field in group:
                values = await self._discover(field, spec, field_values, context)
                if values:
                    discovered_field = field
                    discovered_values = values
                    break
            if discovered_field is None:
                fields = config_field_list(group, conjunction="or")
                raise RequestPlanError(f"Stream {spec.name!r} requires one of {fields}")
            field_values[discovered_field] = discovered_values

        plans = self._cartesian_params(spec, field_values)
        if len(plans) > self._max_requests:
            raise RequestPlanError(
                f"Stream {spec.name!r} would make {len(plans)} requests; "
                f"reduce partition values or raise config.max_requests_per_stream"
            )
        return plans

    def _configured_field_values(self, spec: RequestPlanSpec) -> dict[str, tuple[Any, ...]]:
        field_values: dict[str, tuple[Any, ...]] = {}
        for param in spec.params:
            list_key = self._list_config_keys.get(param.config_key)
            list_values = self._config_values.get(list_key) if list_key else None
            values = _non_empty_tuple(list_values) if isinstance(list_values, Sequence) else ()
            if not values:
                scalar = self._config_values.get(param.config_key)
                values = _non_empty_tuple((scalar,))
            if values:
                field_values[param.config_key] = values
        return field_values

    async def _discover(
        self,
        field: str,
        spec: RequestPlanSpec,
        field_values: Mapping[str, tuple[Any, ...]],
        context: Any,
    ) -> tuple[Any, ...]:
        if self._discover_values is None:
            return ()
        values = await self._discover_values(field, spec, field_values, context)
        return _non_empty_tuple(values)

    def _cartesian_params(
        self,
        spec: RequestPlanSpec,
        field_values: Mapping[str, tuple[Any, ...]],
    ) -> list[dict[str, Any]]:
        fields: list[tuple[RequestParam, tuple[Any, ...]]] = []
        for param in spec.params:
            values = field_values.get(param.config_key)
            if values:
                fields.append((param, values))
        if not fields:
            return [{}]

        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for values in itertools.product(*(item[1] for item in fields)):
            params = {
                param.query_name: value
                for (param, _), value in zip(fields, values, strict=True)
                if has_config_value(value)
            }
            marker = json.dumps(params, sort_keys=True, default=str)
            if marker in seen:
                continue
            seen.add(marker)
            out.append(params)
        return out or [{}]


__all__ = [
    "RequestPartitionField",
    "RequestParam",
    "RequestPlanError",
    "RequestPlanSpec",
    "RequestPlanner",
    "config_field_list",
    "has_config_value",
    "request_slicing_feature",
]
