"""List/read routes for ontology projection runs.

The list is keyset-paginated (``cursor`` = base64 of ``started_at|id``) and
returns LEAN items: a stage->status map, stamped-or-live counts, the funnel
integers, and no metadata/proof/stage-detail JSON. ``summary``/``groups``/
``total`` are computed on the first page only. The full heavy shape (stages
with details, proof coverage, metadata JSON, failure samples) moved to
``GET /admin/ontology/projection-runs/{run_id}``.

Count aggregation lives in ``counts.py``, row -> read-model serialization in
``serializers.py``, and cursor encode/decode in ``cursor.py``.
"""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, Query
from sqlalchemy import func, tuple_
from sqlalchemy.orm import defer
from sqlmodel import col, select

from backend.api.admin_ontology.projection_runs.base import router
from backend.api.admin_ontology.projection_runs.common import (
    apply_filters,
    normalize_asset_kind,
    projection_run_or_404,
    status_counts,
)
from backend.api.admin_ontology.projection_runs.contracts import (
    ProjectionRunCountsRead,
    ProjectionRunFilters,
    ProjectionRunListRead,
    ProjectionRunObservabilityRead,
    ProjectionRunSummaryRead,
)
from backend.api.admin_ontology.projection_runs.counts import counts_by_run, counts_for_rows
from backend.api.admin_ontology.projection_runs.cursor import (
    decode_projection_run_cursor,
    encode_projection_run_cursor,
)
from backend.api.admin_ontology.projection_runs.groups import pipeline_border_projection_groups
from backend.api.admin_ontology.projection_runs.labels import (
    failure_samples_by_run,
    source_labels,
)
from backend.api.admin_ontology.projection_runs.serializers import to_list_item, to_read
from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import has_tenant_capability, require_tenant_capability
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.ontology_projections import OntologyProjectionRun


@router.get("", response_model=ProjectionRunListRead)
def list_projection_runs(
    project_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    source_asset_kind: str | None = None,
    source_asset_id: uuid.UUID | None = None,
    projector_id: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> ProjectionRunListRead:
    """Return a keyset page of lean projection-run rows, newest first."""

    tenant_id = get_tenant_id()
    normalized_kind = normalize_asset_kind(source_asset_kind)
    normalized_status = status_filter.strip() if isinstance(status_filter, str) else None
    normalized_projector = projector_id.strip() if isinstance(projector_id, str) else None
    keyset = decode_projection_run_cursor(cursor) if cursor else None
    with get_session() as session:
        if project_id is not None:
            verify_project_capability(
                session, project_id, user, required_capability="ontology.build.read"
            )
            project = verify_project_access(session, project_id, user)
            tenant_id = project.tenant_id
        elif not has_tenant_capability(user, "tenant.ontology.manage"):
            raise HTTPException(status_code=403, detail="Tenant ontology access required")

        filters = ProjectionRunFilters(
            tenant_id=tenant_id,
            project_id=project_id,
            run_id=run_id,
            status_filter=normalized_status,
            source_asset_kind=normalized_kind,
            source_asset_id=source_asset_id,
            projector_id=normalized_projector,
        )
        # Lean rows never touch metadata JSONB; keep it out of the row load.
        stmt = apply_filters(
            select(OntologyProjectionRun).options(defer(OntologyProjectionRun.metadata_json)),  # type: ignore[arg-type]
            filters,
        )
        if keyset is not None:
            stmt = stmt.where(
                tuple_(col(OntologyProjectionRun.started_at), col(OntologyProjectionRun.id))
                < keyset
            )
        stmt = stmt.order_by(
            col(OntologyProjectionRun.started_at).desc(),
            col(OntologyProjectionRun.id).desc(),
        ).limit(limit)
        rows = list(session.scalars(stmt).all())
        counts = counts_for_rows(session, rows)
        labels = source_labels(session, rows)
        items = [
            to_list_item(
                row,
                counts=counts.get(row.id, ProjectionRunCountsRead()),
                source_label=labels.get(
                    (row.source_asset_kind, row.source_asset_id),
                    f"{row.source_asset_kind} {str(row.source_asset_id)[:8]}",
                ),
            )
            for row in rows
        ]
        next_cursor = encode_projection_run_cursor(rows[-1]) if len(rows) == limit else None
        if keyset is not None:
            return ProjectionRunListRead(items=items, next_cursor=next_cursor)

        # First page only: totals, status summary, and pipeline-border groups.
        total = int(
            session.scalar(
                apply_filters(select(func.count()).select_from(OntologyProjectionRun), filters)
            )
            or 0
        )
        counts_by_status = status_counts(session, filters)
        groups = pipeline_border_projection_groups(
            session,
            filters=filters,
            status_filter=normalized_status,
            limit=limit,
        )
        return ProjectionRunListRead(
            items=items,
            groups=groups,
            summary=ProjectionRunSummaryRead(
                total=total,
                running=counts_by_status.get("running", 0),
                completed=counts_by_status.get("completed", 0),
                failed=counts_by_status.get("failed", 0),
                completed_with_errors=counts_by_status.get("completed_with_errors", 0),
                other=sum(
                    count
                    for key, count in counts_by_status.items()
                    if key not in {"running", "completed", "failed", "completed_with_errors"}
                ),
                latest_started_at=rows[0].started_at if rows else None,
            ),
            total=total,
            next_cursor=next_cursor,
        )


@router.get("/{run_id}", response_model=ProjectionRunObservabilityRead)
def get_projection_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ProjectionRunObservabilityRead:
    """Return one run's full heavy shape (stages, proof, metadata, samples).

    Counts are always recomputed live here so the detail view reflects the
    graph as it is now, even after post-stamp mutations."""

    tenant_id = get_tenant_id()
    with get_session() as session:
        row = projection_run_or_404(session, run_id=run_id, tenant_id=tenant_id, user=user)
        counts = counts_by_run(session, [row.id])
        labels = source_labels(session, [row])
        failure_samples = failure_samples_by_run(session, [row])
        return to_read(
            row,
            counts=counts.get(row.id, ProjectionRunCountsRead()),
            source_label=labels.get(
                (row.source_asset_kind, row.source_asset_id),
                f"{row.source_asset_kind} {str(row.source_asset_id)[:8]}",
            ),
            failure_samples=failure_samples.get(row.id, []),
        )
