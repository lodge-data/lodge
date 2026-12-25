from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.input_snapshots import (
    encode_snapshot,
    load_verified_input_snapshot,
)


@pytest.fixture(autouse=True)
def _execute_as_project_owner(db_session: Session, project: Project, admin_user):
    """Runs execute as a person: graph inputs are read and effects are written
    under that principal's canonical access, in the project's tenant."""
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


def _seed_graph(session: Session, project: Project):
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="decision_study",
            display_name="Decision study",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "draft",
                "states": [{"name": "draft", "display_name": "Draft"}],
            },
        )
    )
    study = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="decision_study",
        canonical_name="Vehicle trade",
        properties={},
    )
    parameter = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="engineering_parameter",
        canonical_name="Wheel radius",
        properties={"value": 0.1625, "unit": "m"},
    )
    session.add_all([study, parameter])
    session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=study.id,
        to_entity_id=parameter.id,
        relationship_type="depends_on",
        review_status="manual_asserted",
        properties={"role": "mobility_input"},
    )
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Evaluate vehicle trade",
        source_code='def main(context):\n    return {"outputs": []}\n',
    )
    session.add_all([relationship, function])
    session.flush()
    return study, parameter, relationship, function


def test_function_graph_snapshot_drives_effects(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    study, parameter, relationship, function = _seed_graph(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="evaluate_vehicle_trade",
        display_name="Evaluate vehicle trade",
        target_entity_type="decision_study",
        parameter_schema={
            "type": "object",
            "properties": {"recommendation": {"type": "string"}},
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={
            "function_id": str(function.id),
            "graph_snapshot": {
                "relationship_types": ["depends_on"],
                "max_hops": 2,
                "max_entities": 10,
                "max_relationships": 10,
            },
            "output_parameters": ["recommendation"],
        },
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"recommended_option": {"parameter": "recommendation"}},
                }
            ],
        },
        actor_id=admin_user.id,
    )
    captured = {}

    def evaluate(_session, *, inputs, **_kwargs):
        captured["inputs"] = inputs
        return {
            "outputs": [],
            "operation_parameters": {"recommendation": "80 Ah"},
        }

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        evaluate,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=study,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()

    snapshot_input = captured["inputs"][1]
    assert snapshot_input["kind"] == "operation_graph_snapshot"
    assert {row["id"] for row in snapshot_input["entities"]} == {
        str(study.id),
        str(parameter.id),
    }
    assert snapshot_input["relationships"][0]["id"] == str(relationship.id)
    assert study.properties["recommended_option"] == "80 Ah"
    assert run.parameters["recommendation"] == "80 Ah"
    assert run.result["result"] == {"outputs": []}
    assert "computed_parameters" not in run.result
    evaluated = {key: value for key, value in snapshot_input.items() if key != "kind"}
    assert "graph_snapshot" not in run.result
    assert run.result["graph_snapshot_sha256"] == encode_snapshot(evaluated)[1]
    assert run.result["graph_snapshot_index"] == {
        "schema_version": 1,
        "root_entity_id": str(study.id),
        "entity_ids": sorted([str(study.id), str(parameter.id)]),
        "relationship_ids": [str(relationship.id)],
        "traversal": evaluated["traversal"],
        "timeseries_sources": [],
    }
    stored, stored_snapshot = load_verified_input_snapshot(db_session, run)
    assert stored_snapshot == evaluated
    assert stored.operation_run_id == run.id
    assert run.result["graph_effects"]["applied"][0]["kind"] == "update_target_properties"
    from backend.api.ontology.operations_context import graph_snapshot_readable

    result = run.result
    legacy_index = dict(result["graph_snapshot_index"])
    legacy_index.pop("timeseries_sources")
    run.result = {**result, "graph_snapshot_index": legacy_index}
    assert graph_snapshot_readable(db_session, run)
    run.result = result


