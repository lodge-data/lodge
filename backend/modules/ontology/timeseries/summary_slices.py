"""Split large cohort snapshots by one group dimension (see summary_subset)."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.modules.ontology.timeseries import summary_partition_store, summary_slice_cache
from backend.modules.ontology.timeseries.summary_cache_storage import (
    encode_payload,
    project_value_fields,
)
from backend.modules.ontology.timeseries.summary_projection_cache import (
    read_cached_cohort_projection,
    summary_shape_id,
)
from backend.modules.ontology.timeseries.summary_result_cache import SummaryCacheContext
from backend.modules.ontology.timeseries.summary_subset_index import ShapeDescription
from backend.modules.ontology.timeseries.summary_subset_proof import (
    proof_requested,
    source_uniqueness,
)

logger = logging.getLogger(__name__)

#: Below this a whole snapshot decodes in a few milliseconds.
PARTITION_MIN_CELLS = 20_000
#: Distinct values of the slicing dimension beyond which a shape stays unsliced.
PARTITION_MAX_VALUES = 20_000


def partition_dimension(group_by: Sequence[str], pinned: Iterable[str]) -> str | None:
    """The dimension a shape is sliced by: its first grouping the shape's own filters leave open.

    A dimension the shape's filters pin to a few values cannot narrow a read much;
    one they leave open (a team, a player) is what narrower reads restrict.
    """

    fixed = set(pinned)
    return next((name for name in group_by if name not in fixed), None)


def slice_key(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def build_slices(
    summaries: Mapping[uuid.UUID, list[dict[str, Any]]], dimension: str
) -> dict[str, bytes] | None:
    """Encode each group value's rows, or ``None`` when there are too many values.

    A row is stored as ``[owner id, position in the owner's rows, row]`` so slices
    merge back into the order the shape holds.
    """

    slices: dict[str, list[list[Any]]] = {}
    for owner_id, rows in summaries.items():
        for position, row in enumerate(rows):
            group = row.get("group") if isinstance(row, dict) else None
            if not isinstance(group, dict):
                continue
            slices.setdefault(slice_key(group.get(dimension)), []).append(
                [str(owner_id), position, row]
            )
            if len(slices) > PARTITION_MAX_VALUES:
                return None
    return {value: encode_payload(items) for value, items in slices.items()}


def _as_stored(
    summaries: Mapping[uuid.UUID, list[dict[str, Any]]], shape: ShapeDescription
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """The rows as the snapshot holds them: cut to the shape's value fields."""

    return {
        owner_id: project_value_fields(rows, shape.request.value_fields)
        for owner_id, rows in summaries.items()
    }


def publish_slices(
    session: Session,
    context: SummaryCacheContext,
    shape: ShapeDescription,
    summaries: Mapping[uuid.UUID, list[dict[str, Any]]],
) -> None:
    """Replace the shape's slices with this revision's, when it is large enough to slice.

    Slices are a latency cache: a failure leaves the snapshot as the only source and
    is logged, never raised into the refresh.
    """

    if not context.stable_prefix or context.revision is None or context.project_id is None:
        return
    shape_id = summary_shape_id(context.stable_prefix, shape.branch_id)
    dimension = partition_dimension(shape.request.group_by, shape.group_filters)
    cells = sum(len(rows) for rows in summaries.values()) * len(shape.property_names)
    slices = (
        build_slices(_as_stored(summaries, shape), dimension)
        if dimension is not None and cells >= PARTITION_MIN_CELLS
        else None
    )
    client = summary_slice_cache.cache_client() if context.open_inputs else None
    if (
        client is not None
        and proof_requested(client, context)
        and source_uniqueness(client, context) is True
    ):
        summary_slice_cache.publish(context, dimension or "", slices or {})
    try:
        summary_partition_store.replace(
            session,
            shape_id=shape_id,
            project_id=context.project_id,
            tenant_id=context.tenant_id,
            revision=context.revision,
            dimension=dimension if slices is not None and dimension else "",
            payloads=slices or {},
        )
    except SQLAlchemyError as exc:
        session.rollback()
        logger.warning("Summary projection slices could not be published: %s", exc)


def ensure_slices(session: Session, context: SummaryCacheContext, shape: ShapeDescription) -> None:
    """Slice a current snapshot that has no slices yet, so shapes built before slicing converge."""

    if context.revision is None or not context.stable_prefix:
        return
    shape_id = summary_shape_id(context.stable_prefix, shape.branch_id)
    try:
        if summary_partition_store.revision_of(session, shape_id) == context.revision:
            if (
                context.open_inputs
                and proof_requested(summary_slice_cache.cache_client(), context)
                and source_uniqueness(summary_slice_cache.cache_client(), context) is True
                and summary_slice_cache.should_backfill(context)
            ):
                current = read_cached_cohort_projection(context, session=session)
                if current is not None and current.fresh:
                    dimension = partition_dimension(shape.request.group_by, shape.group_filters)
                    cells = sum(len(rows) for rows in current.summaries.values()) * len(
                        shape.property_names
                    )
                    payloads = (
                        build_slices(_as_stored(current.summaries, shape), dimension)
                        if dimension and cells >= PARTITION_MIN_CELLS
                        else None
                    )
                    summary_slice_cache.publish(context, dimension or "", payloads or {})
            return
    except SQLAlchemyError as exc:
        session.rollback()
        logger.warning("Summary projection slices could not be checked: %s", exc)
        return
    current = read_cached_cohort_projection(context, session=session)
    if current is not None and current.fresh:
        publish_slices(session, context, shape, current.summaries)


__all__ = [
    "PARTITION_MAX_VALUES",
    "PARTITION_MIN_CELLS",
    "build_slices",
    "ensure_slices",
    "partition_dimension",
    "publish_slices",
    "slice_key",
]
