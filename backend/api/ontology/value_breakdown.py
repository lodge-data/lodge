"""``POST /ontology/value-breakdown``: how a derived value is made, for the caller.

Lodge's value menu asks this when a person right-clicks a value an app computed
from many stored values. It answers, as that person, how the readable inputs
group (record type, status, linked record, category, month), each group's count
and share of the measure, and one page of records in the drill path. Inputs the
caller may not read are counted as hidden and nothing more.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_read_policy import (
    REFUSED_STATUSES,
    enforce_entity_content_read,
    record_entity_content_disclosures,
)
from backend.api.ontology.read_budget import gateway_read_budget
from backend.core.auth.base import AuthUser
from backend.modules.lineage.value_breakdown_models import BreakdownRequest, BreakdownResponse
from backend.modules.lineage.value_breakdown_service import answer_breakdown

router = APIRouter()


@router.post("/value-breakdown", response_model=BreakdownResponse)
@gateway_read_budget
def value_breakdown(
    request: Request,
    body: BreakdownRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """A derived value's inputs grouped and paged for the caller.

    ``project_id`` is the project the value is shown in; the caller needs
    ``ontology.data.read`` there. Inputs in other projects count only where
    the caller holds the same capability and content-read policy allows it.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        admitted: dict[uuid.UUID, bool] = {project_id: True}

        def readable(project: uuid.UUID) -> bool:
            if project not in admitted:
                try:
                    verify_project_capability(session, project, user, "ontology.data.read")
                    enforce_entity_content_read(session, project, user)
                    admitted[project] = True
                except HTTPException as exc:
                    if exc.status_code not in REFUSED_STATUSES:
                        raise
                    admitted[project] = False
            return admitted[project]

        answer = answer_breakdown(session, body, home_project=project_id, readable=readable)
        record_entity_content_disclosures(
            session, request, user, answer.shown_by_project, surface="value_breakdown"
        )
        return answer.response.model_dump(mode="json")


__all__ = ["router"]
