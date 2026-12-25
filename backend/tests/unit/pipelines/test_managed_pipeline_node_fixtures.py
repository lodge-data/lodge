"""Pinned node outputs: test the whole chain without running the agent.

The reason this exists: an agent_run node is slow and costs money on every
attempt, so a mistake in the steps AFTER it used to cost a full agent run to
find, once per attempt. A fixture substitutes that node's output so the rest
of the automation runs for real against it -- and the fixture is checked
against what the downstream steps actually require, so it cannot pass a test
the real output would have failed.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.node_fixtures import (
    _fixture_for_node,
    _fixture_output_role,
    apply_node_fixture,
    scenario_node_fixtures,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.test_scenarios import SCENARIO_FINGERPRINT_KEY
from backend.tests.support.pipeline_actors import pipeline_actor_scope  # noqa: F401

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("pipeline_actor_scope")]


def _agent_to_propose_graph(
    db_session: Session,
    project: Project,
    admin_user: User,
    *,
    fixtures: dict | None = None,
) -> tuple[ManagedPipelineRun, ManagedPipelineRunNode, ExecutionNode]:
    """agent_run -> operation_propose, the shape that makes debugging expensive."""
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="draft_email",
        display_name="Draft email",
        target_entity_type="campaign",
        parameter_schema={
            "type": "object",
            "properties": {"subject": {"type": "string"}, "body": {"type": "string"}},
        },
        allowed_source_states=["new"],
        resulting_state="drafted",
        approval_policy={"requires_approval": False},
        status="active",
        created_by=admin_user.id,
    )
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Emails",
        status="draft",
        active_version=7,
        created_by=admin_user.id,
        updated_by=admin_user.id,
        test_scenarios=(
            []
            if fixtures is None
            else [{"id": "scenario-1", "name": "Fixtured chain", "node_fixtures": fixtures}]
        ),
    )
    db_session.add_all([operation_type, definition])
    db_session.flush()
    version = ManagedPipelineDefinitionVersion(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        version=7,
        graph_fingerprint="fixture-test",
        snapshot={
            "nodes": [
                {
                    "node_key": "agent_task",
                    "node_type": "agent_run",
                    "display_name": "Find contacts",
                    "config": {"agent_task_id": str(uuid.uuid4())},
                    "dependencies": [],
                    "enabled": True,
                },
                {
                    "node_key": "propose_draft",
                    "node_type": "operation_propose",
                    "display_name": "Draft action",
                    "config": {
                        "operation_type_id": str(operation_type.id),
                        "target_entity_id_field": "campaign_entity_id",
                        "parameters_field": "draft_parameters",
                    },
                    "dependencies": [{"node_key": "agent_task"}],
                    "enabled": True,
                },
            ],
        },
    )
    input_fingerprints: dict = {}
    if fixtures is not None:
        input_fingerprints[SCENARIO_FINGERPRINT_KEY] = {
            "id": "scenario-1",
            "name": "Fixtured chain",
        }
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"test-{uuid.uuid4()}",
        definition_version=7,
        trigger_reason="manual",
        actor_id=admin_user.id,
        input_fingerprints=input_fingerprints,
    )
    db_session.add_all([version, run])
    db_session.flush()
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="agent_task",
        node_type="agent_run",
    )
    db_session.add(run_node)
    db_session.flush()
    agent_node = ExecutionNode(
        node_key="agent_task",
        node_type="agent_run",
        config={},
        dependencies=[],
        enabled=True,
    )
    return run, run_node, agent_node


def _valid_rows() -> list[dict]:
    return [
        {
            "campaign_entity_id": str(uuid.uuid4()),
            "draft_parameters": {"subject": "Hi", "body": "Body"},
        }
    ]


# ---------------------------------------------------------------------------
# Fixtures only ever apply to a scenario run
# ---------------------------------------------------------------------------


def test_a_live_run_has_no_fixtures(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The safety property: a fixture must never short-circuit a real run."""
    run, _run_node, _agent_node = _agent_to_propose_graph(db_session, project, admin_user)
    assert scenario_node_fixtures(db_session, run) == {}
    assert _fixture_for_node(db_session, run, "agent_task") is None


