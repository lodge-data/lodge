"""Authored resources a branch creates reach Main when the branch merges.

Functions, operational rules, the ontology schema and property definitions
were purged at merge: none of them was a change-tracked kind and no merge path
promoted them, so the work disappeared without an error.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_authored_kinds import AUTHORED_KINDS
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity, OntologySchema
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.projects.projects import Project
from backend.modules.ontology.property_filters import (
    PropertyFilter,
    build_property_filter_clause,
)
from backend.modules.ontology.property_values import (
    ensure_property_definitions,
    sync_entity_property_values,
)
from backend.modules.ontology.property_values.service import property_definitions_for_project
from backend.modules.ontology.rules.authorship import write_operational_rule
from backend.modules.project_branches.branch_resource_integrity import NAMED_MODELS
from backend.modules.project_branches.merge_authored import AUTHORED_MODELS
from backend.tests.integration.branches.branch_merge_helpers import (
    commit_kinds,
    ledger_kinds,
    merge,
    new_branch,
)

pytestmark = pytest.mark.integration


def _function(project: Project, name: str) -> Function:
    return Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        source_code="def run(rows):\n    return rows\n",
    )


def _all(session: Session, model: type, *where: object) -> list:
    return list(
        session.exec(
            select(model).where(*where).execution_options(include_all_project_branches=True)
        ).all()
    )


def test_every_authored_kind_is_recorded_forkable_and_promotable() -> None:
    # The write guard records a table under its AUTHORED_KINDS kind only if
    # that kind is in NAMED_MODELS, and merge promotes it only through
    # AUTHORED_MODELS; the three must name the same model.
    assert {authored.kind for authored in AUTHORED_KINDS.values()} == set(AUTHORED_MODELS)
    for table, authored in AUTHORED_KINDS.items():
        model, _name = NAMED_MODELS[authored.kind]
        assert model is AUTHORED_MODELS[authored.kind]
        assert model.__tablename__ == table


@pytest.mark.usefixtures("acting_admin")
def test_workflow_function_merges_with_the_workflow_that_runs_it(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        function = _function(project, "score_leads")
        workflow = ManagedPipelineDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="Lead scoring"
        )
        db_session.add_all([function, workflow])
        db_session.flush()
        db_session.add(
            ManagedPipelineNode(
                tenant_id=project.tenant_id,
                project_id=project.id,
                definition_id=workflow.id,
                node_key="score",
                node_type="function_run",
                display_name="Score",
                config={"function_id": str(function.id)},
            )
        )
        db_session.commit()
        function_id, workflow_id = function.id, workflow.id
    assert ledger_kinds(db_session, branch)[function_id] == "function"

    # Only the workflow is staged: the function it runs must come with it.
    commit_kinds(db_session, branch, {"workflow_automation"})
    merge(db_session, branch)

    node = _all(db_session, ManagedPipelineNode, ManagedPipelineNode.definition_id == workflow_id)
    assert node[0].project_branch_id is None
    promoted = db_session.get(Function, uuid.UUID(node[0].config["function_id"]))
    assert promoted is not None
    assert promoted.project_branch_id is None
    assert promoted.name == "score_leads"


def test_committed_function_refuses_a_name_main_took_after_the_fork(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        db_session.add(_function(project, "normalize"))
        db_session.commit()
    db_session.add(_function(project, "normalize"))
    db_session.commit()
    commit_kinds(db_session, branch, {"function"})

    with pytest.raises(ValueError, match="no_live_name_conflicts"):
        merge(db_session, branch)
    db_session.rollback()
    main = _all(db_session, Function, Function.name == "normalize")
    assert [row.project_branch_id for row in main].count(None) == 1


def test_rule_merges_armed_with_its_branch_operation_type(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        operation_type = OntologyOperationTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="escalate_ticket",
            display_name="Escalate ticket",
            target_entity_type="ticket",
            parameter_schema={},
            effect_schema={},
        )
        db_session.add(operation_type)
        db_session.flush()
        rule = write_operational_rule(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            values={
                "name": "Escalate stale tickets",
                "operation_type_id": str(operation_type.id),
                "trigger_kind": "property_changed",
                "trigger_config": {},
            },
        )
        rule.enabled = True
        db_session.add(rule)
        db_session.commit()
        rule_id = rule.id

    commit_kinds(db_session, branch, {"operational_rule"})
    merge(db_session, branch)

    promoted = db_session.get(OperationalRule, rule_id)
    assert promoted is not None
    assert promoted.project_branch_id is None
    assert promoted.enabled is True
    dependency = db_session.get(OntologyOperationTypeDefinition, promoted.operation_type_id)
    assert dependency is not None and dependency.project_branch_id is None


def test_branch_schema_becomes_mains_when_main_has_none(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        schema = OntologySchema(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_types=[{"name": "parish", "properties": []}],
        )
        db_session.add(schema)
        db_session.commit()

    commit_kinds(db_session, branch, {"ontology_schema"})
    merge(db_session, branch)

    rows = _all(db_session, OntologySchema, OntologySchema.project_id == project.id)
    assert [(row.project_branch_id, row.entity_types[0]["name"]) for row in rows] == [
        (None, "parish")
    ]


def test_branch_schema_folds_into_a_schema_main_created_after_the_fork(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        db_session.add(
            OntologySchema(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_types=[
                    {"name": "parish", "description": "branch"},
                    {"name": "diocese"},
                ],
                relationship_types=[{"name": "belongs_to"}],
            )
        )
        db_session.commit()
    db_session.add(
        OntologySchema(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_types=[{"name": "parish", "description": "main"}],
        )
    )
    db_session.commit()

    commit_kinds(db_session, branch, {"ontology_schema"})
    merge(db_session, branch)

    [main] = _all(db_session, OntologySchema, OntologySchema.project_id == project.id)
    assert main.project_branch_id is None
    assert main.entity_types == [
        {"name": "parish", "description": "main"},
        {"name": "diocese"},
    ]
    assert main.relationship_types == [{"name": "belongs_to"}]


def test_branch_property_definitions_reach_main_and_filter(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        tower = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="building",
            canonical_name="Tower",
            properties={"floors": 42},
            source_locator={"row": 1},
        )
        db_session.add(tower)
        db_session.flush()
        ensure_property_definitions(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entries=[{"name": "floors", "type": "number"}],
        )
        sync_entity_property_values(db_session, tower)
        db_session.commit()
        tower_id = tower.id
    # The definition is vocabulary, not a staged resource: only the entity
    # is recorded and committed.
    assert set(ledger_kinds(db_session, branch).values()) == {"entity"}

    commit_kinds(db_session, branch, {"entity"})
    report = merge(db_session, branch)

    assert report["entity_facts"]["property_definitions"] == 1
    definitions = property_definitions_for_project(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    assert definitions["floors"].value_type == "number"
    assert (
        db_session.execute(
            text(
                "SELECT project_branch_id FROM ontology_property_definitions "
                "WHERE project_id = :p AND name = 'floors'"
            ),
            {"p": project.id},
        ).scalar_one()
        is None
    )
    clauses = build_property_filter_clause(
        [PropertyFilter(key="floors", op="gt", values=["40"])],
        target="entity",
        project_id=project.id,
        tenant_id=project.tenant_id,
        definitions_by_name=definitions,
    )
    matched = db_session.exec(
        select(Entity.id).where(Entity.project_id == project.id).where(*clauses)
    ).all()
    assert list(matched) == [tower_id]


def test_branch_property_definition_is_adopted_by_mains_same_name(
    db_session: Session, project: Project
) -> None:
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        db_session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="state",
                value_type="string",
                display_name="State",
                aliases=["province"],
                value_aliases={"Wisconsin": "WI", "Illinois": "IL"},
                enum_values=["WI", "IL"],
            )
        )
        db_session.add(_function(project, "unrelated"))
        db_session.commit()
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="state",
            value_type="enum",
            aliases=["st"],
            value_aliases={"Wisconsin": "Wis."},
            enum_values=["WI"],
        )
    )
    db_session.commit()
    commit_kinds(db_session, branch, {"function"})

    report = merge(db_session, branch)

    assert report["entity_facts"]["property_definitions"] == 1
    [state] = _all(
        db_session,
        OntologyPropertyDefinition,
        OntologyPropertyDefinition.project_id == project.id,
        col(OntologyPropertyDefinition.name) == "state",
    )
    assert state.project_branch_id is None
    assert state.value_type == "enum"
    assert state.display_name == "State"
    assert state.aliases == ["st", "province"]
    assert state.enum_values == ["WI", "IL"]
    assert state.value_aliases == {"Wisconsin": "Wis.", "Illinois": "IL"}
