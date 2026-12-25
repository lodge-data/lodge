"""Helper functions for the core agent loop.

This module is a re-export facade: the implementations live in cohesive
submodules (limits, text_delta, json_safe, text_quality,
tool_result_helpers, error_messages). Everything below stays importable
from ``backend.core.agent.loop.helpers`` for existing callers/tests.
"""

from backend.core.agent.loop.error_messages import _agent_error_message
from backend.core.agent.loop.json_safe import (
    _json_safe,
    _provider_extra_content_from_mapping,
    _provider_extra_content_from_value,
    _provider_tool_call_extra_content,
)
from backend.core.agent.loop.limits import MAX_ITERATIONS
from backend.core.agent.loop.text_delta import (
    _SENTENCE_BOUNDARY_CHARS,
    TEXT_DELTA_FLUSH_INTERVAL_SECONDS,
    TEXT_DELTA_FLUSH_MAX_CHARS,
    _text_delta_ready,
)
from backend.core.agent.loop.tool_result_helpers import (
    _parse_tool_result,
    _tool_error_message,
    _tool_result_has_evidence,
)

__all__ = [
    "TEXT_DELTA_FLUSH_INTERVAL_SECONDS",
    "TEXT_DELTA_FLUSH_MAX_CHARS",
    "MAX_ITERATIONS",
    "_SENTENCE_BOUNDARY_CHARS",
    "_agent_error_message",
    "_json_safe",
    "_parse_tool_result",
    "_provider_extra_content_from_mapping",
    "_provider_extra_content_from_value",
    "_provider_tool_call_extra_content",
    "_text_delta_ready",
    "_tool_error_message",
    "_tool_result_has_evidence",
]
