"""History reads behind the value menu's "History": one value, or a counted set.

Each read applies the same gates as the value's provenance read, then lets
``backend.modules.ontology.value_history`` assemble what Lodge recorded, on
the caller's governed connection. A record with a protected value the caller
may not read has no history here at all, matching the record-access policy
that hides its dated values and provenance rows.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import ProjectPolicyOperation, get_session, verify_project_export_controls
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_ref_reads import read_entity_ref, resolve_selected_ids
from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations.protected_values import withheld_record_ids
from backend.modules.ontology.read_model_entities import (
    active_component_entity_ids,
    project_tenant_id,
)
from backend.modules.ontology.record_rendering import render_entity, render_relationship
from backend.modules.ontology.value_history.causes import Viewer
from backend.modules.ontology.value_history.property_history import entity_property_history
from backend.modules.ontology.value_history.record_set_history import (
    PopulationTooLarge,
    SetHistoryError,
    SetScope,
    batch_records,
    record_set_history,
    resolve_scope,
)
from backend.modules.ontology.value_history.relationship_history import relationship_history
from backend.modules.ontology.value_history.source_versions import CursorError

router = APIRouter()

#: The most records one counted value may name; the value menu refuses more.
MAX_SET_INPUTS = 100_000
NOT_FOUND = "History not found"

ViewerFor = Callable[[Session, uuid.UUID], Viewer]


def reads_table_content(session: Session, project_id: uuid.UUID, user: AuthUser) -> bool:
    """Whether source rows may be shown: what the table row reads require."""

    authz = resolve_project_authz(session, project_id, user)
    if authz is None or not authz.can("asset.read.content"):
        return False
    try:
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
    except HTTPException:
        return False
    return True


def member_viewer(user: AuthUser) -> ViewerFor:
    def viewer(session: Session, project_id: uuid.UUID) -> Viewer:
        return Viewer(
            projects=frozenset({project_id}),
            names_people=True,
            reads_tables=reads_table_content(session, project_id, user),
        )

    return viewer


def _viewer(session: Session, viewer_for: ViewerFor, project_id: uuid.UUID) -> Viewer:
    """The reader's view, refusing a record outside the projects it may read."""

    viewer = viewer_for(session, project_id)
    if project_id not in viewer.projects:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return viewer


def _refuse_withheld(session: Session, kind: AssetKind, target_id: uuid.UUID) -> None:
    if target_id in withheld_record_ids(session, kind, [target_id]):
        raise HTTPException(status_code=404, detail=NOT_FOUND)


def read_entity_history(
    user: AuthUser,
    entity_id: uuid.UUID,
    property_name: str | None,
    cursor: str | None,
    viewer_for: ViewerFor,
) -> dict[str, Any]:
    with ExitStack() as stack, get_session() as session:
        entity, _redirected = read_entity_ref(
            session, stack, entity_id=entity_id, project_id=None, user=user
        )
        enforce_entity_content_read(
            session, entity.project_id, user, asset_kind="entity", asset_id=entity.id
        )
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="read",
            properties=[property_name] if property_name else (),
            not_found_detail=NOT_FOUND,
        )
        _refuse_withheld(session, AssetKind.ENTITY, entity.id)
        viewer = _viewer(session, viewer_for, entity.project_id)
        rendered = render_entity(session, entity)
        if rendered is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        properties = rendered.get("properties") or {}
        name = rendered.get("canonical_name")
        traced = property_name or "canonical_name"
        current = (
            (property_name in properties, properties.get(property_name))
            if property_name
            else (name is not None, name)
        )
        components = active_component_entity_ids(
            session,
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
            project_branch_id=entity.project_branch_id,
            entity_id=entity.id,
        )
        try:
            return entity_property_history(
                session,
                viewer,
                entity,
                list(components),
                traced,
                current,
                name,
                cursor,
                include_states=property_name is None,
            )
        except CursorError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


def read_relationship_history(
    user: AuthUser,
    relationship_id: uuid.UUID,
    property_name: str | None,
    viewer_for: ViewerFor,
) -> dict[str, Any]:
    with get_session() as session:
        relationship = visible_scoped_row_or_none(session, EntityRelationship, relationship_id)
        if relationship is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        verify_project_capability(session, relationship.project_id, user, "ontology.data.read")
        enforce_entity_content_read(
            session,
            relationship.project_id,
            user,
            asset_kind="relationship",
            asset_id=relationship.id,
        )
        enforce_object_operation(
            session,
            relationship,
            target_kind="relationship",
            operation="read",
            properties=[property_name] if property_name else (),
            not_found_detail=NOT_FOUND,
        )
        _refuse_withheld(session, AssetKind.RELATIONSHIP, relationship.id)
        viewer = _viewer(session, viewer_for, relationship.project_id)
        rendered = render_relationship(session, relationship)
        if rendered is None:
            raise HTTPException(status_code=404, detail=NOT_FOUND)
        properties = rendered.get("properties") or {}
        current = (
            (property_name in properties, properties.get(property_name))
            if property_name
            else (True, relationship.relationship_type)
        )
        return relationship_history(session, viewer, relationship, property_name, current)


