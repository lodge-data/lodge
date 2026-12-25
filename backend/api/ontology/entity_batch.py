"""Batch time-series reads for many entities at once.

The route selects the visible subset of the requested ids through the same
visibility query as ``/entities/batch``, then answers for every visible entity
from one query. Hidden entities are omitted, never reported. The relationship
batch lives in ``entity_relationships_batch``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from threading import BoundedSemaphore, Lock
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.cohort_singleflight import wait_for_coalesced_cohort
from backend.api.ontology.entity_batch_models import (
    SnapshotBatchRequest,
)
from backend.api.ontology.entity_batch_visibility import timeseries_batch_entities
from backend.api.ontology.entity_cohort import read_timeseries_summary_cohort
from backend.api.ontology.entity_cohort_dispatch import dispatch_cohort
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_ref_reads import batch_ref_entries
from backend.api.ontology.entity_summary_budget import _lazy_summary_slot, _no_gate, _summary_budget
from backend.api.ontology.entity_summary_validation import validate_summary_request
from backend.api.ontology.read_budget import gateway_read_budget
from backend.api.ontology.timeseries_schemas import (
    SUMMARY_PROJECTION_RETRY_RESPONSE,
    TimeseriesSnapshotBatch,
)
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.ontology.timeseries import (
    TIMESERIES_ERROR_STATUS,
    TimeSeriesReadError,
    read_entities_timeseries_snapshot,
    visible_snapshot_values,
)
from backend.modules.ontology.timeseries.direct_owner_ids import list_direct_observation_owner_ids
from backend.modules.ontology.timeseries.history_batch import read_snapshot_histories
from backend.modules.ontology.timeseries.read_inputs import (
    load_timeseries_read_inputs,
    load_timeseries_refs,
)
from backend.modules.ontology.timeseries.source_ref_access import assert_shared_summary_current
from backend.modules.ontology.timeseries.summary import summarize_histories
from backend.modules.ontology.timeseries.summary_cache_read import summarize_cached_series
from backend.modules.ontology.timeseries.summary_projection_wait import (
    wait_for_cold_summary_projection,
)
from backend.modules.ontology.timeseries.summary_result_cache import (
    read_cached_summaries,
    summary_cache_context,
    summary_singleflight,
    write_cached_summaries,
)
from backend.modules.ontology.timeseries.summary_wire import encode_summary_items
from backend.modules.ontology.timeseries.visibility import (
    visible_timeseries_properties,
    visible_timeseries_property_names,
)

router = APIRouter()

_SUMMARY_SLOTS = BoundedSemaphore(2)
# A summary read waits this long for a slot before it is refused. Refusing at
# once turned an ordinary burst (one app session issues two summary reads at a
# time) into user-visible "busy" failures although a slot was seconds from
# free; a bounded wait queues the burst and still refuses real overload well
# inside the gateway's 60 s budget.
_SUMMARY_SLOT_WAIT_SECONDS = 10.0
# A waiting read holds a request thread from the shared pool, so the queue is
# bounded: beyond this many waiters per process a read is refused at once
# rather than starving unrelated endpoints of threads.
_SUMMARY_MAX_WAITERS = 8
_summary_waiters = 0
_summary_waiters_lock = Lock()


def _busy() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="Time-series summaries are busy; retry shortly.",
        headers={"Retry-After": "1"},
    )


def _acquire_summary_slot() -> bool:
    global _summary_waiters
    if _SUMMARY_SLOTS.acquire(blocking=False):
        return True
    with _summary_waiters_lock:
        if _summary_waiters >= _SUMMARY_MAX_WAITERS:
            return False
        _summary_waiters += 1
    try:
        return _SUMMARY_SLOTS.acquire(timeout=_SUMMARY_SLOT_WAIT_SECONDS)
    finally:
        with _summary_waiters_lock:
            _summary_waiters -= 1


@contextmanager
def _summary_slot() -> Iterator[None]:
    if not _acquire_summary_slot():
        raise _busy()
    try:
        yield
    finally:
        _SUMMARY_SLOTS.release()


MAX_SUMMARY_POINTS = 1_000_000


@router.post(
    "/entities/timeseries-snapshot/batch",
    response_model=documented(TimeseriesSnapshotBatch),
    responses={503: SUMMARY_PROJECTION_RETRY_RESPONSE},
)
@gateway_read_budget
@wait_for_coalesced_cohort
@wait_for_cold_summary_projection
def batch_entity_timeseries_snapshot(
    request: Request,
    body: SnapshotBatchRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> Response | dict[str, Any]:
    """Every visible timeline value of up to 500 entities at one instant."""

    if body.include_history and (not body.property_names or len(body.property_names) > 32):
        raise HTTPException(
            status_code=422, detail="Complete histories require 1-32 property_names."
        )

    summary = validate_summary_request(body)

    with ExitStack() as stack:
        # The slot bounds foreground summarization, the 93-113 s path. A read
        # answered from a packed projection or the summary cache takes none, so
        # warm traffic is never refused because cold work holds the slots.
        compute_gate = _lazy_summary_slot(stack, _summary_slot) if summary is not None else _no_gate
        session = stack.enter_context(get_session())
        authz = verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        if body.cohort is not None and summary is not None:
            return dispatch_cohort(
                session,
                stack,
                request=request,
                body=body,
                summary=summary,
                project_id=project_id,
                tenant_id=tenant_id,
                user=user,
                capabilities=authz.capabilities,
                compute_gate=compute_gate,
                summary_budget=_summary_budget,
                read=read_timeseries_summary_cohort,
            )
        if summary is not None:
            stack.enter_context(_summary_budget(session))
        refs, resolved_ids = (
            batch_ref_entries(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                entity_ids=body.entity_ids,
                include_all=True,
            )
            if body.entity_ids
            else ([], [])
        )
        entities, readable, summary_readable = timeseries_batch_entities(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=resolved_ids,
            has_summary=summary is not None,
            include_snapshot=body.include_snapshot,
        )
        property_names = frozenset(body.property_names or [])
        fast_summaries: dict[uuid.UUID, list[dict[str, Any]]] | None = None
        summary_fallback_ids: set[uuid.UUID] = set()
        raw_summaries: dict[uuid.UUID, list[dict[str, Any]]] = {}
        readable_names: dict[uuid.UUID, set[str]] = {}
        required = {summary.anchor_property, *summary.group_by} if summary is not None else set()
        if summary is not None and not body.include_snapshot:
            readable_names = visible_timeseries_property_names(
                session,
                entities=summary_readable,
                property_names=property_names,
                operation="aggregate",
            )
            direct_owner_ids = list_direct_observation_owner_ids(
                session,
                entity_ids=[entity.id for entity in summary_readable],
                tenant_id=tenant_id,
                project_id=project_id,
                property_names=property_names,
                start=summary.start,
                end=summary.end,
            )
            normalized_entities = [e for e in summary_readable if e.id not in direct_owner_ids]
            cache_context = summary_cache_context(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                branch_id=current_project_branch_id(),
                property_names=property_names,
                request=summary,
                allow_mixed_owners=True,
            )
            raw_summaries, missing_ids = read_cached_summaries(
                cache_context, [entity.id for entity in normalized_entities]
            )
            missing_set = set(missing_ids)
            missing_entities = [e for e in normalized_entities if e.id in missing_set]
            if missing_entities:
                compute_gate()
                with summary_singleflight(cache_context) as leader:
                    if not leader:
                        cached_after_wait, missing_after_wait = read_cached_summaries(
                            cache_context, [entity.id for entity in missing_entities]
                        )
                        raw_summaries.update(cached_after_wait)
                        missing_ids = missing_after_wait
                        missing_set = set(missing_ids)
                        missing_entities = [e for e in missing_entities if e.id in missing_set]
                    if missing_entities:
                        refs_by_entity = load_timeseries_refs(
                            session,
                            entities=missing_entities,
                            tenant_id=tenant_id,
                            property_names=property_names,
                        )
                        for entity in missing_entities:
                            refs_by_entity.setdefault(entity.id, [])
                        try:
                            computed = summarize_cached_series(
                                session, refs_by_owner=refs_by_entity, request=summary
                            )
                        except ValueError as exc:
                            raise HTTPException(status_code=422, detail=str(exc)) from exc
                        if computed is not None:
                            raw_summaries.update(computed)
                            summary_fallback_ids.update(set(missing_ids).difference(computed))
                            write_cached_summaries(
                                cache_context, computed, value_fields=summary.value_fields
                            )
                        else:
                            summary_fallback_ids.update(missing_ids)
            summary_fallback_ids.update(direct_owner_ids)
            if not summary_fallback_ids and len(raw_summaries) == len(normalized_entities):
                fast_summaries = {
                    entity.id: raw_summaries.get(entity.id, []) for entity in summary_readable
                }
        elif summary is not None:
            summary_fallback_ids.update(entity.id for entity in summary_readable)
        try:
            history_entities = readable
            if summary is not None and not body.include_snapshot and fast_summaries is None:
                history_entities = [
                    entity for entity in readable if entity.id in summary_fallback_ids
                ]
            if summary is not None and fast_summaries is None:
                compute_gate()
            read_inputs = (
                load_timeseries_read_inputs(
                    session,
                    entities=history_entities,
                    tenant_id=tenant_id,
                    property_names=property_names,
                    history_start=summary.start if summary is not None else None,
                    history_end=summary.end if summary is not None else None,
                )
                if fast_summaries is None and (body.include_history or summary is not None)
                else None
            )
            snapshots = (
                read_entities_timeseries_snapshot(
                    session,
                    entities=history_entities,
                    tenant_id=tenant_id,
                    as_of=body.as_of,
                    read_inputs=read_inputs,
                    property_names=(
                        frozenset(body.property_names) if body.property_names is not None else None
                    ),
                )
                if fast_summaries is None or body.include_snapshot
                else []
            )
            histories = (
                read_snapshot_histories(
                    session,
                    entities=history_entities,
                    snapshots=snapshots,
                    tenant_id=tenant_id,
                    property_names=property_names,
                    start=summary.start if summary is not None else None,
                    end=summary.end if summary is not None else None,
                    max_points=MAX_SUMMARY_POINTS if summary is not None else None,
                    read_inputs=read_inputs,
                    operation="aggregate" if summary is not None else "read",
                )
                if fast_summaries is None and (body.include_history or summary is not None)
                else None
            )
        except TimeSeriesReadError as exc:
            raise HTTPException(
                status_code=TIMESERIES_ERROR_STATUS.get(exc.kind, 500), detail=exc.detail
            ) from exc
        values = (
            visible_snapshot_values(session, entities=readable, snapshots=snapshots)
            if body.include_snapshot
            else {entity.id: [] for entity in readable}
        )
        visible_histories = (
            visible_timeseries_properties(
                session,
                entities=summary_readable if summary is not None else readable,
                properties=(
                    {entity.id: histories.get(entity.id, {}) for entity in summary_readable}
                    if summary is not None
                    else histories
                ),
                operation="aggregate" if summary is not None else "read",
            )
            if histories is not None
            else None
        )
        try:
            summaries = (
                fast_summaries
                if fast_summaries is not None
                else (
                    {
                        entity.id: (
                            summarize_histories(visible_histories.get(entity.id, {}), summary)
                            if entity.id in summary_fallback_ids
                            else raw_summaries.get(entity.id, [])
                        )
                        for entity in summary_readable
                    }
                    if visible_histories is not None and summary is not None
                    else {}
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if summary is not None and not body.include_snapshot:
            summaries = {
                entity.id: [
                    {
                        **item,
                        "values": {
                            name: value
                            for name, value in item["values"].items()
                            if name in readable_names.get(entity.id, {})
                        },
                    }
                    for item in summaries.get(entity.id, [])
                ]
                if required.issubset(readable_names.get(entity.id, {}))
                else []
                for entity in summary_readable
            }
        items = [
            {
                "entity_id": str(entity.id),
                "values": values.get(entity.id, []),
                **(
                    {"histories": visible_histories.get(entity.id, {})}
                    if visible_histories is not None and summary is None
                    else {}
                ),
                **({"summaries": summaries.get(entity.id, [])} if summary is not None else {}),
            }
            for entity in entities
        ]
        summary_format = None
        if summary is not None:
            items, summary_format = encode_summary_items(
                items, property_names=body.property_names or [], request=summary
            )
        if summary is not None and not body.include_snapshot:
            assert_shared_summary_current(session, project_id, cache_context)
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_entities",
            asset_id=project_id,
            details={"entity_count": len(items)},
        )
        return {
            "as_of": body.as_of,
            "items": items,
            **({"refs": refs} if body.entity_ids else {}),
            **({"summary_format": summary_format} if summary_format is not None else {}),
            **({"histories_complete": True} if body.include_history else {}),
            **(
                {
                    "summaries_complete": True,
                    "summary_window": {"start": summary.start, "end": summary.end},
                }
                if summary is not None
                else {}
            ),
        }


__all__ = ["router"]
