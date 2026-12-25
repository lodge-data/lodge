"""Response-cache inputs of the time-series cohort summary read.

A cohort response is a function of the project's entity data (versioned by the
change log), of the cohort's summary sources (the source publications the packed
projection was built from, which the log does not see and the fence probe reads
in the same statement), and of the request.
Only a response built from a *fresh* projection is stored: a last-complete
projection served while a newer revision builds is labelled stale and must never
satisfy a request after the rebuild finishes.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from sqlalchemy import Row
from sqlmodel import Session

from backend.api.ontology.entity_batch_models import SnapshotBatchRequest
from backend.api.ontology.entity_cohort_projection import projection_disclosure
from backend.api.ontology.read_cache import ReadCacheLookup, open_lookup
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.read_cache.fence import FenceExtension
from backend.modules.ontology.timeseries import summary_sources
from backend.modules.permissions.data_access.caller_dependence import open_summary_and_profile_fence

COHORT_SURFACE = "ontology.timeseries_summary_cohort"
COHORT_PROJECTION_SURFACE = "ontology.timeseries_summary_cohort_projection"


def cohort_spec(request: Request, body: SnapshotBatchRequest) -> dict[str, Any]:
    """The whole validated request body plus every query parameter.

    ``model_dump`` carries every field of the request models, so a field added to
    them is part of the key without anyone mentioning it here. Filters combine
    with AND and a group's values are a set, so neither order is part of the
    request; property and window order is (it fixes the columns).
    """

    payload = body.model_dump(mode="json")
    if payload.get("cohort"):
        payload["cohort"]["prop"] = sorted(payload["cohort"]["prop"])
        payload["cohort"]["group_filters"] = {
            name: sorted(values)
            for name, values in sorted(payload["cohort"]["group_filters"].items())
        }
    return {"query": sorted(request.query_params.multi_items()), "body": payload}


def _summary_sources_fence(row: Row[Any]) -> str | None:
    return summary_sources.sources_fence(row.summary_sources_digest)


def _open_summary_inputs_fence(row: Row[Any]) -> str | None:
    return "open" if row.summary_inputs_open else None


def cohort_fence_extensions(tenant_id: uuid.UUID | None) -> tuple[FenceExtension, ...]:
    """What a cohort response depends on beyond the data version, for its fence probe.

    The one constructor the request path and the refresher share, so both compute
    the same fence. A further input of the cohort read joins the tuple.
    """

    return (
        FenceExtension(
            name="summary_sources",
            columns=summary_sources.FENCE_COLUMNS_SQL,
            parameters={"tenant_id": tenant_id, "branch_id": current_project_branch_id()},
            fence=_summary_sources_fence,
        ),
        FenceExtension(
            name="summary_inputs_open",
            columns="lodge_summary_inputs_open(:project_id) AS summary_inputs_open",
            parameters={},
            fence=_open_summary_inputs_fence,
        ),
    )


def cohort_replay(request: Request, body: SnapshotBatchRequest) -> dict[str, Any]:
    """The request as received, enough to validate and run it again with no caller."""

    return {
        "kind": "cohort",
        "query": [list(pair) for pair in request.query_params.multi_items()],
        "body": body.model_dump(mode="json"),
    }


def cohort_lookup(
    session: Session,
    request: Request,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    capabilities: frozenset[str],
    body: SnapshotBatchRequest,
) -> ReadCacheLookup:
    """Consult the cache for one cohort summary request."""

    assert body.cohort is not None
    return open_lookup(
        session,
        request,
        surface=COHORT_SURFACE,
        project_id=project_id,
        tenant_id=tenant_id,
        capabilities=capabilities,
        entity_type=body.cohort.entity_type,
        spec=lambda: cohort_spec(request, body),
        fence_extensions=cohort_fence_extensions(tenant_id),
        conditional=True,
        replay=lambda: cohort_replay(request, body),
        scoped_invariant_fence=lambda db: open_summary_and_profile_fence(db, project_id),
    )


def storable_cohort(result: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The surface and disclosure to store a cohort result under, or ``None``.

    Only a response built from a fresh projection is stored.
    """

    projection = result.get("summary_projection") or {}
    if projection.get("fresh") is not True or projection.get("revision") is None:
        return None
    if "summary_index" in result:
        # ``render_cohort_projection`` records these.
        return COHORT_PROJECTION_SURFACE, projection_disclosure(
            result["effective_limit"], result.get("summary_transitions")
        )
    return COHORT_SURFACE, {"entity_count": len(result["items"]), "cohort": True}


def respond_cohort(lookup: ReadCacheLookup, result: dict[str, Any]) -> Any:
    """The cohort result, stored only when it was built from a fresh projection."""

    storable = storable_cohort(result)
    if storable is None:
        return result
    surface, disclosure = storable
    return lookup.respond(result, surface=surface, disclosure=disclosure)


__all__ = [
    "COHORT_SURFACE",
    "cohort_fence_extensions",
    "cohort_lookup",
    "cohort_replay",
    "cohort_spec",
    "respond_cohort",
    "storable_cohort",
]
