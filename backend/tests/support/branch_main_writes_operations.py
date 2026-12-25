"""Branch write cases for operation types, operational rules, runs, and functions."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.tests.support.branch_main_writes import BranchWriteCase, main_row

_SOURCE = (
    "def run(context):\n"
    "    rows = context['inputs']\n"
    "    return {'outputs': [{'asset_kind': 'datatable', 'display_name': 'Rows', 'rows': rows}]}\n"
)


def _seed_operations(session: Session, project: Project, user: User) -> dict[str, Any]:
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    session.add(
        EntityTypeDefinition(
            **scoped,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "drafted", "display_name": "Drafted"},
                ],
            },
        )
    )
    targets = [
        Entity(**scoped, entity_type="church", canonical_name=name, properties={"city": "Madison"})
        for name in ("Grace Church", "Hope Church")
    ]
    session.add_all(targets)
    session.flush()
    operation_type = create_operation_type(
        session,
        project=project,
        name="send_review",
        display_name="Send review",
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=user.id,
    )
    rule = OperationalRule(
        **scoped,
        name="Review new churches",
        entity_type="church",
        trigger_kind="schedule",
        trigger_config={"schedule": "0 9 * * *"},
        operation_type_id=operation_type.id,
        enabled=False,
    )
    function = Function(**scoped, name="Preview rows", source_code=_SOURCE, created_by=user.id)
    session.add_all([rule, function])
    session.flush()
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=targets[0],
        parameters={},
        actor_id=user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    instant_type = create_operation_type(
        session,
        project=project,
        name="log_visit",
        display_name="Log visit",
        target_entity_type="church",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        actor_id=user.id,
    )
    approved_run = create_operation_run(
        session,
        operation_type=instant_type,
        target_entity=targets[1],
        parameters={},
        actor_id=user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    return {
        "approved_run": approved_run,
        "project": project,
        "targets": targets,
        "operation_type": operation_type,
        "rule": rule,
        "function": function,
        "run": run,
    }


def _operation_type_request(context: dict[str, Any], attempt: int):
    return (
        "PATCH",
        f"/api/ontology/operation-types/{context['operation_type'].id}",
        {"display_name": f"Send review v{attempt}"},
    )


def _operation_type_unchanged(session: Session, context: dict[str, Any]) -> None:
    row = main_row(session, OntologyOperationTypeDefinition, context["operation_type"].id)
    assert row.display_name == "Send review"


def _rule_put_request(context: dict[str, Any], attempt: int):
    return (
        "PUT",
        f"/api/ontology/operational-rules/{context['rule'].id}",
        {
            "name": f"Review churches v{attempt}",
            "entity_type": "church",
            "trigger_kind": "schedule",
            "trigger_config": {"schedule": "0 10 * * *"},
            "operation_type_id": str(context["operation_type"].id),
        },
    )


def _rule_enabled_request(context: dict[str, Any], attempt: int):
    return (
        "POST",
        f"/api/ontology/operational-rules/{context['rule'].id}/enabled",
        {"enabled": attempt == 1},
    )


def _rule_unchanged(session: Session, context: dict[str, Any]) -> None:
    row = main_row(session, OperationalRule, context["rule"].id)
    assert row.name == "Review new churches"
    assert row.trigger_config == {"schedule": "0 9 * * *"}
    assert row.enabled is False


def _run_create_request(context: dict[str, Any], attempt: int):
    target = context["targets"][attempt - 1]
    return (
        "POST",
        "/api/ontology/operation-runs",
        {
            "operation_type_id": str(context["operation_type"].id),
            "target_entity_id": str(target.id),
        },
    )


def _main_has_only_the_seeded_run(session: Session, context: dict[str, Any]) -> None:
    session.expire_all()
    runs = session.exec(
        select(OntologyOperationRun)
        .where(OntologyOperationRun.project_id == context["project"].id)
        .execution_options(include_all_project_branches=True)
    ).all()
    seeded = {context["run"].id, context["approved_run"].id}
    assert {run.id for run in runs if run.project_branch_id is None} == seeded
    assert all(
        run.project_branch_id == context["branch_id"] for run in runs if run.id not in seeded
    )
    for target in context["targets"]:
        assert main_row(session, Entity, target.id).properties == {"city": "Madison"}


def _run_cancel_request(context: dict[str, Any], _attempt: int):
    return ("POST", f"/api/ontology/operation-runs/{context['run'].id}/cancel", None)


def _main_run_cancelled_in_its_own_scope(session: Session, context: dict[str, Any]) -> None:
    # Runs are acted on in the scope that recorded them: cancelling a Main run
    # from a branch cancels the Main run and creates no branch copy.
    run = main_row(session, OntologyOperationRun, context["run"].id)
    assert run.status == "cancelled"


def _run_execute_request(context: dict[str, Any], _attempt: int):
    return ("POST", f"/api/ontology/operation-runs/{context['approved_run'].id}/execute", None)


def _main_run_executed_in_its_own_scope(session: Session, context: dict[str, Any]) -> None:
    run = main_row(session, OntologyOperationRun, context["approved_run"].id)
    assert run.status == "succeeded", run.status


def _function_archive_request(context: dict[str, Any], _attempt: int):
    return ("PATCH", f"/api/ontology/functions/{context['function'].id}", None)


def _function_source_request(context: dict[str, Any], attempt: int):
    return (
        "PATCH",
        f"/api/ontology/functions/{context['function'].id}/source",
        {"source_code": _SOURCE.replace("'Rows'", f"'Rows v{attempt}'")},
    )


def _function_dry_run_request(context: dict[str, Any], attempt: int):
    return (
        "POST",
        f"/api/ontology/functions/{context['function'].id}/dry-run",
        {"inputs": [{"attempt": attempt}]},
    )


def _function_unchanged(session: Session, context: dict[str, Any]) -> None:
    row = main_row(session, Function, context["function"].id)
    assert row.archived_at is None
    assert row.source_code == _SOURCE


OPERATION_CASES: list[BranchWriteCase] = [
    BranchWriteCase(
        route="PATCH /api/ontology/operation-types/{operation_type_id}",
        seed=_seed_operations,
        request=_operation_type_request,
        verify_main=_operation_type_unchanged,
    ),
    BranchWriteCase(
        route="PUT /api/ontology/operational-rules/{rule_id}",
        seed=_seed_operations,
        request=_rule_put_request,
        verify_main=_rule_unchanged,
    ),
    BranchWriteCase(
        route="POST /api/ontology/operational-rules/{rule_id}/enabled",
        seed=_seed_operations,
        request=_rule_enabled_request,
        verify_main=_rule_unchanged,
    ),
    BranchWriteCase(
        route="POST /api/ontology/operation-runs",
        seed=_seed_operations,
        request=_run_create_request,
        verify_main=_main_has_only_the_seeded_run,
    ),
    BranchWriteCase(
        route="POST /api/ontology/operation-runs/{run_id}/cancel",
        seed=_seed_operations,
        request=_run_cancel_request,
        verify_main=_main_run_cancelled_in_its_own_scope,
        # The second cancel finds the run already cancelled.
        ok_statuses=(200, 409),
    ),
    BranchWriteCase(
        route="POST /api/ontology/operation-runs/{run_id}/execute",
        seed=_seed_operations,
        request=_run_execute_request,
        verify_main=_main_run_executed_in_its_own_scope,
        # The second execute finds the run already finished.
        ok_statuses=(200, 409),
    ),
    BranchWriteCase(
        route="PATCH /api/ontology/functions/{function_id}",
        seed=_seed_operations,
        request=_function_archive_request,
        verify_main=_function_unchanged,
    ),
    BranchWriteCase(
        route="PATCH /api/ontology/functions/{function_id}/source",
        seed=_seed_operations,
        request=_function_source_request,
        verify_main=_function_unchanged,
    ),
    BranchWriteCase(
        route="POST /api/ontology/functions/{function_id}/dry-run",
        seed=_seed_operations,
        request=_function_dry_run_request,
        verify_main=_function_unchanged,
    ),
]
