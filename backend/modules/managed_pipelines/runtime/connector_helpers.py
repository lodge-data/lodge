"""Shared constants and small helpers used across the connector runtime split."""

from __future__ import annotations

import uuid
from typing import Any

from backend.models.connectors.configs import ConnectorConfig
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

CONNECTOR_DISPATCH_MODE_OBSERVE = "observe"
CONNECTOR_DISPATCH_MODE_PIPELINE = "pipeline"
CONNECTOR_SUPPRESS_OUTPUTS_KEY = "suppress_connector_outputs"
LIVE_STREAM_PREVIEW_CAPTURE_SECONDS = 5
LIVE_STREAM_PREVIEW_CONNECTOR_TYPES = frozenset(
    {
        "coinbase_market_data",
        "hyperliquid_market_data",
        "yahoo_finance_live_market_data",
    }
)


def _assert_connector_runnable(connector: ConnectorConfig) -> None:
    """Reject a connector that cannot sync yet. Shared by both the test and
    pipeline dispatchers so the runnable rule lives in one place."""
    if connector.status == "disconnected":
        raise ManagedPipelineValidationError("connector is disconnected")
    if connector.status == "configuration_required":
        raise ManagedPipelineValidationError(
            "connector is not configured yet; add its required settings and "
            "credentials from the connector setup UI before running"
        )


def _coerce_uuid(value: Any, field_name: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(f"{field_name} must be a UUID") from exc
