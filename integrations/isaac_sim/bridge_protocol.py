"""Wire-level validation for the external task bridge."""

from __future__ import annotations

import ipaddress
import os
import uuid
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = "lodge.external-task.v1"
WORLD_SNAPSHOT_INPUT_NAME = "world_snapshot.json"
WORLD_SNAPSHOT_CONTENT_TYPE = "application/vnd.lodge.spatial-world-snapshot+json"
WORLD_ASSETS_INPUT_NAME = "world_assets.tar"
WORLD_ASSETS_CONTENT_TYPE = "application/vnd.lodge.spatial-world-assets+tar"


def validate_bind_host(host: str) -> str:
    """Keep the plaintext reference server behind a local TLS boundary."""

    if host == "localhost":
        return host
    try:
        if ipaddress.ip_address(host).is_loopback:
            return host
    except ValueError:
        pass
    raise ValueError("Isaac bridge must bind to a loopback address behind TLS")


def executable_path(path: Path) -> Path:
    """Make a launcher absolute without dereferencing its virtualenv symlink."""

    return Path(os.path.abspath(path))


def apply_event(task: Any, event: dict[str, Any], *, max_observations: int) -> None:
    kind = event.get("kind")
    if kind == "progress":
        task.status = "running"
        task.stage = str(event.get("stage") or "running")[:64]
        task.detail = str(event.get("detail") or "External task running")[:1024]
    elif kind == "observation":
        observation = event.get("observation")
        if isinstance(observation, dict):
            if len(task.observations) >= max_observations:
                task.status = "failed"
                task.error = "External executor exceeded the observation limit"
            else:
                task.observations.append(observation)
    elif kind == "result":
        task.status = "succeeded"
        task.stage = "succeeded"
        task.detail = str(event.get("detail") or "External task completed")[:1024]
        task.result = dict(event.get("result") or {})
    elif kind == "error":
        task.status = "failed"
        task.stage = "failed"
        task.error = str(event.get("error") or "External task failed")[:4096]
    else:
        task.status = "failed"
        task.stage = "failed"
        task.error = "External executor emitted an unknown event kind"


def validate_request(request: dict[str, Any]) -> None:
    if request.get("protocol_version") != PROTOCOL_VERSION:
        raise ValueError("unsupported protocol_version")
    try:
        uuid.UUID(str(request["operation_run_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("operation_run_id must be a UUID") from exc
    task_type = request.get("task_type")
    if not isinstance(task_type, str) or not task_type or len(task_type) > 128:
        raise ValueError("task_type must be a non-empty string")
    snapshot = request.get("world_snapshot")
    if not isinstance(snapshot, dict):
        raise ValueError("world_snapshot must be an object")
    try:
        uuid.UUID(str(snapshot["id"]))
        uuid.UUID(str(snapshot["site_model_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("world_snapshot requires UUID id and site_model_id values") from exc
    content_hash = snapshot.get("content_hash")
    if (
        not isinstance(content_hash, str)
        or len(content_hash) != 64
        or any(character not in "0123456789abcdef" for character in content_hash)
    ):
        raise ValueError("world_snapshot content_hash must be a lowercase SHA-256 value")
    if not isinstance(snapshot.get("captured_at"), str) or not snapshot["captured_at"]:
        raise ValueError("world_snapshot captured_at must be a non-empty string")
    inputs = request.get("input_artifacts")
    if not isinstance(inputs, list):
        raise ValueError("input_artifacts must include the frozen world snapshot")
    snapshot_inputs = [
        item
        for item in inputs
        if isinstance(item, dict) and item.get("source_kind") == "spatial_world_snapshot"
    ]
    if len(snapshot_inputs) != 1:
        raise ValueError("input_artifacts must contain exactly one frozen world snapshot")
    snapshot_input = snapshot_inputs[0]
    if (
        snapshot_input.get("name") != WORLD_SNAPSHOT_INPUT_NAME
        or snapshot_input.get("path") != f"inputs/{WORLD_SNAPSHOT_INPUT_NAME}"
        or snapshot_input.get("filename") != WORLD_SNAPSHOT_INPUT_NAME
        or snapshot_input.get("content_type") != WORLD_SNAPSHOT_CONTENT_TYPE
        or snapshot_input.get("source_id") != snapshot["id"]
        or snapshot_input.get("sha256") != content_hash
    ):
        raise ValueError("frozen world snapshot declaration does not match task provenance")
    asset_inputs = [
        item
        for item in inputs
        if isinstance(item, dict) and item.get("source_kind") == "spatial_world_assets"
    ]
    if len(asset_inputs) != 1:
        raise ValueError("input_artifacts must contain exactly one frozen world asset bundle")
    asset_input = asset_inputs[0]
    if (
        asset_input.get("name") != WORLD_ASSETS_INPUT_NAME
        or asset_input.get("path") != f"inputs/{WORLD_ASSETS_INPUT_NAME}"
        or asset_input.get("filename") != WORLD_ASSETS_INPUT_NAME
        or asset_input.get("content_type") != WORLD_ASSETS_CONTENT_TYPE
        or asset_input.get("source_id") != snapshot["id"]
    ):
        raise ValueError("frozen world asset declaration does not match task provenance")
    roles = request.get("roles")
    if not isinstance(roles, dict) or not roles:
        raise ValueError("roles must be a non-empty object")
    for role_name, entities in roles.items():
        if not isinstance(role_name, str) or not role_name or len(role_name) > 64:
            raise ValueError("role names must be non-empty strings")
        if not isinstance(entities, list) or not entities:
            raise ValueError("each role must contain at least one entity")
        for entity in entities:
            if not isinstance(entity, dict):
                raise ValueError("role entity bindings must be objects")
            try:
                uuid.UUID(str(entity["entity_id"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("role entities require UUID entity_id values") from exc
    root_frame = request.get("root_frame")
    if not isinstance(root_frame, dict):
        raise ValueError("root_frame must be an object")
    try:
        uuid.UUID(str(root_frame["entity_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("root_frame requires a UUID entity_id") from exc


__all__ = [
    "PROTOCOL_VERSION",
    "WORLD_ASSETS_CONTENT_TYPE",
    "WORLD_ASSETS_INPUT_NAME",
    "WORLD_SNAPSHOT_CONTENT_TYPE",
    "WORLD_SNAPSHOT_INPUT_NAME",
    "apply_event",
    "executable_path",
    "validate_bind_host",
    "validate_request",
]