def test_function_computed_parameters_are_not_counted_twice_against_result_limit(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    study, parameter, _relationship, function = _seed_graph(db_session, project)
    parameter.properties = {"value": 1.0, "unit": "m", "evidence": "x" * 220_000}
    db_session.add(parameter)
    operation = create_operation_type(
        db_session,
        project=project,
        name="evaluate_large_governed_graph",
        display_name="Evaluate large governed graph",
        target_entity_type="decision_study",
        parameter_schema={
            "type": "object",
            "properties": {"decision_record": {"type": "string"}},
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={
            "function_id": str(function.id),
            "graph_snapshot": {
                "relationship_types": ["depends_on"],
                "max_hops": 2,
                "max_entities": 10,
                "max_relationships": 10,
            },
            "output_parameters": ["decision_record"],
        },
        actor_id=admin_user.id,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        lambda *_args, **_kwargs: {
            "outputs": [],
            "operation_parameters": {"decision_record": "y" * 20_000},
        },
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=study,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()

    assert run.status == "succeeded"
    assert run.parameters["decision_record"] == "y" * 20_000
    assert run.result["result"] == {"outputs": []}
    assert "computed_parameters" not in run.result
    assert len(run.result["graph_snapshot_index"]["entity_ids"]) == 2


def test_function_computed_parameter_cannot_be_spoofed_by_caller(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    study, _parameter, _relationship, function = _seed_graph(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="evaluate_without_spoofing",
        display_name="Evaluate without spoofing",
        target_entity_type="decision_study",
        parameter_schema={
            "type": "object",
            "properties": {"recommendation": {"type": "string"}},
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={
            "function_id": str(function.id),
            "output_parameters": ["recommendation"],
        },
        actor_id=admin_user.id,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        lambda *_args, **_kwargs: {
            "outputs": [],
            "operation_parameters": {"recommendation": "computed"},
        },
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=study,
        parameters={"recommendation": "caller supplied"},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )

    try:
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    except OperationValidationError as exc:
        assert "must not be supplied by the caller" in str(exc)
    else:
        raise AssertionError("caller spoofing should fail the operation")


def test_function_graph_snapshot_config_is_bounded(
    db_session: Session, project: Project, admin_user
) -> None:
    _study, _parameter, _relationship, function = _seed_graph(db_session, project)
    try:
        create_operation_type(
            db_session,
            project=project,
            name="unbounded_graph_evaluation",
            display_name="Unbounded graph evaluation",
            target_entity_type="decision_study",
            execution_adapter="function",
            adapter_config={
                "function_id": str(function.id),
                "graph_snapshot": {"max_entities": 1001},
            },
            actor_id=admin_user.id,
        )
    except OperationValidationError as exc:
        assert "max_entities" in str(exc)
    else:
        raise AssertionError("unbounded graph snapshot should be rejected")


def test_function_output_parameters_must_be_optional_declared_schema_fields(
    db_session: Session, project: Project, admin_user
) -> None:
    _study, _parameter, _relationship, function = _seed_graph(db_session, project)
    try:
        create_operation_type(
            db_session,
            project=project,
            name="misconfigured_outputs",
            display_name="Misconfigured outputs",
            target_entity_type="decision_study",
            parameter_schema={
                "type": "object",
                "properties": {"recommendation": {"type": "string"}},
                "required": ["recommendation"],
            },
            execution_adapter="function",
            adapter_config={
                "function_id": str(function.id),
                "output_parameters": ["recommendation"],
            },
            actor_id=admin_user.id,
        )
    except OperationValidationError as exc:
        assert "must not be required caller parameters" in str(exc)
    else:
        raise AssertionError("computed outputs cannot also be required caller inputs")


def test_a_non_admin_member_can_execute_a_graph_snapshot_function(
    db_session: Session, project: Project, admin_user, normal_user, monkeypatch
) -> None:
    # The snapshot authorizes the executor from its ``User`` row; a non-admin
    # member used to resolve as nobody and every such run failed.
    from backend.models.projects.members import ProjectMember
    from backend.modules.permissions.role_lookup import role_id_for_key

    study, parameter, _relationship, function = _seed_graph(db_session, project)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.flush()
    operation = create_operation_type(
        db_session,
        project=project,
        name="evaluate_vehicle_trade_as_member",
        display_name="Evaluate vehicle trade",
        target_entity_type="decision_study",
        parameter_schema={"type": "object", "properties": {"recommendation": {"type": "string"}}},
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={
            "function_id": str(function.id),
            "graph_snapshot": {
                "relationship_types": ["depends_on"],
                "max_hops": 2,
                "max_entities": 10,
                "max_relationships": 10,
            },
            "output_parameters": ["recommendation"],
        },
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"recommended_option": {"parameter": "recommendation"}},
                }
            ],
        },
        actor_id=admin_user.id,
    )
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        lambda _session, **_kwargs: {
            "outputs": [],
            "operation_parameters": {"recommendation": "96 Ah"},
        },
    )
    editor = BUILTIN_ROLE_CAPABILITIES["editor"]
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=study,
        parameters={},
        actor_id=normal_user.id,
        caller_capabilities=editor,
    )
    # The member executes as themself: the effect's write is checked for them.
    with principal_scope(AccessPrincipal("user", str(normal_user.id))):
        execute_operation_run(
            db_session, run=run, actor_id=normal_user.id, caller_capabilities=editor
        )
    db_session.flush()

    assert run.status == "succeeded"
    assert study.properties["recommended_option"] == "96 Ah"
