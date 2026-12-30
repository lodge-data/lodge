"""``POST /public-apps/{token}/value-breakdown``: a derived value, broken down for the viewer.

The hosted page's value menu asks this when its viewer right-clicks a value the
app computed from many stored values. It runs as the viewer, a guest or a member
signed in as themselves, in the publication's read scope, over the projects the
app reads, through the governed reads in
``backend.modules.lineage.value_breakdown_read``. A record the viewer may not
read is counted as hidden and contributes nothing else. The answer is one
viewer's, so no cache may keep it.
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import OperationalError

from backend.api.deps import get_session
from backend.api.ontology.entity_read_policy import record_entity_content_disclosures
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX
from backend.api.public_apps.scope import (
    VIEWER_PRIVATE_HEADERS,
    PublicAppRequest,
    admitted_public_app,
)
from backend.api.public_apps.type_limits import check_records, released_types
from backend.api.public_apps.value_source import readable_projects
from backend.api.public_apps.wrapping import budget_failure, public_failure
from backend.core.db.statement_budget import StatementBudgetExceeded
from backend.modules.lineage.value_breakdown_models import BreakdownRequest, BreakdownResponse
from backend.modules.lineage.value_breakdown_service import answer_breakdown
from backend.modules.public_apps.media_scope import reading_project

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])


def read_value_breakdown(
    app: PublicAppRequest, request: Request, body: BreakdownRequest
) -> BreakdownResponse:
    projects = readable_projects(app)
    with app.read_scope(), reading_project(app.scope.project_id):
        check_records(
            app,
            app.scope.project_id,
            entity_ids=[ref.entity_id for ref in body.refs if ref.entity_id is not None],
            relationship_ids=[
                ref.relationship_id for ref in body.refs if ref.relationship_id is not None
            ],
        )
        with get_session() as session:
            answer = answer_breakdown(
                session,
                body,
                home_project=app.scope.project_id,
                readable=lambda project: project in projects,
                released_types=released_types(app),
            )
            record_entity_content_disclosures(
                session,
                request,
                app.principal,
                answer.shown_by_project,
                surface="public_app_value_breakdown",
            )
    return answer.response


@router.post(
    "/value-breakdown",
    response_model=BreakdownResponse,
    operation_id="public_app_value_breakdown",
)
async def public_app_value_breakdown(
    body: BreakdownRequest,
    request: Request,
    app: PublicAppRequest = Depends(admitted_public_app),
) -> Response:
    """A derived value's inputs grouped and paged for the viewer; never cached."""

    try:
        result = await asyncio.to_thread(read_value_breakdown, app, request, body)
    except HTTPException as exc:
        raise public_failure(exc) from exc
    except (OperationalError, StatementBudgetExceeded) as exc:
        raise budget_failure(exc) from exc
    return JSONResponse(content=result.model_dump(mode="json"), headers=VIEWER_PRIVATE_HEADERS)


__all__ = ["read_value_breakdown", "router"]
