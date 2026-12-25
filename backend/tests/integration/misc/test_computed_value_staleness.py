"""Computed property values: provenance to their run, staleness when an input
changes, and a re-run that clears it.

Operations run through the module entry points (and the HTTP route for the
re-run an app would make); staleness is always read through the HTTP routes an
app, MCP or the record page reads.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.property_writeback_runtime as writeback
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.authz.capabilities import KNOWN_CAPABILITIES, Capability
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.computed_value_inputs import ComputedValueInput
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.node_roles import ONTOLOGY_ENTITIES_ROLE
from backend.modules.ontology.computed_values.status import answering_inputs
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.permissions import add_member
from backend.modules.permissions.members import add_member_with_role_id
from backend.modules.permissions.role_definitions import create_role
from backend.tests.conftest import _token_for
from backend.tests.integration.branches.branch_merge_helpers import new_branch
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
)
from backend.tests.unit.network.test_operation_function_graph_evaluation import _seed_graph

pytestmark = pytest.mark.integration

ADMIN = BUILTIN_ROLE_CAPABILITIES["admin"]


def _headers(user: User, project: Project, branch_id: uuid.UUID | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {_token_for(user)}", "X-Tenant-Id": str(project.tenant_id)}
    if branch_id is not None:
        headers["X-Lodge-Branch-Id"] = str(branch_id)
    return headers


def _computed(
    client: TestClient,
    user: User,
    project: Project,
    entity_id: uuid.UUID,
    branch_id: uuid.UUID | None = None,
) -> dict[str, dict[str, Any]]:
    response = client.get(
        f"/api/ontology/entities/{entity_id}/computed-values",
        headers=_headers(user, project, branch_id),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stale_count"] == sum(1 for value in body["values"] if value["stale"])
    return {value["property_name"]: value for value in body["values"]}


# ------------------------------------------------------------------ operations


def _evaluate_operation(db_session: Session, project: Project, admin_user: User):
    study, parameter, _relationship, function = _seed_graph(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="evaluate_vehicle_trade",
        display_name="Evaluate vehicle trade",
        target_entity_type="decision_study",
        parameter_schema={
            "type": "object",
            "properties": {
                "recommendation": {"type": "string"},
                "scenario": {"type": "string"},
            },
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
    return study, parameter, operation


def _stub_function(monkeypatch: pytest.MonkeyPatch, recommendation: str) -> None:
    def evaluate(_session: Session, **_kwargs: Any) -> dict[str, Any]:
        return {"outputs": [], "operation_parameters": {"recommendation": recommendation}}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source", evaluate
    )


def _run(db_session: Session, operation, target: Entity, admin_user: User, **parameters: Any):
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        parameters=parameters,
        actor_id=admin_user.id,
        caller_capabilities=ADMIN,
    )
    execute_operation_run(db_session, run=run, actor_id=admin_user.id, caller_capabilities=ADMIN)
    assert run.status == "succeeded", run.error
    db_session.commit()
    return run


def test_operation_value_goes_stale_when_a_graph_input_changes_and_a_rerun_clears_it(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study, parameter, operation = _evaluate_operation(db_session, project, admin_user)
    _stub_function(monkeypatch, "80 Ah")
    run = _run(db_session, operation, study, admin_user, scenario="baseline")

    fresh = _computed(client, admin_user, project, study.id)["recommended_option"]
    assert fresh["stale"] is False
    assert fresh["changed_inputs"] == []
    assert fresh["producer"] == {
        "kind": "operation_run",
        "run_id": str(run.id),
        "node_key": None,
        "source_kind": "ontology_operation",
        "source_id": str(run.id),
    }
    # The study (whole target) and the parameter it depends on were read.
    assert fresh["inputs_recorded"] is True and fresh["input_count"] == 2
    # The run's own output is not one of its inputs.
    recorded = db_session.exec(
        select(ComputedValueInput).where(ComputedValueInput.operation_run_id == run.id)
    ).all()
    assert all("recommended_option" not in row.property_fingerprints for row in recorded)
    assert {row.entity_id for row in recorded} == {study.id, parameter.id}
    # The re-run replays the caller's parameters; computed ones are produced again.
    assert fresh["rerun"] == {
        "kind": "operation_run",
        "operation_type_id": str(operation.id),
        "operation_type_name": "evaluate_vehicle_trade",
        "operation_type_label": "Evaluate vehicle trade",
        "target_entity_id": str(study.id),
        "parameters": {"scenario": "baseline"},
    }

    # A property the run never read leaves the value fresh.
    db_session.refresh(parameter)
    parameter.properties = {**parameter.properties, "unit": "m"}
    db_session.add(parameter)
    db_session.commit()
    assert _computed(client, admin_user, project, study.id)["recommended_option"]["stale"] is False

    parameter.properties = {**parameter.properties, "value": 0.2}
    db_session.add(parameter)
    db_session.commit()
    stale = _computed(client, admin_user, project, study.id)["recommended_option"]
    assert stale["stale"] is True
    assert stale["changed_inputs"] == [
        {
            "entity_id": str(parameter.id),
            "entity_name": "Wheel radius",
            "entity_type": "engineering_parameter",
            "change": "properties_changed",
            "properties": ["value"],
            "restricted_property_count": 0,
            "changed_at": stale["changed_inputs"][0]["changed_at"],
        }
    ]
    # The per-property provenance read carries the same answer.
    provenance = client.get(
        f"/api/ontology/entities/{study.id}/properties/recommended_option/provenance",
        headers=_headers(admin_user, project),
    )
    assert provenance.status_code == 200, provenance.text
    assert provenance.json()["computed_value"]["stale"] is True

    # Re-running through the route an app calls clears it.
    rerun = stale["rerun"]
    created = client.post(
        "/api/ontology/operation-runs",
        headers=_headers(admin_user, project),
        json={
            "operation_type_id": rerun["operation_type_id"],
            "target_entity_id": rerun["target_entity_id"],
            "parameters": rerun["parameters"],
            "execute": True,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "succeeded", created.text
    refreshed = _computed(client, admin_user, project, study.id)["recommended_option"]
    assert refreshed["stale"] is False
    assert refreshed["producer"]["run_id"] == created.json()["id"]


def test_a_bound_target_property_that_changes_over_time_marks_the_value_stale(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="noise_study",
            display_name="Noise study",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "draft",
                "states": [{"name": "draft", "display_name": "Draft"}],
            },
            properties=[
                {"name": "layout_revision", "type": "text", "temporal": True},
                {"name": "reviewer", "type": "text", "temporal": False},
            ],
        )
    )
    study = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="noise_study",
        canonical_name="Boundary noise screening",
        properties={"layout_revision": "ten buildings", "reviewer": "unassigned"},
    )
    db_session.add(study)
    db_session.flush()
    operation = create_operation_type(
        db_session,
        project=project,
        name="screen_noise",
        display_name="Screen noise",
        target_entity_type="noise_study",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {
                        "modeled_layout": {"target_property": "layout_revision"},
                        "screening_status": {"value": "screened"},
                    },
                }
            ],
        },
        actor_id=admin_user.id,
    )
    _run(db_session, operation, study, admin_user)
    values = _computed(client, admin_user, project, study.id)
    assert set(values) == {"modeled_layout", "screening_status"}
    assert not any(value["stale"] for value in values.values())

    # Only the bound property is an input: other target fields never stale it.
    changed_reviewer = client.patch(
        f"/api/ontology/entities/{study.id}/profile",
        headers=_headers(admin_user, project),
        json={
            "project_id": str(project.id),
            "properties": {"reviewer": "acoustics"},
            "corrects": ["reviewer"],
        },
    )
    assert changed_reviewer.status_code == 200, changed_reviewer.text
    assert not any(
        value["stale"] for value in _computed(client, admin_user, project, study.id).values()
    )

    # The layout is revised: recorded as a dated change of value.
    revised = client.post(
        f"/api/ontology/entities/{study.id}/properties/layout_revision/changes",
        headers=_headers(admin_user, project),
        json={
            "project_id": str(project.id),
            "value": "eight buildings",
            "changed_on": datetime(2026, 8, 1, tzinfo=timezone.utc).isoformat(),
        },
    )
    assert revised.status_code == 201, revised.text
    values = _computed(client, admin_user, project, study.id)
    for name in ("modeled_layout", "screening_status"):
        assert values[name]["stale"] is True
        (change,) = values[name]["changed_inputs"]
        assert change["entity_id"] == str(study.id)
        assert change["properties"] == ["layout_revision"]

    # A person overriding the value takes it out of the computed set entirely.
    overridden = client.patch(
        f"/api/ontology/entities/{study.id}/profile",
        headers=_headers(admin_user, project),
        json={
            "project_id": str(project.id),
            "properties": {"screening_status": "waived"},
            "corrects": ["screening_status"],
        },
    )
    assert overridden.status_code == 200, overridden.text
    assert set(_computed(client, admin_user, project, study.id)) == {"modeled_layout"}


def test_values_computed_on_a_branch_are_scoped_to_it(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study, parameter, operation = _evaluate_operation(db_session, project, admin_user)
    _stub_function(monkeypatch, "60 Ah")
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        _run(db_session, operation, study, admin_user)
        working_id = db_session.exec(
            select(Entity.id)
            .where(Entity.project_branch_id == branch.id)
            .where(Entity.entity_type == "decision_study")
            .execution_options(include_all_project_branches=True)
        ).one()

    on_branch = _computed(client, admin_user, project, working_id, branch.id)
    assert on_branch["recommended_option"]["stale"] is False
    # Main never ran the operation, so its record has no computed value.
    assert _computed(client, admin_user, project, study.id) == {}

    # A change made on Main reaches the branch through the inherited input.
    db_session.refresh(parameter)
    parameter_id = parameter.id
    parameter.properties = {**parameter.properties, "value": 0.3}
    db_session.add(parameter)
    db_session.commit()
    stale = _computed(client, admin_user, project, working_id, branch.id)
    (change,) = stale["recommended_option"]["changed_inputs"]
    assert change["entity_id"] == str(parameter_id)
    assert change["properties"] == ["value"]

    # Re-running on the branch clears it there.
    with project_branch_scope(branch.id):
        branch_study = db_session.get(Entity, working_id)
        _run(db_session, operation, branch_study, admin_user)
    assert (
        _computed(client, admin_user, project, working_id, branch.id)["recommended_option"]["stale"]
        is False
    )

    # An edit made on the branch lands on a working copy of the parameter;
    # it is still reported under the parameter's own (logical) id.
    edited = client.patch(
        f"/api/ontology/entities/{parameter_id}/profile",
        headers=_headers(admin_user, project, branch.id),
        json={"project_id": str(project.id), "properties": {"value": 0.4}, "corrects": ["value"]},
    )
    assert edited.status_code == 200, edited.text
    stale = _computed(client, admin_user, project, working_id, branch.id)
    (change,) = stale["recommended_option"]["changed_inputs"]
    assert change["entity_id"] == str(parameter_id)
    assert change["entity_name"] == "Wheel radius"


def test_an_input_the_reader_may_not_see_is_reported_without_naming_it(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study, parameter, operation = _evaluate_operation(db_session, project, admin_user)
    _stub_function(monkeypatch, "80 Ah")
    _run(db_session, operation, study, admin_user)
    db_session.refresh(parameter)
    parameter_id = parameter.id
    parameter.properties = {**parameter.properties, "value": 0.5}
    db_session.add(parameter)
    db_session.commit()
    keys = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, keys, parameter_id, "staff")
    grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "staff")
    viewer = User(
        tenant_id=project.tenant_id,
        email=f"viewer-{uuid.uuid4().hex}@example.test",
        display_name="Viewer",
    )
    db_session.add(viewer)
    db_session.flush()
    add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
    db_session.commit()

    response = client.get(
        f"/api/ontology/entities/{study.id}/computed-values", headers=_headers(viewer, project)
    )
    assert response.status_code == 200, response.text
    assert "Wheel radius" not in response.text
    assert str(parameter_id) not in response.text
    (value,) = response.json()["values"]
    assert value["stale"] is True
    assert value["changed_inputs"] == [
        {
            "entity_id": None,
            "entity_name": None,
            "entity_type": None,
            "change": "unavailable",
            "properties": [],
            "restricted_property_count": 0,
            "changed_at": None,
        }
    ]
    # Someone cleared for the input sees it named.
    (named,) = _computed(client, admin_user, project, study.id)["recommended_option"][
        "changed_inputs"
    ]
    assert named["entity_name"] == "Wheel radius"


def test_run_parameters_are_shown_only_to_a_reader_of_operation_runs(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study, parameter, operation = _evaluate_operation(db_session, project, admin_user)
    _stub_function(monkeypatch, "80 Ah")
    _run(db_session, operation, study, admin_user)
    db_session.refresh(parameter)
    parameter.properties = {**parameter.properties, "value": 0.5}
    db_session.add(parameter)
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        key=f"record_reader_{uuid.uuid4().hex[:8]}",
        name="Record reader",
        capabilities=BUILTIN_ROLE_CAPABILITIES["viewer"] - {Capability.OPERATION_RUN_READ},
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    reader = User(
        tenant_id=project.tenant_id,
        email=f"reader-{uuid.uuid4().hex}@example.test",
        display_name="Reader",
    )
    db_session.add(reader)
    db_session.flush()
    add_member_with_role_id(db_session, project_id=project.id, user_id=reader.id, role_id=role.id)
    db_session.commit()

    for path in ("computed-values", "properties/recommended_option/provenance"):
        response = client.get(
            f"/api/ontology/entities/{study.id}/{path}", headers=_headers(reader, project)
        )
        assert response.status_code == 200, response.text
        body = response.json()
        value = body["values"][0] if path == "computed-values" else body["computed_value"]
        assert value["stale"] is True
        assert value["rerun"]["kind"] == "operation_run"
        assert "parameters" not in value["rerun"]
    # A reader of operation runs gets what a re-run needs.
    rerun = _computed(client, admin_user, project, study.id)["recommended_option"]["rerun"]
    assert "parameters" in rerun


def test_another_tenant_cannot_read_computed_values(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study, _parameter, operation = _evaluate_operation(db_session, project, admin_user)
    _stub_function(monkeypatch, "80 Ah")
    _run(db_session, operation, study, admin_user)
    foreign_tenant = Tenant(name="Foreign", slug=f"foreign-{uuid.uuid4().hex[:8]}")
    db_session.add(foreign_tenant)
    db_session.flush()
    outsider = User(
        tenant_id=foreign_tenant.id,
        email=f"outsider-{uuid.uuid4().hex}@example.test",
        display_name="Outsider",
    )
    db_session.add(outsider)
    db_session.commit()
    response = client.get(
        f"/api/ontology/entities/{study.id}/computed-values",
        headers={
            "Authorization": f"Bearer {_token_for(outsider)}",
            "X-Tenant-Id": str(foreign_tenant.id),
        },
    )
    assert response.status_code == 404
    # The recorded inputs carry the run's tenant, so row security fences them.
    rows = db_session.exec(select(ComputedValueInput)).all()
    assert rows and {row.tenant_id for row in rows} == {project.tenant_id}


# ------------------------------------------------------------------- pipelines


def _pipeline_definition(db_session: Session, project: Project, admin_user: User) -> uuid.UUID:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        definition = ManagedPipelineDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="Score states"
        )
        db_session.add(definition)
        db_session.flush()
        for key, node_type in (
            ("states", ManagedPipelineNodeType.ONTOLOGY_QUERY.value),
            ("write_score", ManagedPipelineNodeType.PROPERTY_WRITEBACK.value),
        ):
            db_session.add(
                ManagedPipelineNode(
                    tenant_id=project.tenant_id,
                    definition_id=definition.id,
                    project_id=project.id,
                    node_key=key,
                    node_type=node_type,
                    display_name=key,
                )
            )
        db_session.flush()
        return definition.id


def _pipeline_run(
    db_session: Session, project: Project, admin_user: User, definition_id: uuid.UUID
) -> ManagedPipelineRun:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        run = ManagedPipelineRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition_id,
            definition_version=1,
            run_key=f"manual:{uuid.uuid4()}",
            trigger_reason="manual",
            status=ManagedPipelineRunStatus.RUNNING.value,
        )
        db_session.add(run)
        db_session.flush()
        return run


def _write_scores(
    db_session: Session,
    project: Project,
    run: ManagedPipelineRun,
    states: list[Entity],
    scores: dict[str, int],
) -> None:
    query = ExecutionNode(
        node_key="states",
        node_type=ManagedPipelineNodeType.ONTOLOGY_QUERY.value,
        config={},
        dependencies=[],
        enabled=True,
    )
    step = ExecutionNode(
        node_key="write_score",
        node_type=ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
        config={},
        dependencies=[{"node_key": "states"}],
        enabled=True,
    )
    query_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=run.definition_id,
        project_id=project.id,
        node_key="states",
        node_type=query.node_type,
        output_assets=[
            {
                "role": ONTOLOGY_ENTITIES_ROLE,
                "rows": [
                    {"entity_id": str(state.id), "properties": {"population": None}}
                    for state in states
                ],
            }
        ],
    )
    write_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=run.definition_id,
        project_id=project.id,
        node_key="write_score",
        node_type=step.node_type,
    )
    producer = writeback.writeback_producer(
        db_session,
        definition_node=step,
        run_node=write_node,
        run_nodes={"states": query_node, "write_score": write_node},
        ordered_nodes=[query, step],
        actor_id=None,
    )
    writeback.write_property_values(
        db_session,
        project=project,
        settings=writeback.PropertyWritebackSettings(
            entity_type="state",
            property_name="risk_score",
            value_field="score",
            match_by="name",
            match_field="name",
        ),
        rows=[{"name": name, "score": score} for name, score in scores.items()],
        producer=producer,
    )
    db_session.commit()


def test_writeback_values_go_stale_when_a_queried_input_changes(
    client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    states = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="state",
            canonical_name=name,
            properties={"population": population},
        )
        for name, population in (("Ohio", 11_800_000), ("Iowa", 3_200_000))
    ]
    db_session.add_all(states)
    db_session.commit()
    ohio, iowa = states
    definition_id = _pipeline_definition(db_session, project, admin_user)
    first_run = _pipeline_run(db_session, project, admin_user, definition_id)
    _write_scores(db_session, project, first_run, states, {"Ohio": 74, "Iowa": 31})

    value = _computed(client, admin_user, project, ohio.id)["risk_score"]
    assert value["stale"] is False
    assert value["producer"] == {
        "kind": "pipeline_run",
        "run_id": str(first_run.id),
        "node_key": "write_score",
        "source_kind": "workflow_automation",
        "source_id": str(definition_id),
    }
    assert value["rerun"] == {
        "kind": "pipeline_run",
        "definition_id": str(definition_id),
        "node_key": "write_score",
    }
    # Per-value provenance points at the run and step.
    provenance = db_session.exec(
        select(OntologyPropertyProvenance)
        .where(col(OntologyPropertyProvenance.entity_id) == ohio.id)
        .where(OntologyPropertyProvenance.property_name == "risk_score")
    ).one()
    assert provenance.source_locator == {
        "surface": "run",
        "run_id": str(first_run.id),
        "node_key": "write_score",
    }

    db_session.refresh(iowa)
    iowa.properties = {**iowa.properties, "population": 3_300_000}
    db_session.add(iowa)
    db_session.commit()
    # The step read every queried state, so both values are stale, naming Iowa.
    for state in (ohio, iowa):
        stale = _computed(client, admin_user, project, state.id)["risk_score"]
        assert stale["stale"] is True
        (change,) = stale["changed_inputs"]
        assert change["entity_name"] == "Iowa" and change["properties"] == ["population"]

    second_run = _pipeline_run(db_session, project, admin_user, definition_id)
    _write_scores(db_session, project, second_run, states, {"Ohio": 74, "Iowa": 33})
    for state in (ohio, iowa):
        fresh = _computed(client, admin_user, project, state.id)["risk_score"]
        assert fresh["stale"] is False
        assert fresh["producer"]["run_id"] == str(second_run.id)

    # An archived input is reported, without leaking whether it still exists.
    iowa.archived_at = datetime.now(timezone.utc)
    db_session.add(iowa)
    db_session.commit()
    (gone,) = _computed(client, admin_user, project, ohio.id)["risk_score"]["changed_inputs"]
    assert gone == {
        "entity_id": None,
        "entity_name": None,
        "entity_type": None,
        "change": "unavailable",
        "properties": [],
        "restricted_property_count": 0,
        "changed_at": None,
    }


def test_an_input_is_compared_on_its_recorded_properties_alone(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A run can read thousands of inputs: their other properties stay in the database."""

    study, parameter, operation = _evaluate_operation(db_session, project, admin_user)
    _stub_function(monkeypatch, "80 Ah")
    run = _run(db_session, operation, study, admin_user, scenario="baseline")
    db_session.refresh(parameter)
    parameter.properties = {**parameter.properties, "footprint": [[0.0, 0.0]] * 5000}
    db_session.add(parameter)
    db_session.commit()

    recorded = db_session.exec(
        select(ComputedValueInput).where(ComputedValueInput.operation_run_id == run.id)
    ).all()
    compared = {name for row in recorded for name in row.property_fingerprints}
    with tenant_scope(project.tenant_id):
        answering = answering_inputs(db_session, {row.entity_id for row in recorded}, compared)

    _, current = answering[parameter.id]
    assert "footprint" not in current.properties
    assert set(current.properties) == compared & set(parameter.properties)
