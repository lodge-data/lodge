"""Read the exact jobs an MCP client chose to show in its progress view."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.api.mcp.annotations import READ_ONLY_ANNOTATIONS
from backend.api.mcp.tools import ToolArgumentError, call_tool, visible_to

TOOL_NAME = "watch_lodge_work"
RESOURCE_URI = "ui://lodge/work-progress.html"
MAX_ITEMS = 20
_ROUTES = {
    "import": ("/api/jobs/{job_id}", "job_id"),
    "pipeline": ("/api/admin/pipelines/runs/{run_id}", "run_id"),
    "mapping": ("/api/ontology/tabular/materialization-runs/{run_id}", "run_id"),
    "resolution": ("/api/admin/entity-resolution-runs/{run_id}", "run_id"),
}
RESOURCE: dict[str, str] = {
    "uri": RESOURCE_URI,
    "name": "work-progress",
    "title": "Live Lodge work progress",
    "mimeType": "text/html;profile=mcp-app",
}


@lru_cache(maxsize=1)
def resource() -> dict[str, Any]:
    html = (Path(__file__).parent / "ui" / "work-progress.html").read_text(encoding="utf-8")
    return {"contents": [{"uri": RESOURCE_URI, "mimeType": RESOURCE["mimeType"], "text": html}]}


TOOL_DEFINITION: dict[str, Any] = {
    "name": TOOL_NAME,
    "title": "Show live Lodge progress",
    "description": (
        "Show live status for the specific import, pipeline, mapping, and resolution runs "
        "you started for this project. Pass their exact IDs and short human names. "
        "This view keeps updating in compatible clients; it does not continue your work "
        "or establish that the finished app is ready. Inspect results and continue the task."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "project_id": {"type": "string", "format": "uuid"},
            "items": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_ITEMS,
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": list(_ROUTES)},
                        "id": {"type": "string", "format": "uuid"},
                        "label": {"type": "string", "minLength": 1, "maxLength": 200},
                        "branch_id": {"type": "string", "format": "uuid"},
                    },
                    "required": ["kind", "id", "label"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["project_id", "items"],
        "additionalProperties": False,
    },
    "annotations": READ_ONLY_ANNOTATIONS,
    "_meta": {
        "ui": {"resourceUri": RESOURCE_URI},
        "ui/resourceUri": RESOURCE_URI,
    },
}


def _inputs(arguments: Any) -> tuple[str, list[dict[str, str]]]:
    if not isinstance(arguments, dict) or set(arguments) != {"project_id", "items"}:
        raise ToolArgumentError("project_id and items are required")
    try:
        project_id = str(uuid.UUID(str(arguments["project_id"])))
    except ValueError:
        raise ToolArgumentError("project_id must be a UUID") from None
    items = arguments["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ToolArgumentError(f"items must contain between 1 and {MAX_ITEMS} work items")
    cleaned = []
    seen = set()
    for item in items:
        if (
            not isinstance(item, dict)
            or not {"kind", "id", "label"} <= set(item)
            or set(item) - {"kind", "id", "label", "branch_id"}
        ):
            raise ToolArgumentError("each item needs kind, id, and label")
        kind, label = item["kind"], item["label"]
        if not isinstance(kind, str) or kind not in _ROUTES:
            raise ToolArgumentError("unknown work kind")
        if not isinstance(label, str) or not label.strip() or len(label) > 200:
            raise ToolArgumentError("each label must contain 1 to 200 characters")
        try:
            work_id = str(uuid.UUID(str(item["id"])))
        except ValueError:
            raise ToolArgumentError("each work id must be a UUID") from None
        key = (kind, work_id)
        if key in seen:
            raise ToolArgumentError("the same work item cannot be listed twice")
        seen.add(key)
        cleaned_item = {"kind": kind, "id": work_id, "label": label.strip()}
        if "branch_id" in item:
            try:
                cleaned_item["branch_id"] = str(uuid.UUID(str(item["branch_id"])))
            except ValueError:
                raise ToolArgumentError("branch_id must be a UUID") from None
        cleaned.append(cleaned_item)
    return project_id, cleaned


def _positive_count(payload: dict[str, Any], key: str) -> bool:
    value = payload.get(key)
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _summary(item: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
    status = payload.get("status")
    if not isinstance(status, str):
        status = "unknown"
    if status in {"complete", "completed", "succeeded"}:
        state, message = "done", "Finished"
        if item["kind"] == "import" and _positive_count(payload, "failed_files"):
            state, message = "attention", "Finished with some files needing review"
        elif item["kind"] == "mapping" and _positive_count(payload, "failed_row_count"):
            state, message = "attention", "Some records need attention"
        elif item["kind"] == "mapping" and _positive_count(payload, "unresolved_target_count"):
            state, message = "attention", "Some links need attention"
    elif status in {"failed", "blocked", "cancelled", "completed_with_errors"}:
        state, message = "attention", "Needs attention"
    elif status == "stalled":
        state, message = "attention", "Taking longer than expected"
    elif status == "awaiting_approval":
        state, message = "attention", "Waiting for approval"
    elif status in {"pending", "queued"}:
        state, message = "waiting", "Waiting to start"
    elif status in {"running", "cancelling"}:
        state, message = "working", "In progress" if status == "running" else "Waiting"
    else:
        state, message = "unknown", "Status unavailable"
    details = payload.get("result_details")
    if (
        status in {"pending", "queued"}
        and isinstance(details, dict)
        and details.get("phase_label") == "Waiting for capacity"
    ):
        state, message = "waiting", "Waiting for available capacity"
    elif (
        status in {"pending", "queued"}
        and isinstance(details, dict)
        and details.get("phase_label") == "Waiting for usage"
    ):
        state, message = "attention", "Usage limit needs attention"
    health = payload.get("health")
    if status in {"pending", "queued", "running", "stalled"} and isinstance(health, dict):
        if health.get("stalled") is True:
            state, message = "attention", "Taking longer than expected"
    counts = None
    if item["kind"] == "mapping":
        done, total = payload.get("rows_processed"), payload.get("rows_total")
        if isinstance(done, int) and isinstance(total, int) and total > 0:
            counts = {"done": done, "total": total}
    return {**item, "state": state, "message": message, "counts": counts}


async def _read_one(call: Any, project_id: str, item: dict[str, str]) -> tuple[dict, Any]:
    path, argument = _ROUTES[item["kind"]]
    tool = next((t for t in call.tools.values() if t.method == "GET" and t.path == path), None)
    unavailable = {**item, "state": "unknown", "message": "Status unavailable", "counts": None}
    if tool is None or not visible_to(tool, call.granted_scopes):
        return unavailable, {"error": "This connection cannot read the work's status."}
    tool_arguments = {argument: item["id"]}
    if item.get("branch_id"):
        if not tool.project_scoped:
            return unavailable, {"error": "This work cannot be read on a project branch."}
        tool_arguments["lodge_branch_id"] = item["branch_id"]
    result = await call_tool(tool, tool_arguments, call.request, call.authorization)
    if result.get("isError"):
        return unavailable, result
    try:
        content = result["content"][0]
        payload = json.loads(content["text"])
        if (
            not isinstance(payload, dict)
            or str(uuid.UUID(str(payload["project_id"]))) != project_id
        ):
            return unavailable, {"error": "Work is not visible in this project."}
    except (KeyError, TypeError, ValueError, IndexError):
        return unavailable, {"error": "Lodge could not read this work's status."}
    return _summary(item, payload), payload


async def watch(call: Any, arguments: Any) -> dict[str, Any]:
    project_id, items = _inputs(arguments)
    results = []
    for offset in range(0, len(items), 4):
        results.extend(
            await asyncio.gather(
                *(_read_one(call, project_id, item) for item in items[offset : offset + 4])
            )
        )
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {
                        "project_id": project_id,
                        "results": [full for _summary_item, full in results],
                    },
                    ensure_ascii=False,
                ),
            }
        ],
        "structuredContent": {
            "project_id": project_id,
            "items": [summary for summary, _full in results],
            "updated_at": datetime.now(UTC).isoformat(),
        },
        "isError": False,
    }
