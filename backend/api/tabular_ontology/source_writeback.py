"""A mapping's source write-back: its settings, suggestions, a dry run, and its open edits.

Lodge writes an edit of a source-backed value back to the source cell it came
from (``backend.modules.ontology.source_writeback``). These routes are where
an administrator configures that per mapping, previews where an edit would
land, and sees and retries the edits that are kept in Lodge but have not
reached their source.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.tabular_ontology.common import _mapping_or_404
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import Entity
from backend.models.tables.source_writebacks import OPEN_STATUSES, SourceWriteback
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.source_writeback.addressing import row_addressable_connector_types
from backend.modules.ontology.source_writeback.configure import (
    mapped_properties,
    set_source_writeback,
)
from backend.modules.ontology.source_writeback.plan import plan_edit
from backend.modules.ontology.source_writeback.settings import (
    SourceWritebackSettingsError,
    parse_settings,
    settings_payload,
)
from backend.modules.ontology.source_writeback.suggest import suggest_sources

router = APIRouter()

#: Ledger rows one listing returns, newest first.
LIST_LIMIT = 200


class SourceWritebackSettingsBody(BaseModel):
    conflict: Literal["refuse", "lodge_wins"] = "refuse"
    #: Accepted from older clients and ignored: an edit that cannot be written is refused.
    unwritable: Literal["flag", "refuse"] | None = None
    properties: dict[str, dict[str, Any]] = Field(default_factory=dict)


class SourceWritebackPreviewBody(BaseModel):
    entity_id: uuid.UUID
    property: str = Field(min_length=1, max_length=256)
    value: Any = None


def _open_count(session: Session, mapping: TabularOntologyMapping) -> int:
    return session.exec(
        select(func.count())
        .select_from(SourceWriteback)
        .where(
            SourceWriteback.mapping_id == mapping.id,
            exact_branch_scope_clause(SourceWriteback),
            col(SourceWriteback.status).in_(OPEN_STATUSES),
            col(SourceWriteback.resolved_at).is_(None),
        )
    ).one()


def _settings_read(session: Session, mapping: TabularOntologyMapping) -> dict[str, Any]:
    return {
        "mapping_id": str(mapping.id),
        "settings": settings_payload(parse_settings(mapping.source_writeback)),
        "properties": [
            {"property": name, "column": column}
            for name, column in sorted(mapped_properties(mapping).items())
        ],
        "row_addressable_connector_types": row_addressable_connector_types(),
        "open_count": _open_count(session, mapping),
    }


@router.get("/ontology/tabular/mappings/{mapping_id}/source-writeback")
def read_source_writeback(
    mapping_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """How Lodge edits of this mapping's values are written back to their source rows."""

    with get_session() as session:
        mapping, _table, _project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        return _settings_read(session, mapping)


@router.put("/ontology/tabular/mappings/{mapping_id}/source-writeback")
def update_source_writeback(
    mapping_id: uuid.UUID,
    body: SourceWritebackSettingsBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Set the conflict and cannot-write policies, and each property's source column and value map.

    Unchanged settings return the current state and record nothing.
    """

    with get_session() as session:
        mapping, _table, _project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        before = settings_payload(parse_settings(mapping.source_writeback))
        try:
            mapping = set_source_writeback(
                session,
                mapping=mapping,
                raw=body.model_dump(exclude={"unwritable"}),
                actor_id=parse_actor(user),
            )
        except SourceWritebackSettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if mapping.source_writeback != before:
            record_event(
                session=session,
                event_type="ontology.tabular.mapping.source_writeback_updated",
                actor=user,
                target_type="tabular_ontology_mapping",
                target_id=str(mapping.id),
                details={
                    "project_id": str(mapping.project_id),
                    "conflict": mapping.source_writeback.get("conflict"),
                    "properties": sorted(mapping.source_writeback.get("properties") or {}),
                },
                required=True,
            )
        session.commit()
        session.refresh(mapping)
        return _settings_read(session, mapping)


@router.get("/ontology/tabular/mappings/{mapping_id}/source-writeback/suggestions")
def suggest_source_writeback(
    mapping_id: uuid.UUID,
    property: str = Query(min_length=1, max_length=256),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Source columns and value maps observed behind a property's values, to confirm."""

    with get_session() as session:
        mapping, _table, _project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        if property not in mapped_properties(mapping):
            raise HTTPException(status_code=404, detail="This mapping does not map that property")
        return {"property": property, "suggestions": suggest_sources(session, mapping, property)}


@router.post("/ontology/tabular/mappings/{mapping_id}/source-writeback/preview")
def preview_source_writeback(
    mapping_id: uuid.UUID,
    body: SourceWritebackPreviewBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Where editing one record's property to ``value`` would be written. Nothing is sent."""

    from backend.api.ontology.entity_read_policy import enforce_object_operation

    with get_session() as session:
        mapping, _table, _project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        entity = session.get(Entity, body.entity_id)
        if entity is None or entity.project_id != mapping.project_id:
            raise HTTPException(status_code=404, detail="Record not found")
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="read",
            not_found_detail="Record not found",
        )
        plans = plan_edit(session, entity, {body.property: body.value}, temporal={})
        sources = [
            {
                "mapping_id": str(planned.mapping.id),
                "mapping_name": planned.mapping.name,
                "read_value": planned.source.read_value,
                "writable": planned.unwritable is None,
                "message": planned.unwritable,
                "cells_already_current": planned.unchanged,
                "writes": [
                    {
                        "connector_type": call.connector_type,
                        "locations": sorted(call.locations.values()),
                        "record": call.record,
                    }
                    for call in planned.calls
                ],
            }
            for plan in plans
            for planned in plan.sources
            if planned.mapping.id == mapping.id
        ]
        session.rollback()
        return {"property": body.property, "value": body.value, "sources": sources}


def _ledger_row(row: SourceWriteback, *, location_url: str | None = None) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "created_at": row.created_at.isoformat(),
        "entity_id": str(row.entity_id) if row.entity_id else None,
        "property": row.property_name,
        "status": row.status,
        "reason": row.reason,
        "location": row.location,
        "location_url": location_url,
        "connector_type": row.connector_type,
        "read_value": row.read_value,
        "lodge_value": row.lodge_value,
        "source_value": row.source_value,
        "source_current_value": row.source_current_value,
        "operation_run_id": str(row.operation_run_id) if row.operation_run_id else None,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
    }


