"""Readable progress events for managed-pipeline agent-task nodes."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from typing import Any

import backend.modules.managed_pipelines.events as _events
from backend.core.agent.loop import AgentLoop
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.agent_task_common import json_safe
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

_DOCUMENT_RENDERER_UNAVAILABLE_MESSAGE = (
    "required document renderer is unavailable for this Office deliverable. "
    "Start the Lodge UNO document-renderer sidecar, then rerun the step."
)


async def collect_agent_loop_events(
    agent: AgentLoop,
    messages: list[dict[str, Any]],
    *,
    run_id: uuid.UUID,
    node_key: str,
    inactivity_timeout_seconds: float,
    should_cancel: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    final_text = ""
    events: list[dict[str, Any]] = []
    document_output_ready = False
    loop_error_seen = False
    # should_cancel hits Redis; checking it before every event (including
    # each text_delta) would turn streaming into a Redis hot loop, so the
    # check is throttled to at most once per second.
    last_cancel_check = float("-inf")
    stream: Any = agent.run(messages).__aiter__()
    while True:
        now = time.monotonic()
        if now - last_cancel_check >= 1.0:
            last_cancel_check = now
            if should_cancel():
                with contextlib.suppress(Exception):
                    if isinstance(stream, AsyncGenerator):
                        await stream.aclose()
                raise ManagedPipelineValidationError("agent task cancelled by operator")
        try:
            event = await asyncio.wait_for(
                stream.__anext__(),
                timeout=inactivity_timeout_seconds,
            )
        except StopAsyncIteration:
            final = final_text.strip()
            if not final and document_output_ready and not loop_error_seen:
                # The loop finished cleanly after materializing the
                # deliverable but produced no closing prose. Keep the
                # transcript readable without implying the output was a
                # partial draft. When the loop ended on an error event
                # instead, final_text stays empty so the runtime surfaces
                # the loop error rather than a fabricated success line.
                final = "Done: delivered the run's document output."
            return {"final_text": final, "events": events}
        except TimeoutError as exc:
            raise ManagedPipelineValidationError(
                "agent task had no activity for "
                f"{int(inactivity_timeout_seconds)}s"
            ) from exc
        event_type = event.type
        if event_type == "text_delta":
            # ``text_final`` carries the consolidated turn text; storing
            # each delta too would double-count text in the transcript.
            # Deltas still reset the inactivity timeout above.
            continue
        raw_data = json_safe(event.data)
        data = raw_data if isinstance(raw_data, dict) else {"value": raw_data}
        if event_type == "text_final":
            event_type = "text"
            data = {"text": str(data.get("text") or "")}
        events.append({"type": event_type, **data})
        emit_agent_event_progress(
            run_id=run_id,
            node_key=node_key,
            event_type=event_type,
            data=data,
            event_count=len(events),
        )
        if event_type == "text":
            final_text += str(data.get("text") or "")
        if event_type == "error":
            loop_error_seen = True
        if _document_renderer_unavailable(event_type, data):
            with contextlib.suppress(Exception):
                await stream.aclose()
            raise ManagedPipelineValidationError(_DOCUMENT_RENDERER_UNAVAILABLE_MESSAGE)
        # Never terminate the stream at the first materialized document.
        # Multi-pass assemblies checkpoint or deliver intermediate files,
        # and cutting the loop there truncated scheduled runs to a shallow
        # first draft (run 7569d076: the loop was killed at the first
        # deliver_file, before the agent could measure coverage, continue
        # expanding, or close its goal). The agent loop itself decides when
        # the run is complete via its goal/stop machinery.
        if agent_task_document_output_ready(event_type, data):
            document_output_ready = True


def _document_renderer_unavailable(event_type: str, data: dict[str, Any]) -> bool:
    if event_type != "tool_result":
        return False
    tool_name = data.get("tool_name") or data.get("tool") or data.get("name")
    if tool_name != "run_python":
        return False
    result = data.get("result")
    if not isinstance(result, dict):
        return False
    if result.get("render_hint") != "deliverable_verify":
        return False
    if int(result.get("rendered_page_count") or 0) > 0:
        return False
    render_note = str(result.get("render_note") or "").lower()
    return "renderer unavailable" in render_note


def emit_agent_event_progress(
    *,
    run_id: uuid.UUID,
    node_key: str,
    event_type: str,
    data: dict[str, Any],
    event_count: int,
) -> None:
    if event_type in ("text", "text_delta", "text_final"):
        return
    raw_phase = str(event_type or "agent_event")
    phase = f"{raw_phase}_{event_count}"[:64]
    label = agent_event_label(event_type, data)
    details = agent_event_details(event_type, data)
    _events.emit_node_progress_isolated(
        run_id=run_id,
        node_key=node_key,
        phase=f"agent_{phase}",
        phase_label=label,
        message=label,
        counts={"agent_event_count": event_count},
        details=details,
    )


def agent_event_label(event_type: str, data: dict[str, Any]) -> str:
    tool_name = data.get("tool_name") or data.get("tool") or data.get("name")
    if tool_name:
        return _agent_tool_progress_label(event_type, str(tool_name), data)
    if event_type == "tool_call":
        return "Preparing the next step"
    if event_type == "tool_result":
        return "Updated the draft"
    if event_type == "error":
        return "Step needs attention"
    message = data.get("message") or data.get("summary")
    if isinstance(message, str) and message.strip():
        return message.strip()[:160]
    return "Working"


def agent_event_details(event_type: str, data: dict[str, Any]) -> dict[str, Any]:
    details: dict[str, Any] = {"event_type": event_type}
    tool_name = data.get("tool_name") or data.get("tool") or data.get("name")
    if tool_name:
        details["tool"] = str(tool_name)
    tool_call_id = data.get("tool_call_id")
    if isinstance(tool_call_id, str) and tool_call_id:
        details["tool_call_id"] = tool_call_id
    if event_type == "tool_start":
        tool_input = data.get("input")
        if isinstance(tool_input, dict):
            details["input_summary"] = summarize_agent_tool_input(tool_input)
            preview = activity_payload_preview(tool_input)
            if preview:
                details["input_preview"] = preview
            code = extract_code_snippet(tool_input)
            if code:
                details["code"] = code
        return details
    if event_type == "tool_result":
        result = data.get("result")
        if isinstance(result, dict):
            details["result_summary"] = summarize_agent_tool_result(result)
            result_preview = activity_payload_preview(result)
            if result_preview:
                details["result_preview"] = result_preview
            code = extract_code_snippet(result)
            if code:
                details["code"] = code
            preview = extract_agent_result_preview(result)
            if preview:
                details["preview"] = preview
            details["result_kind"] = result.get("render_hint")
        details["is_error"] = bool(data.get("is_error"))
        return details
    message = data.get("message")
    if isinstance(message, str) and message:
        details["message"] = message
    return details


def summarize_agent_tool_input(tool_input: dict[str, Any]) -> str:
    action = tool_input.get("action")
    if isinstance(action, str):
        return _summarize_structured_payload(
            tool_input,
            prefix=f"Requested {_humanize_identifier(action)}",
        )
    payload = tool_input.get("payload")
    if isinstance(payload, dict) and isinstance(payload.get("action"), str):
        return summarize_agent_tool_input(payload)
    if "query" in tool_input and isinstance(tool_input["query"], str):
        return tool_input["query"][:500]
    return _compact_json_text(tool_input, limit=800)


def summarize_agent_tool_result(result: dict[str, Any]) -> str:
    error = result.get("error")
    if isinstance(error, str) and error:
        return error[:800]
    action = result.get("action")
    prefix = (
        f"Completed {_humanize_identifier(action)}"
        if isinstance(action, str)
        else _result_prefix(result)
    )
    return _summarize_structured_payload(result, prefix=prefix)


def extract_agent_result_preview(result: dict[str, Any]) -> dict[str, Any] | None:
    text = result.get("materialized_text")
    if isinstance(text, str) and text.strip():
        return {"kind": "text", "text": text[:4_000], "truncated": len(text) > 4_000}

    workspace = result.get("workspace")
    if isinstance(workspace, dict):
        workspace_text = workspace.get("materialized_text")
        if isinstance(workspace_text, str) and workspace_text.strip():
            return {
                "kind": "text",
                "text": workspace_text[:4_000],
                "truncated": len(workspace_text) > 4_000,
            }

    preview_keys = {
        "columns",
        "download_formats",
        "format",
        "page_count",
        "pdf_size_bytes",
        "render_hint",
        "row_count",
        "sample_rows",
        "size_bytes",
        "status",
    }
    preview = {key: result[key] for key in preview_keys if key in result}
    rows = result.get("rows")
    if isinstance(rows, list) and rows:
        preview["sample_rows"] = rows[:5]
        preview.setdefault("row_count", len(rows))
    if preview:
        preview["kind"] = "artifact_summary"
        return preview
    return None


def extract_code_snippet(value: dict[str, Any]) -> str | None:
    for key in ("source_code", "code", "python", "sql"):
        code = value.get(key)
        if isinstance(code, str) and code.strip():
            return code[:12_000]
    payload = value.get("payload")
    if isinstance(payload, dict):
        return extract_code_snippet(payload)
    operations = value.get("operations")
    if isinstance(operations, list):
        snippets: list[str] = []
        for operation in operations:
            if isinstance(operation, dict):
                code = extract_code_snippet(operation)
                if code:
                    snippets.append(code)
        if snippets:
            return "\n\n".join(snippets)[:12_000]
    return None


_ACTIVITY_PAYLOAD_DROP_KEYS = {
    "active_tab_id",
    "asset_id",
    "content_base64",
    "conversation_id",
    "definition_id",
    "id",
    "payload",
    "project_id",
    "provenance_records",
    "raw_event",
    "rows",
    "source_refs",
    "tenant_id",
    "workflow_id",
}


def activity_payload_preview(value: Any, *, depth: int = 0) -> Any:
    """Return a small, readable payload for the activity transcript."""

    if depth > 4:
        return None
    if isinstance(value, str):
        if not value.strip():
            return None
        return value[:12_000] if depth == 0 else value[:2_000]
    if isinstance(value, int | float | bool):
        return value
    if isinstance(value, list):
        items = [
            preview
            for item in value[:6]
            if (preview := activity_payload_preview(item, depth=depth + 1)) is not None
        ]
        return items or None
    if not isinstance(value, dict):
        return None

    result: dict[str, Any] = {}
    for key, raw in value.items():
        normalized_key = str(key)
        if normalized_key in _ACTIVITY_PAYLOAD_DROP_KEYS:
            continue
        if normalized_key.endswith("_id") or normalized_key.endswith("_ids"):
            continue
        if normalized_key.startswith("_"):
            continue
        preview = activity_payload_preview(raw, depth=depth + 1)
        if preview is not None:
            result[normalized_key] = preview
        if len(result) >= 16:
            break
    return result or None


def agent_task_document_output_ready(event_type: str, data: dict[str, Any]) -> bool:
    """Detect a completed document write (delivered file or checkpoint).

    Used only to pick a sensible fallback final_text when the loop ends
    without closing prose — never to terminate the loop early.
    """

    if event_type != "tool_result":
        return False
    result = data.get("result")
    if not isinstance(result, dict):
        return False
    if result.get("render_hint") == "artifact_materialized":
        asset = result.get("asset")
        return (
            isinstance(asset, dict)
            and asset.get("asset_kind") == AssetKind.FILE.value
            and bool(asset.get("asset_id"))
        )
    if result.get("render_hint") != "document_workspace_command":
        return False
    command = result.get("command")
    if not isinstance(command, dict):
        return False
    if command.get("open_workspace") != AssetKind.DOCUMENT_WORKSPACE.value:
        return False
    if command.get("action") != "checkpoint":
        return False
    workspace = result.get("workspace")
    if not isinstance(workspace, dict):
        return False
    text = workspace.get("materialized_text")
    return isinstance(text, str) and bool(text.strip())


def _agent_tool_progress_label(event_type: str, tool_name: str, data: dict[str, Any]) -> str:
    action = _tool_action(data)
    target = _humanize_identifier(action) if action else _agent_tool_display_name(tool_name)
    if event_type in {"tool_start", "tool_call"}:
        return target
    if event_type == "tool_result":
        return f"Finished {target[0].lower()}{target[1:]}" if target else "Finished step"
    return target or "Working"


def _agent_tool_display_name(tool_name: str) -> str:
    labels = {
        "build_workspace_asset": "Updating workspace",
        "control_document_workspace": "Editing document",
        "control_workflow_automation": "Updating pipeline",
        "query_workflow_automation": "Inspecting pipeline",
        "query_project_documents": "Reading documents",
    }
    return labels.get(tool_name, f"Using {_humanize_identifier(tool_name)}")


def _tool_action(data: dict[str, Any]) -> str | None:
    tool_input = data.get("input")
    if isinstance(tool_input, dict):
        action = tool_input.get("action")
        if isinstance(action, str):
            return action
        payload = tool_input.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("action"), str):
            return str(payload["action"])
    result = data.get("result")
    if isinstance(result, dict):
        action = result.get("action")
        if isinstance(action, str):
            return action
        command = result.get("command")
        if isinstance(command, dict) and isinstance(command.get("action"), str):
            return str(command["action"])
    return None


def _compact_json_text(value: Any, *, limit: int) -> str:
    try:
        text = json.dumps(json_safe(value), sort_keys=True)
    except TypeError:
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "... [truncated]"


def _summarize_structured_payload(payload: dict[str, Any], *, prefix: str) -> str:
    parts: list[str] = []
    for key in (
        "display_name",
        "name",
        "title",
        "status",
        "render_hint",
        "format",
        "page_count",
        "row_count",
        "replacements_count",
        "output_count",
    ):
        value = payload.get(key)
        if isinstance(value, str | int | float | bool):
            parts.append(f"{_humanize_identifier(key)}: {value}")
    for nested_key in ("workspace", "asset", "document", "table"):
        nested = payload.get(nested_key)
        if not isinstance(nested, dict):
            continue
        nested_name = nested.get("name") or nested.get("title") or nested.get("display_name")
        if isinstance(nested_name, str) and nested_name:
            parts.append(f"{_humanize_identifier(nested_key)}: {nested_name}")
    if parts:
        return f"{prefix}: {'; '.join(parts[:6])}."
    compact = _compact_json_text(payload, limit=800)
    return f"{prefix}: {compact}" if compact != "{}" else f"{prefix}."


def _result_prefix(result: dict[str, Any]) -> str:
    render_hint = result.get("render_hint")
    if isinstance(render_hint, str):
        return _humanize_identifier(render_hint)
    if "workspace" in result:
        return "Workspace updated"
    if "row_count" in result or "rows" in result:
        return "Table output"
    return "Tool result"


def _humanize_identifier(value: Any) -> str:
    text = str(value).strip()
    if not text:
        return "action"
    return text.replace("_", " ").replace("-", " ")


__all__ = [
    "activity_payload_preview",
    "agent_event_label",
    "agent_task_document_output_ready",
    "collect_agent_loop_events",
    "emit_agent_event_progress",
    "extract_agent_result_preview",
    "extract_code_snippet",
    "summarize_agent_tool_input",
    "summarize_agent_tool_result",
]
