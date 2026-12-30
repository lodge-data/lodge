"""``/public-apps/{token}/value-history``: a tagged value's history for an app's viewer.

The hosted page asks this when its viewer chooses "History" on a value the app
tagged with ``lodgeRef`` or a derived value (``@lodge/sdk``). It answers as the
viewer through the same reads Lodge's own menu makes, run in the
publication's read scope. Assets are named only when the publication admits
them to this viewer, and people who acted are never named to an app's
viewer. A record the viewer may not read is the uniform 404. The answer is
one viewer's, so no cache may keep it.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.api.ontology import value_history as history_api
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX
from backend.api.public_apps.scope import (
    VIEWER_PRIVATE_HEADERS,
    PublicAppRequest,
    admitted_public_app,
    public_app_project_id,
)
from backend.api.public_apps.type_limits import check_records
from backend.api.public_apps.value_source import readable_projects
from backend.api.public_apps.wrapping import budget_failure, public_failure
from backend.core.db.statement_budget import StatementBudgetExceeded
from backend.modules.ontology.value_history.causes import Viewer
from backend.modules.public_apps.media_scope import reading_project

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])


def public_viewer(app: PublicAppRequest) -> history_api.ViewerFor:
    projects = readable_projects(app)

    def viewer(session: Session, project_id: uuid.UUID) -> Viewer:
        return Viewer(
            projects=projects,
            names_people=False,
            reads_tables=history_api.reads_table_content(session, project_id, app.principal),
        )

    return viewer


async def _answer(
    app: PublicAppRequest,
    project: uuid.UUID,
    read: Callable[[], dict[str, Any]],
    *,
    entity_ids: Sequence[uuid.UUID] = (),
    relationship_ids: Sequence[uuid.UUID] = (),
) -> Response:
    def scoped() -> dict[str, Any]:
        with app.read_scope(), reading_project(project):
            check_records(app, project, entity_ids=entity_ids, relationship_ids=relationship_ids)
            return read()

    try:
        body = await asyncio.to_thread(scoped)
    except HTTPException as exc:
        raise public_failure(exc) from exc
    except (OperationalError, StatementBudgetExceeded) as exc:
        raise budget_failure(exc) from exc
    return JSONResponse(content=jsonable_encoder(body), headers=VIEWER_PRIVATE_HEADERS)


@router.get("/value-history", operation_id="public_app_value_history")
async def public_app_value_history(
    entity_id: uuid.UUID | None = Query(default=None),
    relationship_id: uuid.UUID | None = Query(default=None),
    property_name: str | None = Query(default=None, min_length=1, max_length=128),
    cursor: str | None = Query(default=None, min_length=1, max_length=4096),
    project_id: uuid.UUID = Depends(public_app_project_id),
    app: PublicAppRequest = Depends(admitted_public_app),
) -> Response:
    """One tagged value's history, filtered for the viewer; never cached."""

    if (entity_id is None) == (relationship_id is None):
        raise HTTPException(
            status_code=422, detail="Name exactly one of entity_id and relationship_id."
        )
    viewer_for = public_viewer(app)
    if entity_id is not None:
        return await _answer(
            app,
            project_id,
            lambda: history_api.read_entity_history(
                app.principal, entity_id, property_name, cursor, viewer_for
            ),
            entity_ids=[entity_id],
        )
    assert relationship_id is not None
    return await _answer(
        app,
        project_id,
        lambda: history_api.read_relationship_history(
            app.principal, relationship_id, property_name, viewer_for
        ),
        relationship_ids=[relationship_id],
    )


@router.post("/value-history/records", operation_id="public_app_record_set_history")
async def public_app_record_set_history(
    body: history_api.RecordSetHistoryRequest,
    request: Request,
    project_id: uuid.UUID = Depends(public_app_project_id),
    app: PublicAppRequest = Depends(admitted_public_app),
) -> Response:
    """How the records a computed value read changed over time, for the viewer."""

    def read() -> dict[str, Any]:
        answer = history_api.read_record_set_history(app.principal, body, public_viewer(app))
        history_api.audit_named_records(request, app.principal, "public_app_value_history", answer)
        return answer

    return await _answer(app, project_id, read, entity_ids=body.entity_ids)


@router.post("/value-history/records/batch", operation_id="public_app_record_set_batch")
async def public_app_record_set_batch(
    body: history_api.RecordSetBatchRequest,
    request: Request,
    project_id: uuid.UUID = Depends(public_app_project_id),
    app: PublicAppRequest = Depends(admitted_public_app),
) -> Response:
    """More of the records one change of a set's history added or removed."""

    def read() -> dict[str, Any]:
        answer = history_api.read_record_set_batch(app.principal, body, public_viewer(app))
        history_api.audit_named_records(request, app.principal, "public_app_value_history", answer)
        return answer

    return await _answer(app, project_id, read, entity_ids=body.entity_ids)


__all__ = ["router"]
