"""GraphQL node types exposed by the Lodge gateway."""

from __future__ import annotations

from typing import Optional

import strawberry
from strawberry.scalars import JSON


@strawberry.type
class TenantNode:
    id: strawberry.ID
    name: str
    slug: str
    status: str


@strawberry.type
class ProjectNode:
    id: strawberry.ID
    name: str
    description: Optional[str]
    tenant_id: Optional[strawberry.ID]
    owner_id: Optional[strawberry.ID]


@strawberry.type
class DocumentNode:
    id: strawberry.ID
    title: Optional[str]
    project_id: strawberry.ID
    tenant_id: Optional[strawberry.ID]
    mime_type: Optional[str]


@strawberry.type
class EntityNode:
    id: strawberry.ID
    project_id: strawberry.ID
    entity_type: str
    canonical_name: Optional[str]
    aliases: list[str]
    properties: JSON
    mention_count: int
    context_summary: str


@strawberry.type
class MeNode:
    user_id: strawberry.ID
    email: str
    display_name: str
    is_admin: bool
    tenant_id: Optional[strawberry.ID]


__all__ = [
    "DocumentNode",
    "EntityNode",
    "MeNode",
    "ProjectNode",
    "TenantNode",
]
