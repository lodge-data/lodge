"""Branch write cases for public create routes in a project that already has Main data.

A create from a branch must land on the branch and leave Main's rows as they
were, including the Main record the create builds on (a type, an operation type,
the contract a new contract version supersedes, a document a quote is checked
against).
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.workspaces.app import AppWorkspace
from backend.tests.support.branch_main_writes import BranchWriteCase, main_row
from backend.tests.support.branch_main_writes_operations import _seed_operations
from backend.tests.support.branch_main_writes_resolution import _seed_with_run

_QUOTE = "Harbor City Bank opened its Madison branch in 1998."


def _main_ids(session: Session, model: type, project_id: Any) -> set[Any]:
    session.expire_all()
    rows = session.exec(
        select(model)
        .where(col(model.project_id) == project_id)
        .where(col(model.project_branch_id).is_(None))
        .execution_options(include_all_project_branches=True)
    ).all()
    return {row.id for row in rows}


def _with_main_snapshot(seed, models: tuple[type, ...]):
    """Wrap a seed so the context remembers which Main rows existed before."""

    def wrapped(session: Session, project: Project, user: User) -> dict[str, Any]:
        context = seed(session, project, user)
        context["main_before"] = {model: _main_ids(session, model, project.id) for model in models}
        return context

    return wrapped


def _no_new_main_rows(session: Session, context: dict[str, Any]) -> None:
    for model, before in context["main_before"].items():
        assert _main_ids(session, model, context["project"].id) == before, model.__name__


def _seed_schema(session: Session, project: Project, user: User) -> dict[str, Any]:
    context = _seed_operations(session, project, user)
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    session.add(EntityTypeDefinition(**scoped, name="person", display_name="Person"))
    document = Document(**scoped, title="Bank history", source_path="history.txt")
    session.add(document)
    session.flush()
    session.add(
        DocumentChunk(
            **scoped, document_id=document.id, chunk_index=0, content=f"{_QUOTE} It grew."
        )
    )
    session.commit()
    return {**context, "document": document}


_SCHEMA_MODELS = (
    Entity,
    EntityTypeDefinition,
    RelationshipTypeDefinition,
    OntologyOperationTypeDefinition,
    OperationalRule,
    Function,
    SpreadsheetWorkspace,
    AppWorkspace,
    Document,
)


def _post(url: str, body):
    def request(context: dict[str, Any], attempt: int):
        return ("POST", url, body(context, attempt))

    return request


def _project(context: dict[str, Any]) -> str:
    return str(context["project"].id)


def _contract_still_in_force(session: Session, context: dict[str, Any]) -> None:
    contract = main_row(session, EntityResolutionContract, context["contract"].id)
    assert contract.enabled is True
    assert contract.qa_sample_size == 25
    _no_new_main_rows(session, context)


def _case(route: str, url: str, body) -> BranchWriteCase:
    return BranchWriteCase(
        route=route,
        seed=_with_main_snapshot(_seed_schema, _SCHEMA_MODELS),
        request=_post(url, body),
        verify_main=_no_new_main_rows,
    )


CREATE_CASES: list[BranchWriteCase] = [
    _case(
        "POST /api/ontology/entities",
        "/api/ontology/entities",
        lambda c, a: {
            "project_id": _project(c),
            "entity_type": "person",
            "canonical_name": f"New Person {a}",
        },
    ),
    _case(
        "POST /api/admin/entity-types",
        "/api/admin/entity-types",
        lambda c, a: {"project_id": _project(c), "name": f"vehicle_{a}", "display_name": "Car"},
    ),
    _case(
        "POST /api/admin/relationship-types",
        "/api/admin/relationship-types",
        lambda c, a: {
            "project_id": _project(c),
            "name": f"mentors_{a}",
            "display_name": "Mentors",
            "from_entity_type": "person",
            "to_entity_type": "person",
            "cardinality": "many_to_many",
        },
    ),
    _case(
        "POST /api/ontology/operation-types",
        "/api/ontology/operation-types",
        lambda c, a: {
            "project_id": _project(c),
            "name": f"call_church_{a}",
            "display_name": "Call church",
            "target_entity_type": "church",
            "execution_adapter": "noop",
        },
    ),
    _case(
        "POST /api/ontology/operational-rules",
        "/api/ontology/operational-rules",
        lambda c, a: {
            "project_id": _project(c),
            "name": f"Nightly review {a}",
            "entity_type": "church",
            "trigger_kind": "schedule",
            "trigger_config": {"schedule": "0 2 * * *"},
            "operation_type_id": str(c["operation_type"].id),
        },
    ),
    _case(
        "POST /api/ontology/functions",
        "/api/ontology/functions",
        lambda c, a: {
            "project_id": _project(c),
            "name": f"Echo {a}",
            "source_code": c["function"].source_code,
        },
    ),
    _case(
        "POST /api/spreadsheet-workspaces",
        "/api/spreadsheet-workspaces",
        lambda c, a: {"project_id": _project(c), "name": f"Sheet {a}"},
    ),
    _case(
        "POST /api/app-workspaces",
        "/api/app-workspaces",
        lambda c, a: {"project_id": _project(c), "name": f"App {a}"},
    ),
    BranchWriteCase(
        route="POST /api/documents/{document_id}/verify-quote",
        seed=_with_main_snapshot(_seed_schema, _SCHEMA_MODELS),
        request=lambda c, _a: (
            "POST",
            f"/api/documents/{c['document'].id}/verify-quote",
            {"quote": _QUOTE, "chunk_index": 0},
        ),
        verify_main=_no_new_main_rows,
    ),
    BranchWriteCase(
        route="POST /api/admin/entity-resolution-contracts",
        seed=_with_main_snapshot(_seed_with_run(None), (EntityResolutionContract,)),
        request=_post(
            "/api/admin/entity-resolution-contracts",
            lambda c, a: {
                "project_id": _project(c),
                "entity_type_name": "publication",
                "strategy": "deterministic_only",
                "hard_identifier_namespaces": ["doi"],
                "qa_sample_size": 10 + a,
            },
        ),
        verify_main=_contract_still_in_force,
        ok_statuses=(200, 201),
    ),
]