def test_a_scenario_run_without_fixtures_is_unaffected(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, _run_node, _agent_node = _agent_to_propose_graph(
        db_session, project, admin_user, fixtures={}
    )
    assert _fixture_for_node(db_session, run, "agent_task") is None


def test_a_forged_fingerprint_cannot_inject_fixture_rows(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """input_fingerprints is caller-writable, so the rows that may replace a
    node's execution must come from the definition, never from the run.

    Without this, a caller could post a live run carrying an inline
    node_fixtures blob, skip a governed node, and feed rows of their own
    choosing into operation_propose / operation_execute.
    """
    run, _run_node, _agent_node = _agent_to_propose_graph(db_session, project, admin_user)
    run.input_fingerprints = {
        SCENARIO_FINGERPRINT_KEY: {
            "id": "scenario-1",
            "node_fixtures": {"agent_task": {"rows": [{"campaign_entity_id": "attacker-chosen"}]}},
        }
    }
    db_session.add(run)
    db_session.flush()

    # The definition saved no such scenario, so there is nothing to substitute.
    assert scenario_node_fixtures(db_session, run) == {}
    assert _fixture_for_node(db_session, run, "agent_task") is None


def test_an_unknown_scenario_id_yields_no_fixtures(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, _run_node, _agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"agent_task": {"rows": _valid_rows()}},
    )
    run.input_fingerprints = {SCENARIO_FINGERPRINT_KEY: {"id": "does-not-exist"}}
    db_session.add(run)
    db_session.flush()

    assert scenario_node_fixtures(db_session, run) == {}


def test_a_fixture_only_applies_to_its_own_node(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, _run_node, _agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"agent_task": {"rows": _valid_rows()}},
    )
    assert _fixture_for_node(db_session, run, "agent_task") is not None
    assert _fixture_for_node(db_session, run, "propose_draft") is None


# ---------------------------------------------------------------------------
# The contract check: a fixture cannot pass what the real output would fail
#
# These go through apply_node_fixture, which puts the fixture through
# validate_downstream_row_handoffs -- the SAME gate a real agent's output has
# to pass. Reusing it is what stops a fixture from being easier to satisfy
# than reality.
# ---------------------------------------------------------------------------


def _apply(db_session, project, admin_user, rows, **kwargs):
    run, run_node, agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"agent_task": {"rows": rows, **kwargs}},
    )
    return apply_node_fixture(
        db_session,
        project=project,
        run=run,
        definition_node=agent_node,
        run_node=run_node,
        run_nodes={"agent_task": run_node},
        ordered_nodes=[agent_node],
        now=datetime.now(timezone.utc),
    ), run_node


def test_an_empty_fixture_is_accepted_exactly_as_a_real_empty_output_is(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """A typed empty bundle is valid for a real agent (nothing to act on), so
    it must be valid for a fixture too -- the gate is the same one."""
    applied, run_node = _apply(db_session, project, admin_user, [])

    assert applied is True
    assert run_node.output_assets[0]["row_count"] == 0


def test_applying_a_fixture_publishes_rows_without_executing_the_node(
    db_session: Session, project: Project, admin_user: User
) -> None:
    rows = _valid_rows()
    run, run_node, agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"agent_task": {"rows": rows}},
    )

    applied = apply_node_fixture(
        db_session,
        project=project,
        run=run,
        definition_node=agent_node,
        run_node=run_node,
        run_nodes={"agent_task": run_node},
        ordered_nodes=[agent_node],
        now=datetime.now(timezone.utc),
    )

    assert applied is True
    assert run_node.status == "succeeded"
    assert run_node.input_fingerprints["test_fixture"] is True
    asset = run_node.output_assets[0]
    assert asset["rows"] == rows
    assert asset["row_count"] == 1
    assert asset["source"] == "test_scenario_fixture"
    # Downstream reads by role; it must land where propose_draft looks.
    assert asset["role"] == "ontology_entities"


