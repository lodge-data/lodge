"""Dimensions and keys: the vocabulary of who-sees-what, and who has authority over it."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from backend.api.admin_access.common import accountable_actor, audit, require_project, translate
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.permissions.data_access import authority_store, vocabulary
from backend.modules.permissions.data_access.configuration_writes import (
    authorize_configuration_write,
)
from backend.modules.permissions.data_access.record_keys import record_keys
from backend.modules.permissions.data_access.vocabulary import VocabularyError

router = APIRouter()

#: The text form PostgreSQL gives a uuid: a key whose value is a record id reads exactly so.
_CANONICAL_ID = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


class DimensionCreate(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["scope", "marking"]
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    # A project dimension is private to the project. A tenant-wide one is shared by name.
    tenant_wide: bool = False


class NameUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(min_length=1, max_length=200)


class KeyCreate(BaseModel):
    model_config = {"extra": "forbid"}

    value: str = Field(min_length=1, max_length=256)
    name: str | None = Field(default=None, max_length=200)
    sealed: bool = False


class AuthorityGrant(BaseModel):
    model_config = {"extra": "forbid"}

    dimension_id: uuid.UUID
    key_id: uuid.UUID | None = None
    holder_kind: Literal["user", "group", "role"]
    holder_id: uuid.UUID
    may_grant: bool = False
    may_assign: bool = False
    may_remove: bool = False


def _dimension(item: vocabulary.Dimension) -> dict[str, Any]:
    return {
        "id": item.id,
        "kind": item.kind,
        "key": item.key,
        "name": item.name,
        "key_count": item.key_count,
        "case_sensitive": item.case_sensitive,
        "tenant_wide": not item.qualified,
        "tenant_key": item.tenant_key,
        "administering_project_id": item.administering_project_id,
        "project_count": item.project_count,
    }


@router.get("/projects/{project_id}/dimensions", status_code=status.HTTP_200_OK)
def list_dimensions(
    project_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, _user)
        return {
            "dimensions": [
                _dimension(item) for item in vocabulary.list_dimensions(session, project_id)
            ]
        }


@router.post("/projects/{project_id}/dimensions", status_code=status.HTTP_201_CREATED)
def create_dimension(
    project_id: uuid.UUID,
    body: DimensionCreate,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        identifier = uuid.uuid4()
        authorize_configuration_write(
            session,
            project_id,
            uuid.UUID(str(user.user_id)),
            operation="vocabulary",
            targets=[str(identifier)],
        )
        try:
            item = vocabulary.create_dimension(
                session,
                project_id,
                kind=body.kind,
                key=body.key,
                name=body.name,
                identifier=identifier,
                tenant_wide=body.tenant_wide,
            )
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.dimension.created",
            "access_dimension",
            item.id,
            {"project_id": str(project_id), "kind": item.kind, "key": item.key},
        )
        session.commit()
        return _dimension(item)


@router.patch("/projects/{project_id}/dimensions/{dimension_id}", status_code=status.HTTP_200_OK)
def rename_dimension(
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    body: NameUpdate,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        authorize_configuration_write(
            session,
            project_id,
            uuid.UUID(str(user.user_id)),
            operation="vocabulary",
            targets=[str(dimension_id)],
        )
        try:
            item = vocabulary.rename_dimension(session, project_id, dimension_id, name=body.name)
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.dimension.renamed",
            "access_dimension",
            dimension_id,
            {"project_id": str(project_id), "name": item.name},
        )
        session.commit()
        return _dimension(item)


@router.delete(
    "/projects/{project_id}/dimensions/{dimension_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_dimension(
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> None:
    accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        authorize_configuration_write(
            session,
            project_id,
            uuid.UUID(str(user.user_id)),
            operation="vocabulary",
            targets=[str(dimension_id)],
        )
        try:
            vocabulary.delete_dimension(session, project_id, dimension_id)
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.dimension.deleted",
            "access_dimension",
            dimension_id,
            {"project_id": str(project_id)},
        )
        session.commit()


@router.get("/projects/{project_id}/dimensions/{dimension_id}/keys", status_code=status.HTTP_200_OK)
def list_keys(
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _user: AuthUser = Depends(
        require_tenant_capability("access.rules.read", read_tenant_records=True)
    ),
) -> dict[str, Any]:
    """A dimension such as athletes can hold thousands of keys, so keys page."""
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, _user)
        try:
            vocabulary.get_dimension(session, project_id, dimension_id)
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        pattern = f"%{q.strip().casefold()}%" if q and q.strip() else None
        # A key made from a record id is found, and sorted, by the record's name.
        # The record is one primary-key probe per key: comparing ``e.id::text``
        # cannot use the index and read every entity of every project (52 s).
        # The CASE casts only a value already in canonical text form, so the
        # match is exactly the former ``e.id::text = k.value``.
        rows = session.execute(
            text(
                "SELECT k.id, k.value, k.name, k.sealed, count(*) OVER () FROM access_keys k "
                "LEFT JOIN LATERAL (SELECT record.canonical_name FROM entities record "
                "WHERE k.name = k.value AND record.id = CASE WHEN k.value ~ "
                f"'{_CANONICAL_ID}' THEN CAST(k.value AS uuid) END "
                "AND record.project_id = k.project_id) e ON TRUE "
                "WHERE k.dimension_id = :dimension AND (CAST(:pattern AS text) IS NULL "
                "OR lower(k.name) LIKE CAST(:pattern AS text) "
                "OR k.value LIKE CAST(:pattern AS text) "
                "OR lower(e.canonical_name) LIKE CAST(:pattern AS text)) "
                "ORDER BY lower(coalesce(e.canonical_name, k.name)), k.value "
                "LIMIT :limit OFFSET :offset"
            ),
            {"dimension": dimension_id, "pattern": pattern, "limit": limit, "offset": offset},
        ).all()
        records = record_keys(session, project_id, ((r[0], r[1], r[2]) for r in rows))
        return {
            "keys": [
                {
                    "id": r[0],
                    "value": r[1],
                    "name": records[r[0]].label if r[0] in records else r[2],
                    "sealed": r[3],
                    "record": records[r[0]].as_json() if r[0] in records else None,
                }
                for r in rows
            ],
            "total": rows[0][4] if rows else 0,
        }


@router.post(
    "/projects/{project_id}/dimensions/{dimension_id}/keys", status_code=status.HTTP_201_CREATED
)
def create_key(
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    body: KeyCreate,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        authorize_configuration_write(
            session,
            project_id,
            uuid.UUID(str(user.user_id)),
            operation="vocabulary",
            targets=[str(dimension_id)],
        )
        try:
            key = vocabulary.create_key(
                session,
                project_id,
                dimension_id,
                value=body.value,
                name=body.name,
                sealed=body.sealed,
            )
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.key.created",
            "access_key",
            key.id,
            {"project_id": str(project_id), "dimension_id": str(dimension_id)},
        )
        session.commit()
        return {"id": key.id, "value": key.value, "name": key.name, "sealed": key.sealed}


@router.patch(
    "/projects/{project_id}/dimensions/{dimension_id}/keys/{key_id}", status_code=status.HTTP_200_OK
)
def rename_key(
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    key_id: uuid.UUID,
    body: NameUpdate,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        authorize_configuration_write(
            session,
            project_id,
            uuid.UUID(str(user.user_id)),
            operation="vocabulary",
            targets=[str(dimension_id)],
        )
        try:
            key = vocabulary.rename_key(session, project_id, dimension_id, key_id, name=body.name)
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.key.renamed",
            "access_key",
            key_id,
            {"project_id": str(project_id), "name": key.name},
        )
        session.commit()
        return {"id": key.id, "value": key.value, "name": key.name, "sealed": key.sealed}


@router.delete(
    "/projects/{project_id}/dimensions/{dimension_id}/keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_key(
    project_id: uuid.UUID,
    dimension_id: uuid.UUID,
    key_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> None:
    accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        authorize_configuration_write(
            session,
            project_id,
            uuid.UUID(str(user.user_id)),
            operation="vocabulary",
            targets=[str(dimension_id)],
        )
        try:
            vocabulary.delete_key(session, project_id, dimension_id, key_id)
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.key.deleted",
            "access_key",
            key_id,
            {"project_id": str(project_id), "dimension_id": str(dimension_id)},
        )
        session.commit()


@router.get("/projects/{project_id}/authorities", status_code=status.HTTP_200_OK)
def list_authorities(
    project_id: uuid.UUID,
    _user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, _user)
        return {"authorities": authority_store.list_authorities(session, project_id)}


@router.put("/projects/{project_id}/authorities", status_code=status.HTTP_200_OK)
def set_authority(
    project_id: uuid.UUID,
    body: AuthorityGrant,
    user: AuthUser = Depends(require_tenant_capability("access.authority.manage")),
) -> dict[str, Any]:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            authority_id = authority_store.set_authority(
                session, project_id, actor, **body.model_dump()
            )
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.authority.set",
            "access_authority",
            authority_id,
            {"project_id": str(project_id), **{k: str(v) for k, v in body.model_dump().items()}},
        )
        session.commit()
        return {"id": authority_id}


@router.delete(
    "/projects/{project_id}/authorities/{authority_id}", status_code=status.HTTP_204_NO_CONTENT
)
def remove_authority(
    project_id: uuid.UUID,
    authority_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.authority.manage")),
) -> None:
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            authority_store.remove_authority(session, project_id, actor, authority_id)
        except (VocabularyError, PermissionError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.authority.removed",
            "access_authority",
            authority_id,
            {"project_id": str(project_id)},
        )
        session.commit()
