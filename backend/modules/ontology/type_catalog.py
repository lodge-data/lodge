"""The type catalog: every project's entity and relationship types the caller can read.

A reader of project A reads A's types and entities from anywhere in the tenant
(rule 2 of the shared ontology), so a surface that lets a person or agent see
what exists needs one place that lists it. The catalog is that place. It reads
each owning project's Main, whatever branch the request carries, and groups the
types by owning project.

Cost does not grow with the project count. Types are one query per kind, and
live entity counts are one aggregate over all readable projects. Counts run on
the caller's governed session, so row-level security decides which entities are
counted. Two situations need the per-project aggregate that other surfaces use,
and only for the projects they apply to: a project whose records the caller is
restricted on under some operation (an ``aggregate`` restriction must exclude
its records from a count) and a project whose active graph revision has no
persisted membership (merged members must not be counted twice).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.auth.project_access import visible_project_ids
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.tenant_context import get_tenant_id, set_current_tenant_id
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.policies.compliance_gates import verify_project_export_controls
from backend.core.policies.project_policy import ProjectPolicyOperation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_ids
from backend.modules.ontology.read_model_entities import active_entity_counts_by_type
from backend.modules.tenants.limits import infer_single_active_tenant_id

SCHEMA_READ = "ontology.schema.read"
DATA_READ = "ontology.data.read"

_COUNTS_SQL = f"""
WITH scope AS (
    SELECT s.project_id, s.revision_id, p.tenant_id,
           lodge_project_unrestricted_access(s.project_id)
           AND (s.revision_id IS NULL OR EXISTS (
               SELECT 1 FROM entity_graph_effective_membership_completions completion
               WHERE completion.revision_id = s.revision_id)) AS direct
    FROM unnest(CAST(:project_ids AS uuid[]), CAST(:revision_ids AS uuid[]))
         AS s(project_id, revision_id)
    JOIN projects p ON p.id = s.project_id
)
SELECT entity_row.project_id, entity_row.entity_type, count(*)::bigint
FROM scope
JOIN entities entity_row ON entity_row.project_id = scope.project_id
WHERE scope.direct
  AND entity_row.archived_at IS NULL
  AND {main_owned_sql("entity_row", table="entities")}
  AND entity_row.tenant_id IS NOT DISTINCT FROM scope.tenant_id
  AND NOT EXISTS (
      SELECT 1 FROM entity_graph_effective_memberships merged
      WHERE merged.revision_id = scope.revision_id
        AND merged.member_entity_id = entity_row.id
        AND merged.canonical_entity_id <> merged.member_entity_id)
GROUP BY entity_row.project_id, entity_row.entity_type
UNION ALL
SELECT scope.project_id, NULL, NULL FROM scope WHERE NOT scope.direct
"""


@dataclass
class CatalogProject:
    project_id: uuid.UUID
    name: str
    #: Whether live entity counts are included: the caller reads the data too.
    counts: bool
    entity_types: list[EntityTypeDefinition] = field(default_factory=list)
    relationship_types: list[RelationshipTypeDefinition] = field(default_factory=list)


@dataclass
class TypeCatalog:
    projects: list[CatalogProject]
    #: (project id, entity type name) -> live entities the caller can read.
    entity_counts: dict[tuple[uuid.UUID, str], int]

    def entity_count(self, project: CatalogProject, type_name: str) -> int | None:
        """Live entities of a type the caller can read, or ``None`` when the project's
        data is not readable to them. A type with no entities counts 0."""

        if not project.counts:
            return None
        return self.entity_counts.get((project.project_id, type_name), 0)

    @staticmethod
    def deprecated(row: EntityTypeDefinition | RelationshipTypeDefinition) -> bool:
        """Whether a type definition is deprecated."""

        return row.deprecated_at is not None


def _may_list(session: Session, user: Any, project_id: uuid.UUID) -> bool:
    """Whether the caller may list this project's types, by the rule of its own listing."""

    try:
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
    except HTTPException:
        return False
    return True


