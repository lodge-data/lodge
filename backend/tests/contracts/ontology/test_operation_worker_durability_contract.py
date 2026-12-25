"""Architecture gate for every worker-backed ontology operation adapter."""

from __future__ import annotations

import ast
import inspect
import uuid

from backend.core.agent.ontology_operation_control_tool import ControlOntologyOperationTool
from backend.core.agent.ontology_operation_tools import ProposeOntologyOperationTool
from backend.core.agent.ontology_workspace.control_schema import (
    CONTROL_ONTOLOGY_WORKSPACE_SCHEMA,
)
from backend.core.ops.tasks.system.run_recovery import ADOPTED_RUN_KINDS
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import WORKER_BACKED_OPERATION_ADAPTERS
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.execution_run_kind import (
    OPERATION_EXECUTION_RUN_KIND,
)
from backend.modules.ontology.operations.execution_worker import _executor


def test_rule_function_dispatch_uses_the_fenced_operation_worker() -> None:
    from backend.modules.ontology.operations.execution_worker import execute_claimed_operation
    from backend.modules.ontology.operations.rule_function_worker import (
        execute_claimed_rule_function,
        queue_rule_function,
    )

    def calls(function):
        tree = ast.parse(inspect.getsource(function))
        return {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }

    assert "schedule_operation_worker" in calls(queue_rule_function)
    assert "execute_claimed_rule_function" in calls(execute_claimed_operation)
    assert {"lock_run_for_commit", "complete_run"} <= calls(execute_claimed_rule_function)


def test_every_worker_adapter_uses_the_single_durable_execution_contract() -> None:
    assert OPERATION_EXECUTION_RUN_KIND in ADOPTED_RUN_KINDS
    assert OPERATION_EXECUTION_RUN_KIND.model is OntologyOperationExecution
    for adapter in WORKER_BACKED_OPERATION_ADAPTERS:
        assert callable(_executor(adapter))


def test_one_execution_row_is_unique_per_operation_run() -> None:
    unique_indexes = {
        index.name for index in OntologyOperationExecution.__table__.indexes if index.unique
    }
    assert "uq_ontology_operation_execution_run" in unique_indexes


def test_observation_correction_uses_existing_agent_operation_surface(
    session_factory, project: Project
) -> None:
    adapter_enum = CONTROL_ONTOLOGY_WORKSPACE_SCHEMA["parameters"]["properties"][
        "execution_adapter"
    ]["enum"]
    assert "observation_identity_correction" in adapter_enum

    # The propose description lists the project's operation catalog, so it
    # reads a real project.
    propose = ProposeOntologyOperationTool(session_factory, project.id).schema()
    control = ControlOntologyOperationTool(lambda: None, uuid.uuid4()).schema()
    assert {"operation_type_id", "target_entity_id", "source_refs"} <= set(
        propose["parameters"]["required"]
    )
    assert {"inspect", "cancel", "execute"} <= set(
        control["parameters"]["properties"]["action"]["enum"]
    )