@router.get("/entities/{entity_id}/history")
def get_entity_value_history(
    entity_id: uuid.UUID,
    property_name: str | None = Query(default=None, min_length=1, max_length=128),
    cursor: str | None = Query(default=None, min_length=1, max_length=4096),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Past values of a record or one of its properties: when, who or what, and why.

    Without ``property_name`` the record's own history: its creation, name,
    workflow states and merges. ``cursor`` continues the source-version scan.
    """

    return read_entity_history(user, entity_id, property_name, cursor, member_viewer(user))


@router.get("/relationships/{relationship_id}/history")
def get_relationship_value_history(
    relationship_id: uuid.UUID,
    property_name: str | None = Query(default=None, min_length=1, max_length=128),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """A relationship's creation, valid interval and the writes of one property."""

    return read_relationship_history(user, relationship_id, property_name, member_viewer(user))


class RecordSetHistoryRequest(BaseModel):
    entity_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_SET_INPUTS)
    cursor: str | None = Field(default=None, max_length=512)


class RecordSetBatchRequest(BaseModel):
    entity_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_SET_INPUTS)
    key: str = Field(min_length=1, max_length=512)
    side: str = Field(pattern="^(entered|left)$")
    offset: int = Field(ge=0)
    as_of: datetime


def _set_scope(session: Session, entity_ids: list[uuid.UUID]) -> SetScope:
    """The set the request names, with merged-away ids replaced by their survivors."""

    try:
        scope = resolve_scope(session, entity_ids)
        resolved = resolve_selected_ids(
            session,
            project_id=scope.project_id,
            tenant_id=project_tenant_id(session, scope.project_id),
            entity_ids=entity_ids,
        )
        return scope if resolved == entity_ids else resolve_scope(session, resolved)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=NOT_FOUND) from exc
    except SetHistoryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def read_record_set_history(
    user: AuthUser, body: RecordSetHistoryRequest, viewer_for: ViewerFor
) -> dict[str, Any]:
    with get_session() as session:
        scope = _set_scope(session, body.entity_ids)
        verify_project_capability(
            session, scope.project_id, user, "ontology.data.read", detail=NOT_FOUND
        )
        enforce_entity_content_read(
            session, scope.project_id, user, asset_kind="entity", asset_id=min(scope.members)
        )
        try:
            return record_set_history(
                session,
                _viewer(session, viewer_for, scope.project_id),
                scope,
                cursor=body.cursor,
                now=datetime.now(UTC),
            )
        except (PopulationTooLarge, SetHistoryError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


def read_record_set_batch(
    user: AuthUser, body: RecordSetBatchRequest, viewer_for: ViewerFor
) -> dict[str, Any]:
    with get_session() as session:
        scope = _set_scope(session, body.entity_ids)
        verify_project_capability(
            session, scope.project_id, user, "ontology.data.read", detail=NOT_FOUND
        )
        enforce_entity_content_read(
            session, scope.project_id, user, asset_kind="entity", asset_id=min(scope.members)
        )
        try:
            return batch_records(
                session,
                _viewer(session, viewer_for, scope.project_id),
                scope,
                key=body.key,
                side=body.side,
                offset=body.offset,
                as_of=body.as_of if body.as_of.tzinfo else body.as_of.replace(tzinfo=UTC),
            )
        except PopulationTooLarge as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


def audit_named_records(
    request: Request, user: AuthUser, surface: str, answer: dict[str, Any]
) -> None:
    """Record the disclosure of the records a set history names, as a batch read does."""

    named = {
        record["id"]
        for batch in answer.get("batches") or []
        for side in ("entered", "left")
        for record in batch.get(side) or []
    } | {record["id"] for record in answer.get("records") or []}
    project = answer.get("project_id")
    if not named or project is None:
        return
    with get_session() as session:
        record_entity_content_disclosure(
            session,
            request,
            uuid.UUID(str(project)),
            user,
            asset_type="ontology_entities",
            asset_id=uuid.UUID(str(project)),
            details={"entity_count": len(named), "surface": surface},
        )


@router.post("/value-history/records")
def post_record_set_history(
    body: RecordSetHistoryRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """How the set of records a computed value read changed over time.

    Every record of the inputs' types is placed in the change that added or
    removed it, with its cause; only records the caller can read count.
    """

    answer = read_record_set_history(user, body, member_viewer(user))
    audit_named_records(request, user, "value_history", answer)
    return answer


@router.post("/value-history/records/batch")
def post_record_set_batch(
    body: RecordSetBatchRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """More of the records that entered or left in one change of a set's history."""

    answer = read_record_set_batch(user, body, member_viewer(user))
    audit_named_records(request, user, "value_history", answer)
    return answer


__all__ = [
    "MAX_SET_INPUTS",
    "ViewerFor",
    "audit_named_records",
    "reads_table_content",
    "RecordSetBatchRequest",
    "RecordSetHistoryRequest",
    "read_entity_history",
    "read_record_set_batch",
    "read_record_set_history",
    "read_relationship_history",
    "router",
]
