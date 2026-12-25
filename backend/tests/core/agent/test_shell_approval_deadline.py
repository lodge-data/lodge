from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

from backend.core.agent import approvals
from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.shell_runtime import session
from backend.core.agent.shell_runtime import tool as tool_module
from backend.core.agent.shell_runtime.broker import CapabilityBroker
from backend.core.agent.shell_runtime.deadline import ApprovalAwareDeadline, DeadlineCancellation
from backend.core.agent.shell_runtime.tool import AgentShellTool
from backend.core.sandbox.os_launch import RUNNER_JOBS_DIR_ENV, RUNNER_SOCKET_ENV
from backend.core.sandbox.runner_service import SandboxRunnerHandler, SandboxRunnerServer


class WriteRecord(Tool):
    def __init__(self) -> None:
        self.calls = 0

    def name(self) -> str:
        return "write_record"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Write a record",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        }

    def mutation_kind(self, tool_input: dict) -> str:
        return "record_write"

    def preview(self, tool_input: dict) -> ToolPreview:
        return ToolPreview(summary="Write a record", subject="record:one")

    async def execute(self, tool_input: dict) -> dict:
        self.calls += 1
        return {"written": True}


def test_deadline_excludes_approval_wait_but_bounds_total_wait() -> None:
    now = [0.0]
    deadline = ApprovalAwareDeadline(10, 20, clock=lambda: now[0])
    now[0] = 4
    with deadline.waiting_for_approval():
        now[0] = 19
        assert not deadline.expired()
    now[0] = 24
    assert not deadline.expired()
    with deadline.waiting_for_approval():
        now[0] = 30
        assert deadline.expired()


def test_expired_deadline_cannot_be_revived_by_an_approval() -> None:
    now = [0.0]
    deadline = ApprovalAwareDeadline(1, 10, clock=lambda: now[0])
    now[0] = 2
    with deadline.waiting_for_approval():
        assert deadline.expired()
    assert deadline.expired()


def test_approval_wait_budget_does_not_include_unused_execution_time() -> None:
    now = [0.0]
    deadline = ApprovalAwareDeadline(10, 5, clock=lambda: now[0])
    with deadline.waiting_for_approval():
        now[0] = 5
        assert deadline.expired()


def test_stop_signal_observes_cancellation_and_deadline() -> None:
    now = [0.0]
    deadline = ApprovalAwareDeadline(1, 10, clock=lambda: now[0])
    cancelled = threading.Event()
    signal = DeadlineCancellation(deadline, cancelled)
    assert not signal.wait(0)
    cancelled.set()
    assert signal.wait(0)
    cancelled.clear()
    now[0] = 2
    assert signal.is_set()


def test_cancelled_broker_cannot_apply_a_late_approval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entered = threading.Event()
    release = threading.Event()
    cancelled = threading.Event()
    monkeypatch.setattr(approvals, "create_request", lambda *args, **kwargs: object())

    def wait_for_approval(_request: object, **_kwargs: object) -> approvals.ApprovalOutcome:
        entered.set()
        assert release.wait(3)
        return approvals.ApprovalOutcome(decision=approvals.APPROVE_ONCE)

    monkeypatch.setattr(approvals, "wait_for_decision_blocking", wait_for_approval)
    tool = WriteRecord()
    context = AgentInvocationContext(
        conversation_id=uuid.uuid4(),
        model_id="test",
        tool_name="execute_shell",
        tool_call_id="call",
        turn_index=1,
        permission_mode="approve",
    )
    broker = CapabilityBroker(
        socket_path=tmp_path / "broker.sock",
        tools=[tool],
        context=context,
        cancel_event=cancelled,
    )
    errors: list[Exception] = []

    def dispatch() -> None:
        try:
            broker._dispatch({"action": "call", "name": tool.name(), "arguments": {}})
        except Exception as exc:
            errors.append(exc)

    worker = threading.Thread(target=dispatch)
    worker.start()
    assert entered.wait(3)
    cancelled.set()
    release.set()
    worker.join(timeout=3)
    assert not worker.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], TimeoutError)


