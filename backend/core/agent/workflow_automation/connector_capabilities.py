"""Runtime-aware connector capabilities used by Automation Builder routing."""

from __future__ import annotations

from typing import Any

from backend.core.agent.firecrawl_tool import firecrawl_agent_tools_enabled
from backend.core.connectors.sources.firecrawl.config import (
    OPERATION_EXTRACT,
    native_structured_extraction_available,
)


def workflow_connector_execution_capabilities(
    connector: Any,
    *,
    has_credentials: bool,
) -> dict[str, Any]:
    """Return execution choices that depend on one configured connector."""

    if str(getattr(connector, "connector_type", "")) != "firecrawl":
        return {}
    config = getattr(connector, "config_json", None)
    if not isinstance(config, dict) or config.get("operation") != OPERATION_EXTRACT:
        return {}

    native_available = native_structured_extraction_available(
        config,
        has_credentials=has_credentials,
    )
    agent_available = firecrawl_agent_tools_enabled()
    recommended_execution = (
        "native_connector" if native_available else "agent_task" if agent_available else "blocked"
    )
    reason = None
    if not native_available:
        reason = (
            "This Firecrawl connector cannot run provider-backed structured output. "
            "Use a build-mode agent task that checkpoints each firecrawl_extract "
            "source chunk, validates the checkpointed records, and pages every "
            "validated record."
            if agent_available
            else (
                "Neither native Firecrawl extraction nor the firecrawl_extract "
                "agent tool is available."
            )
        )
    return {
        "structured_extraction": {
            "native_connector_available": native_available,
            "agent_tool": "firecrawl_extract",
            "agent_tool_available": agent_available,
            "recommended_execution": recommended_execution,
            "reason": reason,
        }
    }


def native_extraction_routing_error(
    connector: Any,
    *,
    has_credentials: bool,
) -> str | None:
    capability = workflow_connector_execution_capabilities(
        connector,
        has_credentials=has_credentials,
    ).get("structured_extraction")
    if not isinstance(capability, dict):
        return None
    if capability.get("native_connector_available") is True:
        return None
    if capability.get("agent_tool_available") is True:
        return (
            "references a Firecrawl extract connector whose native structured-output "
            "provider is unavailable. Replace this connector_sync step with a "
            "build-mode agent_nodes step using the same node_key. Its goal must call "
            "firecrawl_extract until source_truncated=false, sending chunk_records on "
            "each next call, validate the checkpointed records, page "
            "validated_records until validated_records_truncated=false, and "
            "materialize only those validated records."
        )
    return (
        "references a Firecrawl extract connector with no native structured-output "
        "provider, and the firecrawl_extract agent tool is disabled. Configure one "
        "of those execution paths before authoring this step."
    )


__all__ = [
    "native_extraction_routing_error",
    "workflow_connector_execution_capabilities",
]
