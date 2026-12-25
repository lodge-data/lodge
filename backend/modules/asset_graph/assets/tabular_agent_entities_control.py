"""Attempt-fenced cancellation for row-agent writes in separate sessions."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, select

from backend.models.assets.graph_executions import AssetGraphExecution
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionCancelled,
    GraphExecutionDeadline,
)


def _utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def execution_started_at_text(value: datetime) -> str:
    """The execution start a projection run records, comparable as text across sessions."""

    return _utc(value).isoformat()


@dataclass(frozen=True)
class RowAgentExecution:
    execution_id: uuid.UUID
    tenant_id: uuid.UUID | None
    datatable_id: uuid.UUID
    attempt: int
    started_at: datetime
    session_factory: Callable[[], Session]
    deadline: GraphExecutionDeadline | None = None

    @classmethod
    def capture(cls, context, datatable, session_factory) -> RowAgentExecution | None:
        raw_id = (context.metadata or {}).get("asset_graph_execution_id")
        if raw_id is None:
            return None
        execution_id = uuid.UUID(str(raw_id))
        row = context.session.get(AssetGraphExecution, execution_id)
        if row is None or row.last_started_at is None:
            raise GraphExecutionCancelled("Row-agent execution is no longer available")
        if _utc(row.last_started_at) != _utc(context.now):
            raise GraphExecutionCancelled("Row-agent execution attempt was superseded")
        control = cls(
            execution_id,
            datatable.tenant_id,
            datatable.id,
            row.attempts,
            row.last_started_at,
            session_factory,
            context.deadline,
        )
        control.guard(context.session)
        return control

    def metadata(self) -> dict[str, Any]:
        return {
            "asset_graph_execution_id": str(self.execution_id),
            "asset_graph_execution_attempt": self.attempt,
            "asset_graph_execution_started_at": execution_started_at_text(self.started_at),
        }

    def check(self) -> None:
        with self.session_factory() as session:
            self.guard(session)

    def guard(self, session: Session, *, lock: bool = False) -> None:
        if self.deadline is not None:
            self.deadline.check()
        stmt = select(
            AssetGraphExecution.status,
            AssetGraphExecution.cancel_requested_at,
            AssetGraphExecution.attempts,
            AssetGraphExecution.last_started_at,
        ).where(
            AssetGraphExecution.id == self.execution_id,
            AssetGraphExecution.tenant_id == self.tenant_id,
            AssetGraphExecution.asset_key == "tabular_agent_entities",
            AssetGraphExecution.partition_key == str(self.datatable_id),
        )
        if lock:
            stmt = stmt.with_for_update()
        row = session.exec(stmt).first()
        if row is None:
            raise GraphExecutionCancelled("Row-agent execution cancelled or superseded")
        status, cancelled_at, attempt, started_at = row
        if (
            status != "running"
            or cancelled_at is not None
            or attempt != self.attempt
            or started_at is None
            or _utc(started_at) != _utc(self.started_at)
        ):
            raise GraphExecutionCancelled("Row-agent execution cancelled or superseded")
