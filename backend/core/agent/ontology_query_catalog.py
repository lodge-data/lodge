"""``query_ontology list_readable_projects``: where the agent learns which projects it can read."""

from __future__ import annotations

import uuid
from typing import Any


def readable_project_catalog(
    session: Any, *, auth_user: Any | None, tenant_id: uuid.UUID | None
) -> dict[str, Any]:
    """Projects the acting person can read, each with its entity types and counts.

    The same listing ``GET /ontology/catalog`` serves, in the compact form an agent
    reads. A principal confined to one project lists only that project.
    """

    from backend.modules.ontology.type_catalog import build_type_catalog

    if auth_user is None or tenant_id is None:
        return {"projects": []}
    catalog = build_type_catalog(session, auth_user, tenant_id)
    return {
        "projects": [
            {
                "project_id": str(entry.project_id),
                "name": entry.name,
                "entity_types": [
                    {
                        "entity_type": row.name,
                        "count": catalog.entity_count(entry, row.name),
                        "deprecated": catalog.deprecated(row),
                    }
                    for row in entry.entity_types
                ],
                "relationship_types": [
                    {
                        "relationship_type": row.name,
                        "from": row.from_entity_type,
                        "to": row.to_entity_type,
                    }
                    for row in entry.relationship_types
                ],
            }
            for entry in catalog.projects
        ]
    }


__all__ = ["readable_project_catalog"]
