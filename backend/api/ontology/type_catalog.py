"""``GET /ontology/catalog``: the types of every project the caller can read."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import require_scopes
from backend.modules.ontology.type_catalog import build_type_catalog, catalog_tenant_id

router = APIRouter()


class CatalogEntityType(BaseModel):
    id: uuid.UUID
    name: str
    display_name: str
    description: str | None
    stratum: str
    parent_type: str | None
    deprecated: bool
    properties: list[dict[str, Any]] = Field(description="The type's property definitions.")
    entity_count: int | None = Field(
        description=(
            "Live entities of this type the caller can read, merged members and archived "
            "entities excluded. Null when the caller may list the project's types but not "
            "read its entities."
        )
    )


class CatalogRelationshipType(BaseModel):
    id: uuid.UUID
    name: str
    display_name: str
    description: str | None
    from_entity_type: str
    to_entity_type: str
    cardinality: str
    deprecated: bool
    properties: list[dict[str, Any]] = Field(description="The type's property definitions.")


class CatalogProjectOut(BaseModel):
    project_id: uuid.UUID
    project_name: str
    entity_types: list[CatalogEntityType]
    relationship_types: list[CatalogRelationshipType]


class OntologyCatalog(BaseModel):
    projects: list[CatalogProjectOut] = Field(
        description="One entry per readable project, ordered by name, each project's types by name."
    )


@router.get(
    "/catalog",
    response_model=OntologyCatalog,
    dependencies=[Depends(require_scopes("read:entities"))],
)
def get_ontology_catalog(user: AuthUser = Depends(get_current_user)) -> OntologyCatalog:
    """List entity and relationship types from every project you can read.

    Types are grouped by owning project and read from each project's Main, whatever
    branch the request carries. Use a type from another project by addressing that
    project: pass its `project_id` to the entity routes. Nothing is imported or
    referenced, and the listing grants nothing beyond what you can already read.
    Entity counts come through row-level security, so they count only the records
    you can read. The catalog covers one tenant: yours, or the one named by `X-Tenant-Id`.
    """

    with get_session() as session:
        tenant_id = catalog_tenant_id(session, user)
        if tenant_id is None:
            raise HTTPException(
                status_code=400,
                detail="Tenant context required: send X-Tenant-Id. The catalog spans one tenant.",
            )
        catalog = build_type_catalog(session, user, tenant_id)
        return OntologyCatalog(
            projects=[
                CatalogProjectOut(
                    project_id=entry.project_id,
                    project_name=entry.name,
                    entity_types=[
                        CatalogEntityType(
                            id=row.id,
                            name=row.name,
                            display_name=row.display_name,
                            description=row.description,
                            stratum=row.stratum,
                            parent_type=row.parent_type,
                            deprecated=catalog.deprecated(row),
                            properties=row.properties,
                            entity_count=catalog.entity_count(entry, row.name),
                        )
                        for row in entry.entity_types
                    ],
                    relationship_types=[
                        CatalogRelationshipType(
                            id=row.id,
                            name=row.name,
                            display_name=row.display_name,
                            description=row.description,
                            from_entity_type=row.from_entity_type,
                            to_entity_type=row.to_entity_type,
                            cardinality=row.cardinality,
                            deprecated=catalog.deprecated(row),
                            properties=row.properties,
                        )
                        for row in entry.relationship_types
                    ],
                )
                for entry in catalog.projects
            ]
        )