def test_cancelled_approval_stops_waiting_and_removes_the_prompt(redis_client) -> None:
    conversation_id = uuid.uuid4()
    request = approvals.create_request(
        conversation_id, kind="record_write", subject="record:one", reason="Write a record"
    )
    cancelled = threading.Event()
    outcomes: list[approvals.ApprovalOutcome] = []
    worker = threading.Thread(
        target=lambda: outcomes.append(
            approvals.wait_for_decision_blocking(request, cancel_requested=cancelled.is_set)
        )
    )
    worker.start()
    cancelled.set()
    worker.join(timeout=3)
    assert not worker.is_alive()
    assert outcomes[0].decision == approvals.ABANDONED
    assert approvals.pending_for_conversation(conversation_id) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("approval_delay", "approval_budget", "expected_ok"),
    [(1.5, 600, True), (2.5, 1, False)],
)
async def test_remote_shell_bounds_approval_wait_separately_from_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    approval_delay: float,
    approval_budget: int,
    expected_ok: bool,
) -> None:
    with tempfile.TemporaryDirectory(prefix="approval-clock-", dir="/tmp") as root:
        jobs = Path(root) / "jobs"
        jobs.mkdir()
        runner_socket = Path(root) / "runner.sock"
        monkeypatch.setenv(RUNNER_SOCKET_ENV, str(runner_socket))
        monkeypatch.setenv(RUNNER_JOBS_DIR_ENV, str(jobs))
        (tmp_path / "work").mkdir()
        monkeypatch.setattr(session, "branch_session_workdir", lambda *_: tmp_path / "work")
        monkeypatch.setattr(session, "MAX_APPROVAL_WAIT_SECONDS", approval_budget)
        monkeypatch.setattr(tool_module, "MAX_APPROVAL_WAIT_SECONDS", approval_budget)
        monkeypatch.setattr(approvals, "create_request", lambda *args, **kwargs: object())

        def approve_after_delay(_request: object, **_kwargs: object) -> approvals.ApprovalOutcome:
            time.sleep(approval_delay)
            return approvals.ApprovalOutcome(decision=approvals.APPROVE_ONCE)

        monkeypatch.setattr(approvals, "wait_for_decision_blocking", approve_after_delay)
        server = SandboxRunnerServer(str(runner_socket), SandboxRunnerHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            capability = WriteRecord()
            shell = AgentShellTool(conversation_id=uuid.uuid4(), capabilities=[capability])
            shell.set_invocation_context(
                AgentInvocationContext(
                    conversation_id=uuid.uuid4(),
                    model_id="test",
                    tool_name="execute_shell",
                    tool_call_id="call-1",
                    turn_index=1,
                    permission_mode="approve",
                )
            )
            result = await shell.execute(
                {
                    "command": "lodge call write_record --json '{}'",
                    "timeout_seconds": 1,
                }
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    assert result["ok"] is expected_ok, result
    if expected_ok:
        assert '"written": true' in result["stdout_preview"]
        assert capability.calls == 1
    else:
        assert result["error"] == "command exceeded 1s"
        assert capability.calls == 0


@pytest.mark.asyncio
async def test_shell_still_stops_a_command_that_exceeds_its_execution_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(RUNNER_SOCKET_ENV, raising=False)
    (tmp_path / "work").mkdir()
    monkeypatch.setattr(session, "branch_session_workdir", lambda *_: tmp_path / "work")
    shell = AgentShellTool(conversation_id=uuid.uuid4(), capabilities=[])
    result = await shell.execute({"command": "sleep 5", "timeout_seconds": 1})
    assert result == {"ok": False, "error": "command exceeded 1s"}


@pytest.mark.asyncio
async def test_cancelling_shell_stops_an_unresponsive_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(RUNNER_SOCKET_ENV, raising=False)
    (tmp_path / "work").mkdir()
    monkeypatch.setattr(session, "branch_session_workdir", lambda *_: tmp_path / "work")
    shell = AgentShellTool(conversation_id=uuid.uuid4(), capabilities=[])
    running = asyncio.create_task(shell.execute({"command": "sleep 30", "timeout_seconds": 10}))
    await asyncio.sleep(0.3)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(running, timeout=3)
