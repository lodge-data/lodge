"""Installed names: a template name the target already uses gets the lowest free suffix.

Operation types, functions, agent tasks and pipelines have unique active names
per project on Main. An installed one keeps its template name when it is free,
otherwise takes ``<name>_<n>`` for the lowest ``n`` from 2 that is free, both
in the target and among the names this install already chose. A suffixed name
longer than the kind's name column is refused, never shortened.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.pipelines import ManagedPipelineDefinition
from backend.modules.app_templates.errors import AppTemplateConflict

if TYPE_CHECKING:
    from backend.modules.app_templates.fit import Item

#: Item kind -> the model whose active names must stay unique.
NAMED_KINDS: dict[str, Any] = {
    "function": Function,
    "agent task": WorkflowAgentTask,
    "pipeline": ManagedPipelineDefinition,
    "operation type": OntologyOperationTypeDefinition,
}


def name_limit(kind: str) -> int:
    model = NAMED_KINDS[kind]
    return int(model.__table__.columns["name"].type.length)


def taken_names(session: Session, project_id: uuid.UUID) -> dict[str, set[str]]:
    """The active Main names of each named kind. Call in the target's tenant scope."""
    taken: dict[str, set[str]] = {}
    for kind, model in NAMED_KINDS.items():
        query = (
            select(model.name)
            .where(model.project_id == project_id)
            .where(main_owned_clause(model.project_branch_id))
        )
        if model is OntologyOperationTypeDefinition:
            query = query.where(model.status == "active")
        else:
            query = query.where(col(model.archived_at).is_(None))
        taken[kind] = set(session.exec(query).all())
    return taken


def free_name(name: str, taken: set[str], *, kind: str, limit: int) -> str:
    """``name`` or its lowest free numeric suffix; records the choice in ``taken``."""
    chosen = name
    suffix = 2
    while chosen in taken:
        chosen = f"{name}_{suffix}"
        suffix += 1
    if len(chosen) > limit:
        raise AppTemplateConflict(
            f"The project already has a {kind} named {name!r}, and the next free name "
            f"{chosen!r} is longer than the {limit}-character limit. Rename the existing "
            f"{kind} and install again."
        )
    taken.add(chosen)
    return chosen


def installed_names(items: Iterable[Item], taken: dict[str, set[str]]) -> dict[uuid.UUID, str]:
    """The name each item installs under, free in the project, for the kinds that rename."""
    return {
        item.asset.source_id: free_name(
            item.asset.payload["name"],
            taken[item.asset.kind],
            kind=item.asset.kind,
            limit=name_limit(item.asset.kind),
        )
        for item in items
        if item.asset.kind in taken
    }
