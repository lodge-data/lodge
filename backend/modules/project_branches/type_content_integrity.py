"""Verify committed ontology type definitions against their branch content."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.project_branches import ProjectBranch


def changed_type_names(session: Session, branch: ProjectBranch, entries: list[Any]) -> list[str]:
    """A legacy or changed hash cannot authorize promotion of a live definition."""
    changed: list[str] = []
    for kind, model in (
        ("entity_type", EntityTypeDefinition),
        ("relationship_type", RelationshipTypeDefinition),
    ):
        types = [
            entry
            for entry in entries
            if entry.resource_kind == kind and entry.change_type != "deleted"
        ]
        if not types:
            continue
        rows = session.exec(
            select(model)
            .where(col(model.id).in_([entry.resource_id for entry in types]))
            .where(model.project_id == branch.project_id)
            .where(model.tenant_id == branch.tenant_id)
            .where(model.project_branch_id == branch.id)
            .execution_options(include_all_project_branches=True)
        ).all()
        hashes = {row.id: scoped_object_fingerprint(row) for row in rows}
        changed.extend(
            entry.display_name
            for entry in types
            if not (entry.details or {}).get("row_fingerprint")
            or hashes.get(entry.resource_id) != (entry.details or {}).get("row_fingerprint")
        )
    return changed
