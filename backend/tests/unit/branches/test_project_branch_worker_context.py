"""Worker-boundary tests for durable project-branch context."""

from __future__ import annotations

import uuid

import pytest
from dramatiq import Message

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.core.project_branches.runtime import resolve_project_branch_argument
from backend.workers import ProjectBranchContextMiddleware


def _message() -> Message[None]:
    return Message(
        queue_name="default",
        actor_name="branch_context_test",
        args=(),
        kwargs={},
        options={},
    )


def test_branch_context_survives_enqueue_and_worker_boundaries() -> None:
    middleware = ProjectBranchContextMiddleware()
    project_branch_id = uuid.uuid4()
    message = _message()

    with selected_branch_scope(project_branch_id):
        middleware.before_enqueue(None, message, None)

    assert message.options == {
        "project_branch_id": str(project_branch_id),
        "project_branch_stamped": True,
    }
    assert current_project_branch_id() is None

    middleware.before_process_message(None, message)
    assert current_project_branch_id() == project_branch_id

    middleware.after_process_message(None, message)
    assert current_project_branch_id() is None


def test_main_and_skipped_messages_leave_no_worker_branch_context() -> None:
    middleware = ProjectBranchContextMiddleware()
    message = _message()

    middleware.before_enqueue(None, message, None)
    assert message.options == {"project_branch_id": None, "project_branch_stamped": True}

    with selected_branch_scope(uuid.uuid4()):
        middleware.before_process_message(None, message)
        assert current_project_branch_id() is None
        middleware.after_skip_message(None, message)
        assert current_project_branch_id() is None


def test_enqueue_cannot_override_the_ambient_branch_with_main() -> None:
    middleware = ProjectBranchContextMiddleware()
    project_branch_id = uuid.uuid4()
    message = _message().copy(options={"project_branch_id": None})

    with selected_branch_scope(project_branch_id):
        middleware.before_enqueue(None, message, None)

    assert message.options["project_branch_id"] == str(project_branch_id)


def test_malformed_message_clears_stale_worker_branch_context() -> None:
    middleware = ProjectBranchContextMiddleware()
    message = _message().copy(options={"project_branch_id": "not-a-uuid"})

    with selected_branch_scope(uuid.uuid4()):
        with pytest.raises(ValueError, match="invalid project branch id"):
            middleware.before_process_message(None, message)
        assert current_project_branch_id() is None


def test_explicit_actor_route_cannot_switch_from_broker_branch() -> None:
    broker_branch = uuid.uuid4()
    forged_branch = uuid.uuid4()

    with selected_branch_scope(broker_branch):
        with pytest.raises(ValueError, match="does not match queue context"):
            resolve_project_branch_argument(forged_branch)
        assert resolve_project_branch_argument(broker_branch) == broker_branch
