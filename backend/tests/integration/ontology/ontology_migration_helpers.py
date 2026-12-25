"""Integration tests for ontology rename + backfill."""

# ruff: noqa: F401

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.admin_ontology.migration import router as migration_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship, OntologySchema
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology import (
    EntityCountTooLargeError,
    InvalidNameError,
    NameCollisionError,
    PropertyNotFoundError,
    TypeNotFoundError,
    create_relationship_type,
    create_type_definition,
    rename_entity_type,
    rename_entity_type_property,
    rename_relationship_type,
)

pytestmark = pytest.mark.integration

_raw_create_type_definition = create_type_definition
_raw_create_relationship_type = create_relationship_type
_raw_rename_entity_type = rename_entity_type
_raw_rename_entity_type_property = rename_entity_type_property
_raw_rename_relationship_type = rename_relationship_type


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(migration_router, prefix="/api")
    from backend.api.auth import get_current_user, require_admin

    def _stub_admin() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[require_admin] = _stub_admin

    # Project-role gated now, so the same stub covers the

    # authenticated-user dependency these routes actually use.

    app.dependency_overrides[get_current_user] = _stub_admin
    return app


def _seed_project(db_session: Session, *, owner: User) -> Project:
    project = Project(
        id=uuid.uuid4(),
        name="P",
        description="",
        owner_id=owner.id,
    )
    db_session.add(project)
    db_session.flush()
    return project


def _ensure_project(
    db_session: Session,
    *,
    tenant_id: uuid.UUID | None,
    owner: User | None = None,
) -> Project:
    existing = db_session.scalar(
        select(Project)
        .where(Project.tenant_id == tenant_id)
        .order_by(Project.created_at.desc(), Project.id.desc())
    )
    if existing is None and tenant_id is not None:
        existing = db_session.scalar(
            select(Project).order_by(Project.created_at.desc(), Project.id.desc())
        )
    if existing is not None:
        return existing
    if owner is None:
        owner = User(
            id=uuid.uuid4(),
            email=f"migration-{uuid.uuid4()}@test.local",
            display_name="Migration Owner",
            hashed_password="x",
        )
        db_session.add(owner)
        db_session.flush()
    project = Project(
        id=uuid.uuid4(),
        name="P",
        description="",
        owner_id=owner.id,
        tenant_id=tenant_id,
    )
    db_session.add(project)
    db_session.flush()
    return project


def create_type_definition(
    db_session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs: object,
):
    project_id = project_id or _ensure_project(db_session, tenant_id=tenant_id).id
    return _raw_create_type_definition(
        db_session,
        tenant_id=tenant_id,
        project_id=project_id,
        **kwargs,
    )


def create_relationship_type(
    db_session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs: object,
):
    if project_id is None:
        from_entity_type = kwargs.get("from_entity_type")
        to_entity_type = kwargs.get("to_entity_type")
        for candidate_type in (from_entity_type, to_entity_type):
            if isinstance(candidate_type, str) and candidate_type != "*":
                row = db_session.scalar(
                    select(EntityTypeDefinition)
                    .where(EntityTypeDefinition.tenant_id == tenant_id)
                    .where(EntityTypeDefinition.name == candidate_type)
                    .order_by(
                        EntityTypeDefinition.updated_at.desc(), EntityTypeDefinition.id.desc()
                    )
                )
                if row is not None:
                    project_id = row.project_id
                    break
    project_id = project_id or _ensure_project(db_session, tenant_id=tenant_id).id
    return _raw_create_relationship_type(
        db_session,
        tenant_id=tenant_id,
        project_id=project_id,
        **kwargs,
    )


def rename_entity_type(
    db_session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs: object,
):
    if project_id is None and isinstance(kwargs.get("old_name"), str):
        row = db_session.scalar(
            select(EntityTypeDefinition)
            .where(EntityTypeDefinition.tenant_id == tenant_id)
            .where(EntityTypeDefinition.name == kwargs["old_name"])
            .order_by(EntityTypeDefinition.updated_at.desc(), EntityTypeDefinition.id.desc())
        )
        if row is not None:
            project_id = row.project_id
    project_id = project_id or _ensure_project(db_session, tenant_id=tenant_id).id
    return _raw_rename_entity_type(
        db_session,
        tenant_id=tenant_id,
        project_id=project_id,
        **kwargs,
    )


def rename_relationship_type(
    db_session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs: object,
):
    if project_id is None and isinstance(kwargs.get("old_name"), str):
        row = db_session.scalar(
            select(RelationshipTypeDefinition)
            .where(RelationshipTypeDefinition.tenant_id == tenant_id)
            .where(RelationshipTypeDefinition.name == kwargs["old_name"])
            .order_by(
                RelationshipTypeDefinition.updated_at.desc(),
                RelationshipTypeDefinition.id.desc(),
            )
        )
        if row is not None:
            project_id = row.project_id
    project_id = project_id or _ensure_project(db_session, tenant_id=tenant_id).id
    return _raw_rename_relationship_type(
        db_session,
        tenant_id=tenant_id,
        project_id=project_id,
        **kwargs,
    )


def rename_entity_type_property(
    db_session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    **kwargs: object,
):
    if project_id is None and isinstance(kwargs.get("type_name"), str):
        row = db_session.scalar(
            select(EntityTypeDefinition)
            .where(EntityTypeDefinition.tenant_id == tenant_id)
            .where(EntityTypeDefinition.name == kwargs["type_name"])
            .order_by(EntityTypeDefinition.updated_at.desc(), EntityTypeDefinition.id.desc())
        )
        if row is not None:
            project_id = row.project_id
    project_id = project_id or _ensure_project(db_session, tenant_id=tenant_id).id
    return _raw_rename_entity_type_property(
        db_session,
        tenant_id=tenant_id,
        project_id=project_id,
        **kwargs,
    )


def _migration_body(
    db_session: Session, *, tenant_id: uuid.UUID | None, **fields: object
) -> dict[str, object]:
    project = _ensure_project(db_session, tenant_id=tenant_id)
    return {"project_id": str(project.id), **fields}


def _seed_entity(
    db_session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None = None,
    entity_type: str = "person",
    canonical_name: str = "Alice",
    properties: dict | None = None,
) -> Entity:
    row = Entity(
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        canonical_name=canonical_name,
        aliases=[],
        properties=properties or {},
    )
    db_session.add(row)
    db_session.flush()
    return row


__all__ = [name for name in globals() if not name.startswith("__")]
