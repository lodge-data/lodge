"""Preflight invariants for resources frozen into a branch commit."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.project_branches.contract import CONVERSATION_PLANE_TABLES
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.documents.reports import Report
from backend.models.knowledge.entities import Entity, EntityRelationship, OntologySchema
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.project_branches import ProjectBranch

_EXPLICIT_NAMED_MODELS: dict[str, tuple[Any, str]] = {
    "agent_task": (WorkflowAgentTask, "name"),
    "entity_type": (EntityTypeDefinition, "name"),
    "relationship_type": (RelationshipTypeDefinition, "name"),
    "glossary_term": (GlossaryTerm, "term"),
    "report": (Report, "title"),
    # The asset registry resolves this kind to an execution record, while
    # copy-on-write forks the type definition.
    "ontology_operation": (OntologyOperationTypeDefinition, "display_name"),
    # Authored kinds the asset registry does not list (branch_authored_kinds).
    "function": (Function, "name"),
    "operational_rule": (OperationalRule, "name"),
    "site_model": (SiteModelVersion, "name"),
    # One row per project; it has no name, and names are compared only for
    # the name-unique kinds below.
    "ontology_schema": (OntologySchema, "id"),
}


def _forkable_named_models() -> dict[str, tuple[Any, str]]:
    """Derive every forkable named resource from the asset registry."""

    from backend.modules.assets.registry import all_kinds

    derived: dict[str, tuple[Any, str]] = {}
    for module in all_kinds():
        model = module.model_loader()
        if not hasattr(model, "project_branch_id"):
            continue
        if getattr(model, "__tablename__", "") in CONVERSATION_PLANE_TABLES:
            # Conversations record where work happened but are not owned by
            # the selected branch and never participate in copy-on-write.
            continue
        derived[module.kind.value] = (model, module.name_column)
    derived.update(_EXPLICIT_NAMED_MODELS)
    return derived


NAMED_MODELS = _forkable_named_models()

# Only kinds with a Main-side unique name constraint belong in this subset.
# Entity display names are not unique; promotion preserves their stable IDs.
_NAME_UNIQUE_KINDS = frozenset(
    {
        "workflow_automation",
        "app_workspace",
        "network_workspace",
        "agent_task",
        "entity_type",
        "relationship_type",
        "ontology_operation",
        "datatable",
        "transform",
        "web_corpus",
        "glossary_term",
        "function",
        "model",
    }
)
# The column Main's unique index covers, where it is not the kind's display
# column: an operation type is unique by ``name`` and shown by ``display_name``.
_UNIQUE_NAME_COLUMNS = {"ontology_operation": "name"}
NAME_UNIQUE_MODELS = {
    kind: (model, _UNIQUE_NAME_COLUMNS.get(kind, column))
    for kind, (model, column) in NAMED_MODELS.items()
    if kind in _NAME_UNIQUE_KINDS
}


def missing_committed_resource_names(
    session: Session,
    branch: ProjectBranch,
    committed: list[Any],
    named_models: Mapping[str, tuple[Any, str]] = NAMED_MODELS,
) -> list[str]:
    """Return committed live resources whose branch row has disappeared.

    A commit freezes identity and fingerprints, not a second copy of every
    resource payload. Promotion therefore still needs the branch-owned row.
    Validate that invariant in batches before merge starts instead of failing
    partway through promotion after the readiness report said the tree was
    sound. Deleted entries are tombstones and intentionally have no row.
    """

    entries_by_kind: dict[str, dict[Any, str]] = {}
    for entry in committed:
        if entry.change_type == "deleted":
            continue
        entries_by_kind.setdefault(entry.resource_kind, {})[entry.resource_id] = entry.display_name

    missing: list[str] = []
    for resource_kind, names_by_id in entries_by_kind.items():
        models: tuple[Any, ...]
        if resource_kind == "entity":
            models = (Entity,)
        elif resource_kind == "relationship":
            models = (EntityRelationship,)
        elif resource_kind == "ontology_operation":
            # Definitions and execution records intentionally share one
            # branch resource kind.
            models = (OntologyOperationTypeDefinition, OntologyOperationRun)
        else:
            named = named_models.get(resource_kind)
            models = (named[0],) if named is not None else ()

        found_ids: set[Any] = set()
        for model in models:
            if not hasattr(model, "project_branch_id"):
                continue
            found_ids.update(
                session.exec(
                    select(model.id)
                    .where(col(model.id).in_(set(names_by_id)))
                    .where(col(model.project_branch_id) == branch.id)
                    .where(col(model.project_id) == branch.project_id)
                    .execution_options(include_all_project_branches=True)
                ).all()
            )
        missing.extend(
            f"{resource_kind}: {display_name}"
            for resource_id, display_name in names_by_id.items()
            if resource_id not in found_ids
        )
    return sorted(missing)


def unresolved_entity_delete_dependencies(
    session: Session,
    branch: ProjectBranch,
    committed: list[Any],
) -> list[str]:
    """Find keeper or relationship changes missing from entity deletions."""

    deleted_entity_ids = {
        entry.logical_resource_id
        for entry in committed
        if entry.resource_kind == "entity" and entry.change_type == "deleted"
    }
    if not deleted_entity_ids:
        return []

    committed_relationship_ids = {
        entry.logical_resource_id for entry in committed if entry.resource_kind == "relationship"
    }
    references = session.exec(
        select(EntityRelationship)
        .where(EntityRelationship.project_id == branch.project_id)
        .where(main_owned_clause(EntityRelationship))
        .where(
            or_(
                col(EntityRelationship.from_entity_id).in_(deleted_entity_ids),
                col(EntityRelationship.to_entity_id).in_(deleted_entity_ids),
            )
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    missing = [
        f"{relationship.relationship_type}: {relationship.id}"
        for relationship in references
        if relationship.id not in committed_relationship_ids
    ]
    committed_entity_ids = {
        str(entry.resource_id) for entry in committed if entry.resource_kind == "entity"
    }
    missing.extend(
        f"keeper: {entry.details.get('dedup_keeper_name', entry.details['dedup_keeper_id'])}"
        for entry in committed
        if entry.resource_kind == "entity"
        and entry.change_type == "deleted"
        and entry.details.get("dedup_keeper_id")
        and entry.details["dedup_keeper_id"] not in committed_entity_ids
    )
    return sorted(missing)


__all__ = [
    "NAMED_MODELS",
    "NAME_UNIQUE_MODELS",
    "missing_committed_resource_names",
    "unresolved_entity_delete_dependencies",
]
