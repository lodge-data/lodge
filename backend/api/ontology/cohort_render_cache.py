"""Share a fenced aggregate rendering across its informational as-of timestamps."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zlib import decompressobj
from zlib import error as ZlibError

from fastapi import Request, Response
from starlette.background import BackgroundTasks

from backend.api.ontology.entity_batch_models import SnapshotBatchRequest
from backend.api.ontology.entity_cohort_cache import cohort_spec, storable_cohort
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.core.middleware.principal_context import get_access_principal
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.read_cache.fence import capability_class
from backend.modules.ontology.read_cache.identity import request_identity, response_etag

_MAX_BODY_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class RenderKey:
    identity: str
    fence: str


def render_key(
    lookup: ReadCacheLookup,
    request: Request,
    body: SnapshotBatchRequest,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    capabilities: frozenset[str],
) -> RenderKey | None:
    principal = get_access_principal()
    if (
        not lookup.cacheable
        or not lookup.fence
        or principal is None
        or body.include_history
        or body.history_summary is None
        or body.history_summary.projection is None
    ):
        return None
    spec = cohort_spec(request, body)
    # A projection has no snapshot; as_of is only echoed in its response.
    del spec["body"]["as_of"]
    # Projection responses contain aggregates, not property-ordered columns.
    # Keep duplicates and all other request fields distinct.
    if not body.include_snapshot and body.property_names is not None:
        spec["body"]["property_names"] = sorted(body.property_names)
    spec["principal_kind"] = principal.kind
    return RenderKey(
        identity=request_identity(
            surface="ontology.cohort_projection_render",
            project_id=project_id,
            tenant_id=tenant_id,
            branch_id=current_project_branch_id(),
            capability_class=capability_class(capabilities),
            spec=spec,
        ),
        fence=lookup.fence,
    )


def read_render(key: RenderKey, as_of: datetime) -> dict[str, Any] | None:
    entry = store.read_entry(key.identity, key.fence)
    if entry is None:
        return None
    try:
        decoder = decompressobj(wbits=31)
        body = decoder.decompress(entry.gzip_body, _MAX_BODY_BYTES + 1)
        if len(body) > _MAX_BODY_BYTES or not decoder.eof or decoder.unused_data:
            return None
        result = json.loads(body)
        if (
            not isinstance(result, dict)
            or "summary_index" not in result
            or storable_cohort(result) is None
        ):
            return None
        result["as_of"] = as_of
        return result
    except (ValueError, TypeError, KeyError, AttributeError, ZlibError):
        return None


def after_response(response: Response, key: RenderKey, *, publish: bool) -> None:
    """Write or touch a bounded entry after the response has been sent."""
    tasks = BackgroundTasks()
    if response.background is not None:
        tasks.add_task(response.background)
    if publish and len(response.body) <= _MAX_BODY_BYTES:
        tasks.add_task(_publish, key, bytes(response.body))
    elif not publish and store.touch_due(key.identity):
        tasks.add_task(store.touch, key.identity)
    response.background = tasks


def _publish(key: RenderKey, body: bytes) -> None:
    store.write_entry(
        identity=key.identity,
        fence=key.fence,
        etag=response_etag(key.identity, key.fence),
        details={"surface": "ontology.cohort_projection_render"},
        gzip_body=store.compress(body),
        recent=True,
    )