@router.get("/ontology/tabular/mappings/{mapping_id}/source-writebacks")
def list_source_writebacks(
    mapping_id: uuid.UUID,
    open_only: bool = Query(default=False),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """List attempts newest first, optionally limited to unresolved edits."""

    with get_session() as session:
        mapping, _table, _project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        statement = select(SourceWriteback).where(
            SourceWriteback.mapping_id == mapping.id, exact_branch_scope_clause(SourceWriteback)
        )
        if open_only:
            statement = statement.where(
                col(SourceWriteback.status).in_(OPEN_STATUSES),
                col(SourceWriteback.resolved_at).is_(None),
            )
        rows = session.exec(
            statement.order_by(
                col(SourceWriteback.created_at).desc(), col(SourceWriteback.id).desc()
            )
            .offset(offset)
            .limit(LIST_LIMIT + 1)
        ).all()
        from backend.modules.ontology.source_writeback.ledger import source_urls_for_writebacks

        page_rows = list(rows[:LIST_LIMIT])
        urls = source_urls_for_writebacks(session, page_rows)
        return {
            "items": [_ledger_row(row, location_url=urls.get(row.id)) for row in page_rows],
            "limit": LIST_LIMIT,
            "has_more": len(rows) > LIST_LIMIT,
        }


@router.post("/ontology/tabular/source-writebacks/{writeback_id}/retry")
def retry_source_writeback(
    writeback_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Write the record's current value of the property back to its source again.

    For an edit kept in Lodge but not written: the value written is the one
    the record holds now, planned afresh against the source as it is now.
    """

    from backend.api.deps import verify_project_capability
    from backend.api.ontology.entity_read_policy import enforce_object_operation
    from backend.core.ontology.branch_scope import (
        current_project_branch_id,
        visible_scoped_row_or_none,
    )
    from backend.modules.ontology.entity_profiles.service import require_profile_write
    from backend.modules.ontology.property_writes.schema import write_schemas_by_type
    from backend.modules.ontology.record_rendering import render_entity
    from backend.modules.ontology.source_writeback.scope import (
        SourceWritebackRefused,
        note_source_edit,
    )
    from backend.modules.permissions.data_access.operation_gate import OperationRefused

    with get_session() as session:
        row = session.exec(
            select(SourceWriteback)
            .where(SourceWriteback.id == writeback_id, exact_branch_scope_clause(SourceWriteback))
            .with_for_update()
        ).one_or_none()
        if row is None or row.entity_id is None or row.mapping_id is None:
            raise HTTPException(status_code=404, detail="Write-back not found")
        verify_project_capability(session, row.project_id, user, "ontology.data.write")
        if row.status not in OPEN_STATUSES or row.resolved_at is not None:
            raise HTTPException(status_code=409, detail="This edit is no longer awaiting retry.")
        if current_project_branch_id() is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Lodge writes branch edits to their source when the branch merges into Main."
                ),
            )
        entity = visible_scoped_row_or_none(session, Entity, row.entity_id)
        if entity is None or entity.project_id != row.project_id:
            raise HTTPException(status_code=404, detail="Record not found")
        enforce_object_operation(
            session,
            entity,
            target_kind="entity",
            operation="write",
            not_found_detail="Record not found",
        )
        name = row.property_name
        try:
            require_profile_write(session, entity, (name,))
        except OperationRefused as exc:
            raise HTTPException(
                status_code=403, detail=f"property {name!r} is restricted and cannot be edited"
            ) from exc
        properties = (render_entity(session, entity) or {}).get("properties") or {}
        if name not in properties:
            raise HTTPException(
                status_code=409, detail="The current property value is unavailable."
            )
        value = properties[name]
        schema = write_schemas_by_type(
            session,
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
            entity_types=[entity.entity_type],
            property_names=[name],
        ).get(entity.entity_type)
        value_type = schema.time_varying(name) if schema is not None else None
        try:
            outcomes = note_source_edit(
                session,
                entity,
                {name: value},
                temporal={name: value_type} if value_type else {},
                actor_id=parse_actor(user),
                operation_run_id=None,
                retry_mapping_id=row.mapping_id,
                request_key=f"retry:{row.id}:{uuid.uuid4()}",
            )
        except SourceWritebackRefused as exc:
            raise HTTPException(status_code=409, detail=exc.detail()) from exc
        if not outcomes:
            raise HTTPException(
                status_code=409, detail="This mapping no longer supplies the value."
            )
        session.commit()
        return {"source_writeback": outcomes}


__all__ = ["router"]