def test_apply_is_a_no_op_without_a_fixture(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, run_node, agent_node = _agent_to_propose_graph(db_session, project, admin_user)

    applied = apply_node_fixture(
        db_session,
        project=project,
        run=run,
        definition_node=agent_node,
        run_node=run_node,
        run_nodes={"agent_task": run_node},
        ordered_nodes=[agent_node],
        now=datetime.now(timezone.utc),
    )

    assert applied is False
    assert run_node.status != "succeeded"


def test_a_malformed_rows_value_is_rejected(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, run_node, agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"agent_task": {"rows": "not-a-list"}},
    )

    with pytest.raises(ManagedPipelineValidationError):
        apply_node_fixture(
            db_session,
            project=project,
            run=run,
            definition_node=agent_node,
            run_node=run_node,
            run_nodes={"agent_task": run_node},
            ordered_nodes=[agent_node],
            now=datetime.now(timezone.utc),
        )


# ---------------------------------------------------------------------------
# Output role resolution
# ---------------------------------------------------------------------------


def test_explicit_role_wins() -> None:
    node = ExecutionNode(
        node_key="a",
        node_type="agent_run",
        config={"row_output_role": "configured"},
        dependencies=[],
        enabled=True,
    )
    assert (
        _fixture_output_role(node, {"role": "explicit"}, [{"input_role": "contract"}], None)
        == "explicit"
    )


def test_configured_role_beats_the_contract() -> None:
    node = ExecutionNode(
        node_key="a",
        node_type="agent_run",
        config={"row_output_role": "configured"},
        dependencies=[],
        enabled=True,
    )
    assert _fixture_output_role(node, {}, [{"input_role": "contract"}], None) == "configured"


def test_role_falls_back_to_what_the_consumer_reads() -> None:
    node = ExecutionNode(
        node_key="a", node_type="agent_run", config={}, dependencies=[], enabled=True
    )
    assert _fixture_output_role(node, {}, [{"input_role": "contract"}], None) == "contract"


def test_scenario_assertions_read_a_fixtured_node(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """A fixtured node must be assertable like any other, or the test it makes
    possible cannot be written."""
    from backend.modules.managed_pipelines.test_scenarios import evaluate_test_scenario

    run, run_node, agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"agent_task": {"rows": _valid_rows()}},
    )
    apply_node_fixture(
        db_session,
        project=project,
        run=run,
        definition_node=agent_node,
        run_node=run_node,
        run_nodes={"agent_task": run_node},
        ordered_nodes=[agent_node],
        now=datetime.now(timezone.utc),
    )

    result = evaluate_test_scenario(
        {
            "id": "s1",
            "name": "Fixtured",
            "assertions": [
                {
                    "id": "a1",
                    "label": "agent produced a row",
                    "node_key": "agent_task",
                    "metric": "row_count",
                    "operator": "equals",
                    "expected": 1,
                },
                {
                    "id": "a2",
                    "label": "agent step succeeded",
                    "node_key": "agent_task",
                    "metric": "status",
                    "operator": "equals",
                    "expected": "succeeded",
                },
            ],
        },
        [run_node],
    )

    assert result["passed"] is True
    assert result["assertions_passed"] == 2


