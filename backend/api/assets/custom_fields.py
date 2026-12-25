"""Admin schema CRUD + user value CRUD for asset custom fields.

Two routers ship from this module:

- :data:`admin_router` (``/admin/asset-custom-fields``) — admin-only
  create / list / delete of schema rows. Requires ``require_admin``.
- :data:`project_router` (``/projects/{project_id}/custom-fields``) —
  owner-or-admin GET/PUT/DELETE of values against the schema the
  admin defined. Returns the schema + values bundle on GET so the
  detail-page editor renders in a single round-trip.

Value types are validated against the schema's ``field_type`` before
the INSERT/UPDATE — a ``select`` field also validates against its
allowed ``options``, and ``required`` schema rows can't be PUT to
``null`` or the empty string.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    assert_row_tenant_visible,
    get_or_404,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.assets.custom_fields import (
    AssetCustomFieldBundle,
    AssetCustomFieldSchema,
    AssetCustomFieldSchemaCreate,
    AssetCustomFieldSchemaRead,
    AssetCustomFieldType,
    AssetCustomFieldValue,
    AssetCustomFieldValueRead,
    AssetCustomFieldValueUpsert,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.annotation_overlay import is_own, own_first
from backend.modules.assets.entity_merge_targets import (
    answering_asset_ids,
    require_member_writes,
    shown_per_key,
)

admin_router = APIRouter(prefix="/admin/asset-custom-fields", tags=["custom-fields"])
project_router = APIRouter(prefix="/projects/{project_id}/custom-fields", tags=["custom-fields"])


# ---------------------------------------------------------------------------
# Admin: schema CRUD
# ---------------------------------------------------------------------------


@admin_router.post(
    "",
    response_model=AssetCustomFieldSchemaRead,
    status_code=status.HTTP_201_CREATED,
)
def create_field_schema(
    body: AssetCustomFieldSchemaCreate,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> AssetCustomFieldSchemaRead:
    if body.field_type is AssetCustomFieldType.SELECT and not body.options:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="select fields require a non-empty options list",
        )
    if body.field_type is not AssetCustomFieldType.SELECT and body.options:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="options are only valid for select fields",
        )
    with get_session() as session:
        row = AssetCustomFieldSchema(
            tenant_id=get_tenant_id(),
            asset_kind=body.asset_kind.value,
            field_name=body.field_name,
            field_type=body.field_type.value,
            required=body.required,
            options=body.options,
            display_order=body.display_order,
            created_by=parse_actor(_admin),
        )
        session.add(row)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A field with that name already exists for this asset kind",
            ) from None
        session.refresh(row)
        return AssetCustomFieldSchemaRead.model_validate(row)


@admin_router.get("", response_model=list[AssetCustomFieldSchemaRead])
def list_field_schemas(
    asset_kind: Optional[AssetKind] = Query(default=None),
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> list[AssetCustomFieldSchemaRead]:
    with get_session() as session:
        stmt = select(AssetCustomFieldSchema).order_by(
            col(AssetCustomFieldSchema.asset_kind).asc(),
            col(AssetCustomFieldSchema.display_order).asc(),
            col(AssetCustomFieldSchema.field_name).asc(),
        )
        if asset_kind is not None:
            stmt = stmt.where(col(AssetCustomFieldSchema.asset_kind) == asset_kind.value)
        # A tenant-scoped caller sees its own tenant's schemas plus the global
        # (NULL-tenant) ones, the same set a project in that tenant merges.
        caller_tenant = get_tenant_id()
        if caller_tenant is not None:
            stmt = stmt.where(
                (col(AssetCustomFieldSchema.tenant_id) == caller_tenant)
                | col(AssetCustomFieldSchema.tenant_id).is_(None)
            )
        rows = session.scalars(stmt).all()
        return [AssetCustomFieldSchemaRead.model_validate(r) for r in rows]


@admin_router.delete("/{schema_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_field_schema(
    schema_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> None:
    with get_session() as session:
        row = get_or_404(session, AssetCustomFieldSchema, schema_id, "Field schema not found")
        # Another tenant's schema, and a global (NULL-tenant) one, are not the
        # tenant caller's to delete: both answer 404.
        assert_row_tenant_visible(row.tenant_id, detail="Field schema not found")
        session.delete(row)
        session.commit()


# ---------------------------------------------------------------------------
# Project: value CRUD (owner / admin)
# ---------------------------------------------------------------------------


def _load_schema_for(
    session,
    asset_kind: AssetKind,
    field_name: str,
    tenant_id: Optional[uuid.UUID],
) -> AssetCustomFieldSchema:
    """Fetch the schema row for a (tenant, kind, field_name) or 404.

    ``tenant_id`` is sourced from the containing project so once
    multi-tenancy activates, a tenant can't accidentally validate
    against another tenant's schema.
    """
    stmt = (
        select(AssetCustomFieldSchema)
        .where(col(AssetCustomFieldSchema.asset_kind) == asset_kind.value)
        .where(col(AssetCustomFieldSchema.field_name) == field_name)
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetCustomFieldSchema.tenant_id).is_(None))
    else:
        stmt = stmt.where(
            (col(AssetCustomFieldSchema.tenant_id) == tenant_id)
            | col(AssetCustomFieldSchema.tenant_id).is_(None)
        ).order_by(col(AssetCustomFieldSchema.tenant_id).is_(None).asc())
    row = session.scalars(stmt).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No custom field '{field_name}' defined for this asset kind",
        )
    return row


def _coerce_value(schema: AssetCustomFieldSchema, value: Any) -> Any:
    """Validate ``value`` against the schema's type + required flag.

    Returns the value unchanged on success, raises 422 otherwise.
    ``None`` is allowed only when the field isn't required.
    """
    if value is None or (isinstance(value, str) and value.strip() == ""):
        if schema.required:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Field '{schema.field_name}' is required",
            )
        return None

    ftype = AssetCustomFieldType(schema.field_type)
    if ftype is AssetCustomFieldType.TEXT:
        if not isinstance(value, str):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Field '{schema.field_name}' must be a string",
            )
        return value
    if ftype is AssetCustomFieldType.NUMBER:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Field '{schema.field_name}' must be a number",
            )
        return value
    if ftype is AssetCustomFieldType.BOOLEAN:
        if not isinstance(value, bool):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Field '{schema.field_name}' must be a boolean",
            )
        return value
    if ftype is AssetCustomFieldType.SELECT:
        options = schema.options or []
        if value not in options:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(f"Field '{schema.field_name}' must be one of: " + ", ".join(options)),
            )
        return value
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"Unknown field_type {schema.field_type!r} on server",
    )


@project_router.get("", response_model=AssetCustomFieldBundle)
def get_field_bundle(
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetCustomFieldBundle:
    with get_session() as session:
        authz = verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Asset not found",
        )
        project = get_or_404(session, Project, authz.project_id, "Project not found")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        schema_stmt = (
            select(AssetCustomFieldSchema)
            .where(col(AssetCustomFieldSchema.asset_kind) == asset_kind.value)
            .order_by(
                col(AssetCustomFieldSchema.display_order).asc(),
                col(AssetCustomFieldSchema.field_name).asc(),
            )
        )
        if project.tenant_id is None:
            schema_stmt = schema_stmt.where(col(AssetCustomFieldSchema.tenant_id).is_(None))
        else:
            schema_stmt = schema_stmt.where(
                (col(AssetCustomFieldSchema.tenant_id) == project.tenant_id)
                | col(AssetCustomFieldSchema.tenant_id).is_(None)
            )
        schema_rows = session.scalars(schema_stmt).all()
        if project.tenant_id is not None:
            selected_schema_rows: dict[str, AssetCustomFieldSchema] = {}
            for schema_row in schema_rows:
                existing = selected_schema_rows.get(schema_row.field_name)
                if existing is None or existing.tenant_id is None:
                    selected_schema_rows[schema_row.field_name] = schema_row
            schema_rows = list(selected_schema_rows.values())
        # An entity also answers for the duplicates merged into it: its own
        # value wins per field and a duplicate's value fills a field it lacks.
        answering = answering_asset_ids(session, asset_kind=asset_kind, asset_id=asset_id)
        # A branch reads Main's values beside its own; its own win per field.
        stored_rows = own_first(
            session.scalars(
                select(AssetCustomFieldValue)
                .where(col(AssetCustomFieldValue.project_id) == project_id)
                .where(col(AssetCustomFieldValue.asset_kind) == asset_kind.value)
                .where(col(AssetCustomFieldValue.asset_id).in_(answering))
            ).all(),
            key=lambda value: (value.asset_id, value.field_name),
        )
        value_rows = list(
            shown_per_key(stored_rows, answering, key=lambda value: value.field_name).values()
        )
        # When an admin deletes a schema row, its values stick around as
        # history but have no definition to render against. Filter them
        # out of the bundle so the UI never sees a "ghost value".
        live_names = {r.field_name for r in schema_rows}
        return AssetCustomFieldBundle(
            fields=[AssetCustomFieldSchemaRead.model_validate(r) for r in schema_rows],
            values=[
                AssetCustomFieldValueRead.model_validate(r)
                for r in value_rows
                if r.field_name in live_names
            ],
        )


@project_router.put("", response_model=AssetCustomFieldValueRead)
def upsert_field_value(
    project_id: uuid.UUID,
    body: AssetCustomFieldValueUpsert,
    user: AuthUser = Depends(get_current_user),
) -> AssetCustomFieldValueRead:
    with get_session() as session:
        authz = verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Asset not found",
        )
        project = get_or_404(session, Project, authz.project_id, "Project not found")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        schema = _load_schema_for(session, body.asset_kind, body.field_name, project.tenant_id)
        coerced = _coerce_value(schema, body.value)
        stmt = (
            select(AssetCustomFieldValue)
            .where(col(AssetCustomFieldValue.project_id) == project_id)
            .where(col(AssetCustomFieldValue.asset_kind) == body.asset_kind.value)
            .where(col(AssetCustomFieldValue.asset_id) == body.asset_id)
            .where(col(AssetCustomFieldValue.field_name) == body.field_name)
            .with_for_update()
        )
        rows = own_first(session.scalars(stmt).all(), key=lambda value: value.field_name)
        row = rows[0] if rows else None
        # ``coerced is None`` means the user cleared a non-required field.
        # We persist that as a row with ``value = NULL`` rather than a
        # delete so callers always get a deterministic response shape;
        # removing the row entirely is the DELETE endpoint's job. A branch
        # sets Main's field in its own row.
        if row is None or not is_own(row):
            row = AssetCustomFieldValue(
                project_id=project_id,
                asset_kind=body.asset_kind.value,
                asset_id=body.asset_id,
                field_name=body.field_name,
                value=coerced,
                updated_by=actor_id,
            )
            session.add(row)
        else:
            row.value = coerced
            row.updated_by = actor_id
            session.add(row)
        session.commit()
        session.refresh(row)
        return AssetCustomFieldValueRead.model_validate(row)


@project_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_field_value(
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    field_name: str,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Asset not found",
        )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        # Clear the value the reader was shown: the entity's own, else the
        # first merged duplicate's. Other duplicates' values stay.
        answering = answering_asset_ids(session, asset_kind=asset_kind, asset_id=asset_id)
        stored_rows = own_first(
            session.scalars(
                select(AssetCustomFieldValue)
                .where(col(AssetCustomFieldValue.project_id) == project_id)
                .where(col(AssetCustomFieldValue.asset_kind) == asset_kind.value)
                .where(col(AssetCustomFieldValue.asset_id).in_(answering))
                .where(col(AssetCustomFieldValue.field_name) == field_name)
            ).all(),
            key=lambda value: value.asset_id,
        )
        shown = shown_per_key(stored_rows, answering, key=lambda value: value.field_name).get(
            field_name
        )
        if shown is not None and not is_own(shown):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This field value belongs to Main; clear it on Main",
            )
        if shown is not None:
            require_member_writes(
                session,
                project_id=project_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                held_by=[shown.asset_id],
            )
            session.delete(shown)
            session.commit()