def catalog_tenant_id(session: Session, user: Any) -> uuid.UUID | None:
    """The one tenant the catalog covers: the request's, else the caller's home tenant.

    A managed single-tenant install with neither falls back to its only tenant.
    ``None`` means the caller must say which tenant (``X-Tenant-Id``), because the
    catalog never spans tenants.
    """

    tenant_id = get_tenant_id() or getattr(user, "tenant_id", None)
    return tenant_id or infer_single_active_tenant_id(session)


def _readable_catalog_projects(
    session: Session, user: Any, tenant_id: uuid.UUID
) -> dict[uuid.UUID, bool]:
    """Projects whose types the caller may list, mapped to whether they may count data."""

    readable: dict[uuid.UUID, bool] = {}
    for project_id in visible_project_ids(session, user, tenant_id=tenant_id):
        authz = resolve_project_authz(session, project_id, user)
        if authz is None or not authz.can(SCHEMA_READ) or not _may_list(session, user, project_id):
            continue
        readable[project_id] = authz.can(DATA_READ)
    return readable


def _entity_counts(
    session: Session, projects: dict[uuid.UUID, Project]
) -> dict[tuple[uuid.UUID, str], int]:
    if not projects:
        return {}
    project_ids = sorted(projects, key=str)
    revisions = active_entity_graph_revision_ids(session, project_ids=tuple(project_ids))
    rows = session.execute(
        text(_COUNTS_SQL),
        {
            "project_ids": project_ids,
            "revision_ids": [revisions.get(project_id) for project_id in project_ids],
        },
    ).all()
    counts: dict[tuple[uuid.UUID, str], int] = {}
    per_project = []
    for project_id, entity_type, count in rows:
        if entity_type is None:
            per_project.append(project_id)
        else:
            counts[(project_id, entity_type)] = int(count)
    for project_id in per_project:
        aggregate = active_entity_counts_by_type(
            session, project_id=project_id, tenant_id=projects[project_id].tenant_id
        )
        counts.update({(project_id, name): count for name, count in aggregate.items()})
    return counts


def build_type_catalog(session: Session, user: Any, tenant_id: uuid.UUID) -> TypeCatalog:
    """The catalog of Main across every project of ``tenant_id`` the caller can read."""

    set_current_tenant_id(tenant_id)
    with selected_branch_scope(None):
        readable = _readable_catalog_projects(session, user, tenant_id)
        if not readable:
            return TypeCatalog(projects=[], entity_counts={})
        project_ids = list(readable)
        rows = {
            project.id: project
            for project in session.exec(
                select(Project)
                .where(col(Project.id).in_(project_ids))
                .where(col(Project.tenant_id) == tenant_id)
            )
        }
        entries = {
            project_id: CatalogProject(project_id, rows[project_id].name, readable[project_id])
            for project_id in readable
            if project_id in rows
        }
        for entity_type in session.exec(
            select(EntityTypeDefinition)
            .where(col(EntityTypeDefinition.project_id).in_(list(entries)))
            .order_by(col(EntityTypeDefinition.name), col(EntityTypeDefinition.id))
        ):
            entries[entity_type.project_id].entity_types.append(entity_type)
        for relationship_type in session.exec(
            select(RelationshipTypeDefinition)
            .where(col(RelationshipTypeDefinition.project_id).in_(list(entries)))
            .order_by(col(RelationshipTypeDefinition.name), col(RelationshipTypeDefinition.id))
        ):
            entries[relationship_type.project_id].relationship_types.append(relationship_type)
        counted = {
            project_id: rows[project_id] for project_id, entry in entries.items() if entry.counts
        }
        ordered = sorted(
            entries.values(), key=lambda entry: (entry.name.lower(), str(entry.project_id))
        )
        return TypeCatalog(projects=ordered, entity_counts=_entity_counts(session, counted))


__all__ = ["CatalogProject", "TypeCatalog", "build_type_catalog", "catalog_tenant_id"]
