"""Dispatch and coalesce an already-authorized cohort response."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import ExitStack
from typing import Any

from fastapi import Request, Response
from sqlmodel import Session

from backend.api.ontology.cohort_render_cache import after_response, read_render, render_key
from backend.api.ontology.cohort_singleflight import serve_coalesced_cohort
from backend.api.ontology.cohort_visibility_cache import visibility_cache_scope
from backend.api.ontology.entity_batch_models import SnapshotBatchRequest
from backend.api.ontology.entity_cohort_cache import cohort_lookup, storable_cohort
from backend.api.ontology.entity_read_recorder import UserReadRecorder
from backend.core.auth.base import AuthUser
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_read_activity import (
    record_response_shapes,
    touch_cached_shape,
)


def dispatch_cohort(
    session: Session,
    stack: ExitStack,
    *,
    request: Request,
    body: SnapshotBatchRequest,
    summary: HistorySummaryRequest,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    user: AuthUser,
    capabilities: frozenset[str],
    compute_gate: Callable[[], None],
    summary_budget: Callable[..., Any],
    read: Callable[..., dict[str, Any]],
) -> Response | dict[str, Any]:
    recorder = UserReadRecorder(request, user, project_id)
    lookup = cohort_lookup(
        session,
        request,
        project_id=project_id,
        tenant_id=tenant_id,
        capabilities=capabilities,
        body=body,
    )

    def record(surface: str, details: dict[str, Any]) -> None:
        recorder(session, surface=surface, details=details)

    # Older response entries have no association yet. Recompute once to bind
    # them to the underlying summary before treating later hits as activity.
    if lookup.response is not None and touch_cached_shape(lookup.identity) is False:
        lookup.response = None
    key = (
        render_key(
            lookup,
            request,
            body,
            project_id=project_id,
            tenant_id=tenant_id,
            capabilities=capabilities,
        )
        if lookup.response is None
        else None
    )
    if key is not None:
        cached = read_render(key, body.as_of)
        if (
            cached is not None
            and touch_cached_shape(key.identity, mirror_identity=lookup.identity) is not False
        ):
            disclosure = storable_cohort(cached)
            assert disclosure is not None
            record(*disclosure)
            response = lookup.respond(
                cached, surface=disclosure[0], disclosure=disclosure[1], persist=False
            )
            assert isinstance(response, Response)
            after_response(response, key, publish=False)
            return response

    computed: dict[str, Any] | None = None

    def compute() -> dict[str, Any]:
        nonlocal computed
        stack.enter_context(summary_budget(session))
        with visibility_cache_scope(
            lookup,
            project_id=project_id,
            tenant_id=tenant_id,
            capabilities=capabilities,
            cohort=body.cohort,
        ):
            with record_response_shapes([lookup.identity, key.identity if key else ""]):
                computed = read(
                    session=session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    recorder=recorder,
                    cohort=body.cohort,
                    summary=summary,
                    as_of=body.as_of,
                    property_names=body.property_names or [],
                    compute_gate=compute_gate,
                )
            return computed

    response = serve_coalesced_cohort(lookup, record=record, compute=compute)
    if (
        key is not None
        and computed is not None
        and "summary_index" in computed
        and storable_cohort(computed) is not None
    ):
        assert isinstance(response, Response)
        after_response(response, key, publish=True)
    return response
