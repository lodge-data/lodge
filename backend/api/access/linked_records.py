"""The records that represent the caller in a project.

``GET /projects/{pid}/access/me/linked-records`` lists the records linked to
the signed-in person (the links linked-record grant rules read), so an app can
personalize: "my athletes" are the athletes the caller's own staff record
manages. Under view-as it answers for the viewed subject, never for the
administrator. Only records the caller may read are listed, so a link to a
record they cannot open is not disclosed. A caller who cannot read ontology
data in the project has no linked records to read.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_hydration import visible_entities
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.core.auth.base import AuthUser
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.permissions.view_as.linked_records import own_linked_entity_ids

router = APIRouter(prefix="/projects/{project_id}/access/me", tags=["access"])


class LinkedRecord(BaseModel):
    entity_id: str
    entity_type: str
    name: str


class MyLinkedRecords(BaseModel):
    linked_records: list[LinkedRecord]


def readable_linked_records(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    linked: list[uuid.UUID],
) -> list[LinkedRecord]:
    """The ``linked`` records the session's principal may read, in id order."""
    if not linked:
        return []
    entities = visible_entities(
        session, project_id=project_id, tenant_id=tenant_id, entity_ids=linked, include_all=True
    )
    return [
        LinkedRecord(
            entity_id=str(entity.id), entity_type=entity.entity_type, name=entity.canonical_name
        )
        for entity in entities
    ]


@router.get("/linked-records", response_model=MyLinkedRecords)
def my_linked_records(
    request: Request,
    response: Response,
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> MyLinkedRecords:
    """The records that represent the caller here, as far as the caller may read them."""
    # One person's answer, which also differs under view-as for the same URL.
    response.headers["Cache-Control"] = "private, no-store"
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "project.read")
        if not authz.can("ontology.data.read"):
            return MyLinkedRecords(linked_records=[])
        enforce_entity_content_read(session, project_id, user)
        records = readable_linked_records(
            session,
            project_id,
            project_tenant_id(session, project_id),
            own_linked_entity_ids(session, project_id),
        )
        if records:
            record_entity_content_disclosure(
                session,
                request,
                project_id,
                user,
                asset_type="ontology_entities",
                asset_id=project_id,
                details={"entity_count": len(records)},
            )
        return MyLinkedRecords(linked_records=records)


__all__ = ["LinkedRecord", "readable_linked_records", "router"]