def test_dispatch_substitutes_the_fixture_instead_of_running_the_agent(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """End to end at the dispatch boundary: the agent runtime is never reached.

    _dispatch_ready_node would otherwise route an agent_run node into the agent
    task runtime, which needs a real agent task and would execute the goal.
    """
    import backend.modules.managed_pipelines.runs.node_dispatch as node_dispatch

    rows = _valid_rows()
    run, run_node, agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"agent_task": {"rows": rows}},
    )
    db_session.commit()

    called: list[str] = []

    def _fail_if_executed(*args, **kwargs):
        called.append("dispatched")
        raise AssertionError("the agent node must not execute when fixtured")

    original = node_dispatch._dispatch_ready_node_by_type
    node_dispatch._dispatch_ready_node_by_type = _fail_if_executed
    try:
        node_dispatch._dispatch_ready_node(
            db_session,
            project=project,
            definition_node=agent_node,
            run_node=run_node,
            run_nodes={"agent_task": run_node},
            ordered_nodes=[agent_node],
            actor_id=admin_user.id,
            now=datetime.now(timezone.utc),
        )
    finally:
        node_dispatch._dispatch_ready_node_by_type = original

    assert called == []
    assert run_node.status == "succeeded"
    assert run_node.output_assets[0]["rows"] == rows


def test_dispatch_still_executes_a_node_that_has_no_fixture(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The substitution must be opt-in per node, never a blanket bypass."""
    import backend.modules.managed_pipelines.runs.node_dispatch as node_dispatch

    run, run_node, agent_node = _agent_to_propose_graph(
        db_session, project, admin_user, fixtures={"some_other_node": {"rows": []}}
    )
    db_session.commit()

    called: list[str] = []

    def _record(*args, **kwargs):
        called.append("dispatched")

    original = node_dispatch._dispatch_ready_node_by_type
    node_dispatch._dispatch_ready_node_by_type = _record
    try:
        node_dispatch._dispatch_ready_node(
            db_session,
            project=project,
            definition_node=agent_node,
            run_node=run_node,
            run_nodes={"agent_task": run_node},
            ordered_nodes=[agent_node],
            actor_id=admin_user.id,
            now=datetime.now(timezone.utc),
        )
    finally:
        node_dispatch._dispatch_ready_node_by_type = original

    assert called == ["dispatched"]


def test_any_step_type_may_be_mocked(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The point of the feature: a step that reads durable state can be mocked.

    An ontology_query does not read the row handoff at all -- it queries the
    store -- so pinning the step upstream of it never made its consumer see
    anything. Mocking the query itself is the only way to test the chain
    without seeding real data.
    """
    run, run_node, _agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"query": {"rows": [{"entity_id": str(uuid.uuid4()), "state": "drafting"}]}},
    )
    query_node = ExecutionNode(
        node_key="query",
        node_type="ontology_query",
        config={},
        dependencies=[],
        enabled=True,
    )

    applied = apply_node_fixture(
        db_session,
        project=project,
        run=run,
        definition_node=query_node,
        run_node=run_node,
        run_nodes={"query": run_node},
        ordered_nodes=[query_node],
        now=datetime.now(timezone.utc),
    )

    assert applied is True
    assert run_node.status == "succeeded"
    asset = run_node.output_assets[0]
    assert asset["row_count"] == 1
    # The role a REAL ontology_query emits, so its consumer matches the rows.
    assert asset["role"] == "ontology_entities"
    assert run_node.counts["mocked"] is True


def test_a_terminal_step_with_no_consumers_may_be_mocked_empty(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Mocking an external_webhook is how a test avoids firing a real one.

    It emits nothing and has no consumers, so there is no role to mismatch.
    """
    run, run_node, _agent_node = _agent_to_propose_graph(
        db_session,
        project,
        admin_user,
        fixtures={"notify": {"rows": []}},
    )
    webhook_node = ExecutionNode(
        node_key="notify",
        node_type="external_webhook",
        config={},
        dependencies=[{"node_key": "agent_task"}],
        enabled=True,
    )

    applied = apply_node_fixture(
        db_session,
        project=project,
        run=run,
        definition_node=webhook_node,
        run_node=run_node,
        run_nodes={"notify": run_node},
        ordered_nodes=[webhook_node],
        now=datetime.now(timezone.utc),
    )

    assert applied is True
    assert run_node.status == "succeeded"
    assert run_node.output_assets[0]["row_count"] == 0
