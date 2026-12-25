"""Delayed-message promotion must not rewrite a message's project branch."""

from __future__ import annotations

import uuid

import dramatiq
from dramatiq import Message, Worker
from dramatiq.brokers.stub import StubBroker

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.workers import ProjectBranchContextMiddleware


def _message() -> Message[None]:
    return Message(
        queue_name="default",
        actor_name="branch_context_test",
        args=(),
        kwargs={},
        options={},
    )


def test_promoting_a_stamped_delayed_message_preserves_its_branch() -> None:
    middleware = ProjectBranchContextMiddleware()
    project_branch_id = uuid.uuid4()
    message = _message()
    with selected_branch_scope(project_branch_id):
        middleware.before_enqueue(None, message, 60_000)

    # Dramatiq's consumer thread promotes the message with no ambient branch.
    assert current_project_branch_id() is None
    middleware.before_enqueue(None, message, None)

    assert message.options["project_branch_id"] == str(project_branch_id)


def test_unmarked_option_is_still_rewritten_when_no_branch_is_selected() -> None:
    middleware = ProjectBranchContextMiddleware()
    message = _message().copy(options={"project_branch_id": str(uuid.uuid4())})

    middleware.before_enqueue(None, message, None)

    assert message.options["project_branch_id"] is None


def test_delayed_message_runs_in_its_original_branch_through_a_real_worker() -> None:
    """The broker-level regression: eta promotion used to restamp Main."""

    seen: list[uuid.UUID | None] = []
    broker = StubBroker()
    broker.add_middleware(ProjectBranchContextMiddleware())
    previous = dramatiq.get_broker()
    dramatiq.set_broker(broker)
    try:

        @dramatiq.actor(actor_name="branch_delay_probe", queue_name="branch_delay")
        def probe() -> None:
            seen.append(current_project_branch_id())

        project_branch_id = uuid.uuid4()
        worker = Worker(broker, worker_timeout=100, worker_threads=1)
        worker.start()
        try:
            with selected_branch_scope(project_branch_id):
                probe.send_with_options(delay=300)
            broker.join("branch_delay", timeout=10_000)
            worker.join()
        finally:
            worker.stop()
        assert seen == [project_branch_id]
    finally:
        dramatiq.set_broker(previous)
