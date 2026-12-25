"""Where an agent task reports, independent of what invoked it.

An agent task was written as a pipeline node and reached into
``ManagedPipelineRunNode`` for four things: an id to correlate side work, the
run/node identity the agent loop labels itself with, a place to record counts,
and whether cancellation has been requested.

None of those are pipeline concepts. Naming them as a sink lets the same task
be driven by an operation, which is what the operational lifecycle needs now
that operations no longer live inside a DAG -- without duplicating the runtime
that actually executes agents.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from sqlmodel import Session


@runtime_checkable
class AgentTaskSink(Protocol):
    """The four things an agent task needs from whatever invoked it."""

    @property
    def correlation_id(self) -> uuid.UUID:
        """Correlates side work the task spawns back to its caller."""

    @property
    def run_id(self) -> uuid.UUID:
        """Identity the agent loop labels itself with, for run-scoped telemetry."""

    @property
    def node_key(self) -> str:
        """Human-readable label for this unit of work."""

    def record_counts(self, session: Session, **counts: Any) -> None:
        """Record progress counters the caller surfaces to an operator."""

    def is_cancel_requested(self) -> bool:
        """Whether the caller has been asked to stop.

        Polled between continuations, so cancellation is cooperative: the task
        finishes the step it is on and then stops, rather than being killed
        mid-write.
        """


@dataclass
class PipelineNodeSink:
    """The sink a managed pipeline provides: its own run node."""

    run_node: Any

    @property
    def correlation_id(self) -> uuid.UUID:
        return self.run_node.id

    @property
    def run_id(self) -> uuid.UUID:
        return self.run_node.run_id

    @property
    def node_key(self) -> str:
        return self.run_node.node_key

    def record_counts(self, session: Session, **counts: Any) -> None:
        self.run_node.counts = {**(self.run_node.counts or {}), **counts}
        session.add(self.run_node)

    def is_cancel_requested(self) -> bool:
        from backend.core.jobs.cancel_flag import is_run_cancel_requested

        return is_run_cancel_requested(self.run_node.run_id)


__all__ = ["AgentTaskSink", "PipelineNodeSink"]
