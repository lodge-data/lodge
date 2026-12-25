"""Read-only GraphQL query root."""

from __future__ import annotations

import uuid
from typing import Optional, cast

import strawberry
from fastapi import HTTPException
from sqlmodel import col, select
from strawberry.scalars import JSON

from backend.api.graphql_gateway.context import GraphQLContext, tenant_scope
from backend.api.graphql_gateway.types import (
    DocumentNode,
    EntityNode,
    MeNode,
    ProjectNode,
    TenantNode,
)
from backend.core.auth.project_access import (
    verify_project_access,
    visible_project_ids,
)
from backend.core.authz.resolver import resolve_project_authz
from backend.core.db.session import get_session
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.read_model_entities import active_entities_for_project
from backend.modules.permissions.data_access.property_values import readable_values


@strawberry.type
class Query:
    @strawberry.field(description="The calling user's identity.")
    def me(self, info: strawberry.Info) -> MeNode:
        ctx: GraphQLContext = info.context
        user = ctx.user
        return MeNode(  # type: ignore[call-arg]
            user_id=strawberry.ID(user.user_id),
            email=user.email,
            display_name=user.display_name,
            is_admin=user.is_admin,
            tenant_id=strawberry.ID(str(user.tenant_id)) if user.tenant_id else None,
        )

    @strawberry.field(
        description=(
            "Tenants visible to the caller. Admins see all; non-admins see only their home tenant."
        )
    )
    def tenants(self, info: strawberry.Info) -> list[TenantNode]:
        ctx: GraphQLContext = info.context
        with get_session() as session:
            stmt = select(Tenant)
            if not ctx.user.is_admin:
                if ctx.user.tenant_id is None:
                    return []
                stmt = stmt.where(col(Tenant.id) == ctx.user.tenant_id)
            rows = list(session.scalars(stmt))
            return [
                TenantNode(  # type: ignore[call-arg]
                    id=strawberry.ID(str(row.id)),
                    name=row.name,
                    slug=row.slug,
                    status=row.status,
                )
                for row in rows
            ]

    @strawberry.field(description="Projects the caller has access to.")
    def projects(
        self,
        info: strawberry.Info,
        limit: int = 50,
    ) -> list[ProjectNode]:
        ctx: GraphQLContext = info.context
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")
        with get_session() as session:
            project_ids = visible_project_ids(session, ctx.user)
            if not project_ids:
                return []
            stmt = select(Project).where(col(Project.id).in_(list(project_ids)))
            stmt = stmt.order_by(col(Project.created_at).desc()).limit(limit)
            rows = list(session.scalars(stmt))
            return [
                ProjectNode(  # type: ignore[call-arg]
                    id=strawberry.ID(str(row.id)),
                    name=row.name,
                    description=row.description,
                    tenant_id=strawberry.ID(str(row.tenant_id)) if row.tenant_id else None,
                    owner_id=strawberry.ID(str(row.owner_id)) if row.owner_id else None,
                )
                for row in rows
            ]

    @strawberry.field(description="A single project by id (tenant-scoped for non-admins).")
    def project(self, info: strawberry.Info, id: strawberry.ID) -> Optional[ProjectNode]:
        ctx: GraphQLContext = info.context
        try:
            project_id = uuid.UUID(str(id))
        except (ValueError, TypeError):
            return None
        with get_session() as session:
            try:
                row = verify_project_access(
                    session, project_id, ctx.user, capability="project.read"
                )
            except HTTPException:
                return None
            return ProjectNode(  # type: ignore[call-arg]
                id=strawberry.ID(str(row.id)),
                name=row.name,
                description=row.description,
                tenant_id=strawberry.ID(str(row.tenant_id)) if row.tenant_id else None,
                owner_id=strawberry.ID(str(row.owner_id)) if row.owner_id else None,
            )

    @strawberry.field(description="Documents within a project the caller can see.")
    def documents(
        self,
        info: strawberry.Info,
        project_id: strawberry.ID,
        limit: int = 50,
    ) -> list[DocumentNode]:
        ctx: GraphQLContext = info.context
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")
        try:
            pid = uuid.UUID(str(project_id))
        except (ValueError, TypeError):
            return []
        with get_session() as session:
            try:
                verify_project_access(session, pid, ctx.user, capability="asset.read.metadata")
            except HTTPException:
                return []
            stmt = (
                select(Document)
                .where(col(Document.project_id) == pid)
                .order_by(col(Document.created_at).desc())
                .limit(limit)
            )
            rows = list(session.scalars(stmt))
            return [
                DocumentNode(  # type: ignore[call-arg]
                    id=strawberry.ID(str(row.id)),
                    title=getattr(row, "title", None),
                    project_id=strawberry.ID(str(row.project_id)),
                    tenant_id=strawberry.ID(str(row.tenant_id)) if row.tenant_id else None,
                    mime_type=getattr(row, "mime_type", None),
                )
                for row in rows
            ]

    @strawberry.field(description="Ontology entities within a project the caller can see.")
    def entities(
        self,
        info: strawberry.Info,
        project_id: strawberry.ID,
        entity_type: Optional[str] = None,
        limit: int = 50,
    ) -> list[EntityNode]:
        ctx: GraphQLContext = info.context
        if limit < 1 or limit > 200:
            raise ValueError("limit must be between 1 and 200")
        try:
            pid = uuid.UUID(str(project_id))
        except (ValueError, TypeError):
            return []
        scope = tenant_scope(ctx.user)
        with get_session() as session:
            project = session.get(Project, pid)
            if project is None:
                return []
            if scope is not None and project.tenant_id != scope:
                return []
            # Only project members read its entities.
            if resolve_project_authz(session, pid, ctx.user) is None:
                return []
            rows = active_entities_for_project(
                session,
                project_id=pid,
                tenant_id=project.tenant_id,
                entity_type=entity_type,
                limit=limit,
                offset=0,
            )
            # Row-level security returned only entities the caller may read;
            # each node carries its open values plus the restricted values the
            # caller may read, rejoined for the whole page in one statement.
            restricted = readable_values(session, AssetKind.ENTITY, [row.id for row in rows])
            nodes: list[EntityNode] = []
            for row in rows:
                private = dict(restricted.get(row.id, {}))
                summary = private.pop("__lodge_context_summary__", row.context_summary)
                nodes.append(
                    EntityNode(  # type: ignore[call-arg]
                        id=strawberry.ID(str(row.id)),
                        project_id=strawberry.ID(str(row.project_id)),
                        entity_type=row.entity_type,
                        canonical_name=row.canonical_name,
                        aliases=list(row.aliases or []),
                        properties=cast(JSON, {**dict(row.properties or {}), **private}),
                        mention_count=row.mention_count or 0,
                        context_summary=summary
                        if summary is not None
                        else row.context_summary or "",
                    )
                )
            return nodes


__all__ = ["Query"]
