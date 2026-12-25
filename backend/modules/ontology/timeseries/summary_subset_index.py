"""Registry index of cohort shapes that can serve narrower reads (see summary_subset)."""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import redis

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest

logger = logging.getLogger(__name__)

REGISTRY_PREFIX = "ontology:timeseries-summary:v12:registered"
LAST_READ_INDEX = f"{REGISTRY_PREFIX}:last-read"
_INDEX_PREFIX = "ontology:timeseries-summary:v12:supersets"
_MAX_WINDOW_INDEX_SCAN = 1024

Filters = dict[str, list[str]]


@dataclass(frozen=True)
class ShapeDescription:
    """What a shape's identity is made of, from a registration or a read."""

    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    branch_id: uuid.UUID | None
    property_names: frozenset[str]
    request: HistorySummaryRequest
    group_filters: Filters
    shape_dimensions: dict[str, Any]

    @property
    def family(self) -> str | None:
        """Identity of everything two shapes must share for one to serve the other."""

        projection = self.request.projection
        if projection is not None and not self.request.windows:
            return None
        request = self.request
        window_identity = (
            {"projection": projection.shape_key()}
            if projection is not None
            else {
                "start": request.start.isoformat(),
                "end": request.end.isoformat(),
                "windows": [window.model_dump(mode="json") for window in request.windows],
            }
        )
        return hashlib.sha256(
            json.dumps(
                {
                    "tenant": str(self.tenant_id) if self.tenant_id is not None else None,
                    "project": str(self.project_id),
                    "branch": str(self.branch_id) if self.branch_id is not None else None,
                    **window_identity,
                    "anchor": request.anchor_property,
                    "groups": request.group_by,
                    "timestamp_mode": request.timestamp_mode,
                    "include_source_refs": request.include_source_refs,
                    "dimensions": {
                        name: value
                        for name, value in self.shape_dimensions.items()
                        if name != "cohort_group_filters"
                    },
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

    @property
    def entry(self) -> dict[str, Any]:
        """The compact record a bucket keeps for matching."""

        fields = self.request.value_fields
        return {
            "f": {name: sorted(set(values)) for name, values in sorted(self.group_filters.items())},
            "p": sorted(self.property_names),
            "v": sorted(set(fields)) if fields is not None else None,
        }


def _bucket(family: str, dimensions: Iterable[str]) -> str:
    return f"{_INDEX_PREFIX}:{family}:{','.join(sorted(dimensions))}"


def index_shape(
    client: redis.Redis, shape_id: str, shape: ShapeDescription, *, ttl_seconds: int
) -> None:
    """Record a registered shape where a narrower read can find it."""

    family = shape.family
    if family is None:
        return
    key = _bucket(family, shape.group_filters)
    try:
        pipeline = client.pipeline(transaction=False)
        pipeline.hset(key, shape_id, json.dumps(shape.entry, separators=(",", ":")))
        pipeline.expire(key, ttl_seconds)
        pipeline.execute()
    except redis.RedisError as exc:
        logger.warning("Summary projection superset index skipped: %s", exc)


def index_projection_shapes(
    client: redis.Redis, shapes: Sequence[tuple[str, ShapeDescription]], *, ttl_seconds: int
) -> None:
    """Backfill projection families from one bounded registry sweep."""
    try:
        pipeline = client.pipeline(transaction=False)
        for shape_id, shape in shapes:
            family = shape.family
            if shape.request.projection is None or family is None:
                continue
            key = _bucket(family, shape.group_filters)
            pipeline.hset(key, shape_id, json.dumps(shape.entry, separators=(",", ":")))
            pipeline.expire(key, ttl_seconds)
        pipeline.execute()
    except redis.RedisError as exc:
        logger.warning("Summary projection window index skipped: %s", exc)


def unindex_shape(client: redis.Redis, shape_id: str, shape: ShapeDescription) -> None:
    family = shape.family
    if family is not None:
        client.hdel(_bucket(family, shape.group_filters), shape_id)


def entry_serves(
    entry: Mapping[str, Any], *, filters: Mapping[str, Sequence[str]], read: ShapeDescription
) -> bool:
    """Whether the registered shape described by ``entry`` can serve the read."""

    stored_filters = entry["f"]
    if any(
        name not in filters or not set(filters[name]) <= set(values)
        for name, values in stored_filters.items()
    ):
        return False
    properties = set(entry["p"])
    needed = {read.request.anchor_property, *read.request.group_by}
    if not read.property_names <= properties or not needed <= read.property_names:
        return False
    stored_fields, wanted_fields = entry["v"], read.request.value_fields
    return stored_fields is None or (
        wanted_fields is not None and set(wanted_fields) <= set(stored_fields)
    )


def _preference(item: tuple[str, Mapping[str, Any]]) -> tuple[int, int, int, str]:
    """Narrowest first: most filtered dimensions, fewest filter values, fewest properties."""

    shape_id, entry = item
    return (
        -len(entry["f"]),
        sum(len(values) for values in entry["f"].values()),
        len(entry["p"]),
        shape_id,
    )


def find_supersets(
    client: redis.Redis, read: ShapeDescription, *, exclude_shape_id: str
) -> list[tuple[str, dict[str, Any]]]:
    """Registered shapes that can serve ``read``, best first."""

    family = read.family
    if family is None or read.request.projection is not None or not read.group_filters:
        return []
    names = sorted(read.group_filters)
    buckets = [
        _bucket(family, combination)
        for size in range(len(names) + 1)
        for combination in itertools.combinations(names, size)
    ]
    pipeline = client.pipeline(transaction=False)
    for bucket in buckets:
        pipeline.hgetall(bucket)
    found: list[tuple[str, dict[str, Any]]] = []
    for stored in pipeline.execute():
        for raw_id, raw_entry in stored.items():
            shape_id = raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
            if shape_id == exclude_shape_id:
                continue
            try:
                entry = json.loads(raw_entry)
            except (json.JSONDecodeError, TypeError):
                continue
            if entry_serves(entry, filters=read.group_filters, read=read):
                found.append((shape_id, entry))
    return sorted(found, key=_preference)


def find_window_candidates(client: redis.Redis, read: ShapeDescription) -> list[str]:
    """Find projection shapes with exactly the same non-window inputs."""
    family = read.family
    if family is None or read.request.projection is None:
        return []
    expected = read.entry
    found = []
    entries = client.hscan_iter(_bucket(family, read.group_filters), count=128)
    for position, (raw_id, raw_entry) in enumerate(entries):
        if position >= _MAX_WINDOW_INDEX_SCAN:
            break
        try:
            if json.loads(raw_entry) == expected:
                found.append(raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id))
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
            continue
    return sorted(found)


__all__ = [
    "Filters",
    "LAST_READ_INDEX",
    "REGISTRY_PREFIX",
    "ShapeDescription",
    "entry_serves",
    "find_supersets",
    "find_window_candidates",
    "index_projection_shapes",
    "index_shape",
    "unindex_shape",
]
