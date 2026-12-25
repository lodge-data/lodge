"""All governed dispatch paths enforce declared service prerequisites."""

import ast
import inspect

import pytest

from backend.modules.managed_pipelines.runs.node_dispatch import _dispatch_ready_node
from backend.modules.ontology.operations.execution_worker import execute_claimed_operation
from backend.modules.ontology.operations.run_execution import _execute_operation_run_scoped
from backend.modules.ontology.operations.run_lifecycle import approve_operation_run

pytestmark = pytest.mark.contract


@pytest.mark.parametrize(
    "entrypoint,guard",
    [
        (approve_operation_run, "check_operation_connection"),
        (_execute_operation_run_scoped, "check_operation_connection"),
        (execute_claimed_operation, "check_operation_connection"),
        (_dispatch_ready_node, "check_node_connection"),
    ],
)
def test_connection_check_cannot_be_removed_from_dispatch(entrypoint, guard):
    tree = ast.parse(inspect.getsource(entrypoint))
    calls = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert guard in calls, f"{entrypoint.__name__} must fail closed before dispatch"
