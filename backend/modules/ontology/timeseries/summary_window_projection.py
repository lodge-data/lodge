"""Reuse a fresh multi-window projection for an exact subset of its windows."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, cast

import redis
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_cached_types import CachedCohortIndex
from backend.modules.ontology.timeseries.summary_descriptor import (
    parse_descriptor,
    shape_description,
)
from backend.modules.ontology.timeseries.summary_projection_cache import read_cached_cohort_index
from backend.modules.ontology.timeseries.summary_result_cache import (
    SummaryCacheContext,
    context_for_shape,
)
from backend.modules.ontology.timeseries.summary_snapshot_store import summary_shape_id
from backend.modules.ontology.timeseries.summary_subset_index import (
    REGISTRY_PREFIX,
    ShapeDescription,
    find_window_candidates,
    index_projection_shapes,
)

logger = logging.getLogger(__name__)
_MAX_SNAPSHOT_READS = 4


def cohort_shape_dimensions(cohort: Any, property_filters: list[Any]) -> dict[str, Any]:
    """Normalize the governed cohort inputs used by every summary shape."""
    return {
        "cohort_entity_type": cohort.entity_type,
        "cohort_property_filters": sorted(
            (
                {"key": item.key, "op": item.op, "values": sorted(item.values)}
                for item in property_filters
            ),
            key=lambda item: (item["key"], item["op"], item["values"]),
        ),
        "cohort_group_filters": {
            name: sorted(values) for name, values in sorted(cohort.group_filters.items())
        },
    }


def _descriptor_key(shape_id: str) -> str:
    return f"{REGISTRY_PREFIX}:{shape_id}"


def backfill_window_index(descriptors: list[dict[str, Any]]) -> None:
    """Index eligible existing shapes in one bounded scheduler batch."""
    from backend.modules.ontology.timeseries.summary_projection import (
        _REGISTRY_TTL_SECONDS,
        _client,
    )

    shapes = []
    for descriptor in descriptors:
        shape_id = descriptor.get("_shape_id")
        if not isinstance(shape_id, str) or descriptor.get("open_inputs") is not True:
            continue
        try:
            shape = shape_description(parse_descriptor(descriptor))
            if shape.request.projection is not None and shape.family is not None:
                shapes.append((shape_id, shape))
        except (KeyError, TypeError, ValueError):
            continue
    if shapes:
        try:
            index_projection_shapes(_client(), shapes, ttl_seconds=_REGISTRY_TTL_SECONDS)
        except (OSError, RuntimeError, redis.RedisError) as exc:
            logger.warning("Summary projection window index unavailable: %s", exc)


def _covers(broad: HistorySummaryRequest, narrow: HistorySummaryRequest) -> bool:
    """Require identical source-discovery envelopes and matching named windows."""
    # Discovery selects source records by their anchor's overlap with the
    # request envelope. A wider envelope can include another source for the
    # same owner, changing group and transition values inside the window.
    if (
        broad.start != narrow.start
        or broad.end != narrow.end
        or len(broad.windows) <= len(narrow.windows)
    ):
        return False
    windows = {window.key: window for window in broad.windows}
    return all(windows.get(window.key) == window for window in narrow.windows)


def _slice_index(
    index: CachedCohortIndex, request: HistorySummaryRequest
) -> CachedCohortIndex | None:
    if set(index.index) != {"owners"}:
        return None
    owners = index.index.get("owners")
    if not isinstance(owners, dict):
        return None
    keys = {window.key for window in request.windows}
    transitions = request.transitions
    fields = {"groups", "observation_count"}
    if transitions is not None:
        fields.add("members")
    sliced = {}
    for owner_id, windows in owners.items():
        if not isinstance(windows, dict):
            return None
        selected = {key: value for key, value in windows.items() if key in keys}
        for value in selected.values():
            if not isinstance(value, dict) or set(value) != fields:
                return None
            groups, count = value["groups"], value["observation_count"]
            if (
                not isinstance(groups, list)
                or any(not isinstance(group, str) for group in groups)
                or type(count) is not int
                or count < 0
            ):
                return None
            if transitions is not None:
                members = value["members"]
                if not isinstance(members, list) or any(
                    not isinstance(member, list)
                    or len(member) != 4
                    or not isinstance(member[3], list)
                    or len(member[3]) != len(transitions.values)
                    for member in members
                ):
                    return None
        if selected:
            sliced[owner_id] = selected
    return CachedCohortIndex({"owners": sliced}, index.revision, True)


def read_window_projection(
    session: Session,
    context: SummaryCacheContext | None,
    request: HistorySummaryRequest,
    property_names: list[str],
    shape_dimensions: dict[str, Any],
) -> CachedCohortIndex | None:
    """Serve a narrower projection only from a current, matching open-input shape."""
    if (
        context is None
        or context.read_only
        or not context.open_inputs
        or context.stable_prefix is None
        or context.project_id is None
        or context.revision is None
        or request.projection is None
        or not request.windows
    ):
        return None
    filters = shape_dimensions.get("cohort_group_filters", {})
    if not isinstance(filters, dict):
        return None
    read = ShapeDescription(
        tenant_id=context.tenant_id,
        project_id=context.project_id,
        branch_id=current_project_branch_id(),
        property_names=frozenset(property_names),
        request=request,
        group_filters=filters,
        shape_dimensions=shape_dimensions,
    )
    from backend.modules.ontology.timeseries.summary_projection import (
        _LAST_READ_INDEX,
        _REGISTRY_TTL_SECONDS,
        _client,
    )

    try:
        client = _client()
        ids = find_window_candidates(client, read)
        if not ids:
            return None
        values = cast(list[Any], client.mget([_descriptor_key(shape_id) for shape_id in ids]))
        candidates = []
        for shape_id, raw in zip(ids, values, strict=True):
            try:
                descriptor = json.loads(raw) if raw is not None else None
                if not isinstance(descriptor, dict) or descriptor.get("_shape_id") != shape_id:
                    continue
                if descriptor.get("open_inputs") is not True:
                    continue
                parsed = parse_descriptor(descriptor)
                shape = shape_description(parsed)
                if (
                    shape.family != read.family
                    or shape.entry != read.entry
                    or shape.shape_dimensions != shape_dimensions
                ):
                    continue
                if _covers(shape.request, request):
                    candidates.append((len(shape.request.windows), shape_id, shape))
            except (KeyError, TypeError, ValueError, UnicodeDecodeError):
                continue
        for _, shape_id, shape in sorted(candidates, key=lambda item: (item[0], item[1]))[
            :_MAX_SNAPSHOT_READS
        ]:
            broad_context = context_for_shape(
                context,
                property_names=shape.property_names,
                request=shape.request,
                shape_dimensions=shape.shape_dimensions,
            )
            if (
                broad_context.stable_prefix is None
                or summary_shape_id(broad_context.stable_prefix, read.branch_id) != shape_id
            ):
                continue
            index = read_cached_cohort_index(broad_context, session=session)
            if index is None or not index.fresh or index.revision != context.revision:
                continue
            result = _slice_index(index, request)
            if result is None:
                continue
            # A narrow read keeps the backing descriptor warm, without reviving
            # a shape that a concurrent collector already removed.
            pipeline = client.pipeline(transaction=False)
            pipeline.zadd(_LAST_READ_INDEX, {shape_id: time.time()}, xx=True)
            pipeline.expire(_descriptor_key(shape_id), _REGISTRY_TTL_SECONDS)
            pipeline.execute()
            from backend.modules.ontology.timeseries.summary_read_activity import note_shape

            note_shape(shape_id)
            return result
    except (OSError, redis.RedisError, TypeError, ValueError) as exc:
        logger.warning("Summary projection window reuse unavailable: %s", exc)
    return None


__all__ = ["backfill_window_index", "cohort_shape_dimensions", "read_window_projection"]
