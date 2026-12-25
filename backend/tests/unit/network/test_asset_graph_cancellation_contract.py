"""Cancellation wins over late worker results."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph.dispatch.status import record_execution_results
from backend.modules.asset_graph.runtime.runner import (
    AssetRunResult,
    MaterializationRunResult,
    RunStatus,
)

pytestmark = pytest.mark.unit


def test_success_result_preserves_concurrent_cancellation(db_session: Session) -> None:
    now = datetime.now(timezone.utc)
    row = AssetGraphExecution(
        asset_key="success.asset",
        partition_key=None,
        dedupe_key="legacy\x1fmain\x1fsuccess.asset\x1f",
        source="sensor",
        status=AssetGraphExecutionStatus.CANCELLED,
        cancel_requested_at=now,
        next_attempt_at=now,
    )
    db_session.add(row)
    db_session.commit()

    record_execution_results(
        db_session,
        run=MaterializationRunResult(
            per_asset=(
                AssetRunResult(key="success.asset", status=RunStatus.SUCCESS, duration_ms=1),
            ),
        ),
        source="sensor",
        partition_keys=None,
        now=now,
        tenant_id=None,
    )
    db_session.commit()
    db_session.refresh(row)

    assert row.status == AssetGraphExecutionStatus.CANCELLED
    assert row.cancel_requested_at is not None


def test_cancelled_result_terminalizes_durable_execution(db_session: Session) -> None:
    now = datetime.now(timezone.utc)
    row = AssetGraphExecution(
        asset_key="cancelled.asset",
        partition_key=None,
        dedupe_key="legacy\x1fmain\x1fcancelled.asset\x1f",
        source="sensor",
        status=AssetGraphExecutionStatus.RUNNING,
        next_attempt_at=now,
    )
    db_session.add(row)
    db_session.commit()

    record_execution_results(
        db_session,
        run=MaterializationRunResult(
            per_asset=(
                AssetRunResult(
                    key="cancelled.asset",
                    status=RunStatus.CANCELLED,
                    error="operator cancelled",
                    duration_ms=1,
                ),
            ),
        ),
        source="sensor",
        partition_keys=None,
        now=now,
        tenant_id=None,
    )
    db_session.commit()
    db_session.refresh(row)

    assert row.status == AssetGraphExecutionStatus.CANCELLED
    assert row.last_error == "operator cancelled"
