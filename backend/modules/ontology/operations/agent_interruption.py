"""What an operation agent run cut short by a worker restart may do next.

An operation's agent can change data through its tools (entity and
relationship writes, delivered files) before it reports, so an attempt a
deploy cut short cannot be replayed blindly: a second agent could repeat
those changes. The operation's own effects are safe either way. The worker
applies them from the accepted report in the same transaction that ends the
run (or holds them for a reviewer there), and a cut-short attempt never got
that far.

The ledger on the execution's checkpoint is the evidence. Each claim of an
agent-task execution counts itself there, and each gated call the agent is
allowed to make is recorded there before it runs. ``report_operation_result``
is the exception: it only stages the report, which every attempt clears
before its agent starts. An interrupted attempt is replayed when its ledger
shows no recorded change, and failed with a reason saying what to do when it
does, or when the ledger is missing.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.contracts import MutationRecorder
from backend.core.runtime import InterruptedRunVerdict
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution

#: The adapter whose attempts keep a ledger, take a worker Shutdown as an
#: interruption, and are ruled on by :func:`interrupted_agent_verdict`.
AGENT_TASK_ADAPTER = "agent_task"
#: Checkpoint key of the ledger: ``{"claims": int, "changes": {tool: count}}``.
LEDGER_KEY = "agent_ledger"
#: Claims after which an interrupted agent is not started again. Each claim
#: pays for a fresh agent from the beginning; a run cut short this often is
#: losing to something other than an unlucky deploy.
MAX_AGENT_CLAIMS = 3
#: The one gated tool that changes nothing a replay could repeat.
_REPORT_TOOL = "report_operation_result"

UNTRACKED_INTERRUPTION = (
    "Interrupted by a platform restart before its agent finished. The run started "
    "before agent changes were tracked, so it was not restarted automatically in case "
    "its agent had already changed data. The operation's own effects were not applied. "
    "Propose it again."
)


def open_agent_ledger(session: Session, *, execution_id: uuid.UUID) -> None:
    """Count one more claim of an agent-task execution, in the claim's transaction."""
    if not _bump(session, col(OntologyOperationExecution.id) == execution_id, claim=True):
        raise RuntimeError(f"operation execution {execution_id} disappeared during its claim")
    session.flush()


def agent_change_recorder(
    session_factory: Callable[[], Session], *, operation_run_id: uuid.UUID
) -> MutationRecorder:
    """The write-ahead recorder for one operation run's agent.

    Commits before the call runs, in its own transaction, so the record
    survives the worker being killed during the call. Records are never
    fenced by the lease: a change made by a worker that lost its lease still
    happened.
    """

    def record(tool_name: str, mutation_kind: str) -> None:
        del mutation_kind
        if tool_name == _REPORT_TOOL:
            return
        from backend.core.runtime import bounded_session
        from backend.modules.ontology.operations.execution_run_kind import (
            OPERATION_EXECUTION_RUN_KIND,
        )

        with bounded_session(OPERATION_EXECUTION_RUN_KIND, session_factory=session_factory) as s:
            predicate = col(OntologyOperationExecution.operation_run_id) == operation_run_id
            if not _bump(s, predicate, change=tool_name):
                raise RuntimeError(
                    f"operation run {operation_run_id} has no execution to record changes on"
                )
            s.commit()

    return record


def interrupted_agent_verdict(execution: Any) -> InterruptedRunVerdict | None:
    """Replay an interrupted agent-task attempt only when its ledger shows no change.

    ``None`` for every other adapter: their attempt budget already says
    whether they replay.
    """
    if execution.adapter != AGENT_TASK_ADAPTER:
        return None
    ledger = (execution.checkpoint or {}).get(LEDGER_KEY)
    if not isinstance(ledger, dict):
        return InterruptedRunVerdict(error=UNTRACKED_INTERRUPTION)
    changes = {str(k): int(v) for k, v in dict(ledger.get("changes") or {}).items()}
    if changes:
        return InterruptedRunVerdict(error=_changed_message(changes))
    claims = int(ledger.get("claims") or 0)
    if claims >= MAX_AGENT_CLAIMS:
        return InterruptedRunVerdict(
            error=(
                f"Interrupted by platform restarts {claims} times before its agent finished. "
                "Its agent changed nothing and the operation wrote nothing. Propose it again."
            ),
        )
    return InterruptedRunVerdict()


def _changed_message(changes: dict[str, int]) -> str:
    total = sum(changes.values())
    calls = ", ".join(f"{tool} x{count}" for tool, count in sorted(changes.items()))
    return (
        "Interrupted by a platform restart before its agent finished. The agent had "
        f"already made {total} change{'s' if total != 1 else ''} ({calls}), so it was not "
        "restarted automatically, which could repeat them. The operation's own effects "
        "were not applied. Check those changes, then propose the operation again."
    )


def _bump(
    session: Session, predicate: Any, *, claim: bool = False, change: str | None = None
) -> bool:
    """Count a claim or one change in the locked row's ledger; False if no row."""
    execution = session.exec(
        select(OntologyOperationExecution)
        .where(predicate)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if execution is None:
        return False
    checkpoint = dict(execution.checkpoint or {})
    ledger = checkpoint.get(LEDGER_KEY)
    ledger = dict(ledger) if isinstance(ledger, dict) else {}
    changes = dict(ledger.get("changes") or {})
    if change is not None:
        changes[change] = int(changes.get(change) or 0) + 1
    claims = int(ledger.get("claims") or 0) + (1 if claim else 0)
    execution.checkpoint = {**checkpoint, LEDGER_KEY: {"claims": claims, "changes": changes}}
    session.add(execution)
    return True


__all__ = [
    "AGENT_TASK_ADAPTER",
    "LEDGER_KEY",
    "MAX_AGENT_CLAIMS",
    "UNTRACKED_INTERRUPTION",
    "agent_change_recorder",
    "interrupted_agent_verdict",
    "open_agent_ledger",
]
