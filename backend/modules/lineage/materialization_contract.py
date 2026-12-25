"""Canonical materialization event payload contract.

Domain events are the trigger plane for downstream sweeps, while
``asset_materializations`` are the freshness/provenance stream. Both
need the same producer/target/mode vocabulary so a pipeline, manual
button, connector, transform, or workspace promotion can be audited
without knowing which feature emitted it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from backend.modules.asset_locators import validate_asset_locator
from backend.modules.assets.types import AssetKind

MATERIALIZATION_EVENT_SCHEMA = "lodge.materialization.event.v1"
MATERIALIZATION_CONTEXT_KEY = "materialization_context"

_CONTEXT_KEYS = frozenset(
    {
        "producer_kind",
        "producer_id",
        "managed_pipeline_run_id",
        "managed_pipeline_run_node_id",
        "managed_pipeline_definition_id",
        "managed_pipeline_node_id",
        "managed_pipeline_node_key",
        "managed_pipeline_node_type",
        "project_id",
        "trigger_actor_id",
        "model_id",
        "model_version_id",
        "model_run_id",
        "input_transaction_id",
    }
)


def normalize_materialization_context(
    context: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Return a bounded copy of known materialization context fields."""

    if not context:
        return {}
    normalized: dict[str, Any] = {}
    for key in sorted(_CONTEXT_KEYS):
        if key not in context:
            continue
        value = context[key]
        if isinstance(value, uuid.UUID):
            normalized[key] = str(value)
        elif value is None:
            continue
        else:
            normalized[key] = str(value)
    return normalized


def build_materialization_event_payload(
    *,
    base: Mapping[str, Any] | None = None,
    producer_kind: str,
    materialization_role: str,
    target_asset_kind: AssetKind,
    target_asset_id: uuid.UUID,
    producer_id: uuid.UUID | str | None = None,
    target_mode: str | None = None,
    transaction_id: uuid.UUID | str | None = None,
    workspace_version_id: uuid.UUID | str | None = None,
    materialization_id: uuid.UUID | str | None = None,
    source_asset_kind: AssetKind | None = None,
    source_asset_id: uuid.UUID | None = None,
    source_locator: Mapping[str, Any] | None = None,
    output_locator: Mapping[str, Any] | None = None,
    downstream_policy: str | None = None,
    materialization_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the shared payload used by materialization DomainEvents.

    ``base`` is preserved for surface-specific counts and labels. The
    canonical fields below are server-owned and overwrite any same-named
    keys in ``base`` so callers cannot accidentally fork the event
    contract while keeping historical metadata.
    """

    payload = dict(base or {})
    payload.update(
        {
            "materialization_event_schema": MATERIALIZATION_EVENT_SCHEMA,
            "producer_kind": _nonempty(producer_kind, "producer_kind"),
            "materialization_role": _nonempty(
                materialization_role,
                "materialization_role",
            ),
            "target_asset_kind": target_asset_kind.value,
            "target_asset_id": str(target_asset_id),
        }
    )
    if producer_id is not None:
        payload["producer_id"] = str(producer_id)
    if target_mode is not None:
        payload["target_mode"] = _nonempty(target_mode, "target_mode")
    if transaction_id is not None:
        payload["transaction_id"] = str(transaction_id)
    if workspace_version_id is not None:
        payload["workspace_version_id"] = str(workspace_version_id)
    if materialization_id is not None:
        payload["materialization_id"] = str(materialization_id)
    if source_asset_kind is not None:
        payload["source_asset_kind"] = source_asset_kind.value
    if source_asset_id is not None:
        payload["source_asset_id"] = str(source_asset_id)
    if source_asset_kind is not None:
        normalized_source_locator = validate_asset_locator(
            source_asset_kind,
            source_locator,
            role="source_locator",
        )
        if normalized_source_locator is not None:
            payload["source_locator"] = normalized_source_locator
    elif source_locator:
        payload["source_locator"] = dict(source_locator)

    normalized_output_locator = validate_asset_locator(
        target_asset_kind,
        output_locator,
        role="output_locator",
    )
    if normalized_output_locator is not None:
        payload["output_locator"] = normalized_output_locator
    if downstream_policy:
        payload["downstream_policy"] = downstream_policy

    normalized_context = normalize_materialization_context(materialization_context)
    if normalized_context:
        payload[MATERIALIZATION_CONTEXT_KEY] = normalized_context
        if "producer_id" not in payload and normalized_context.get("producer_id"):
            payload["producer_id"] = normalized_context["producer_id"]
    return payload


def _nonempty(value: str, field_name: str) -> str:
    text = str(value).strip()
    if not text:
        raise ValueError(f"{field_name} must be nonempty")
    return text


__all__ = [
    "MATERIALIZATION_CONTEXT_KEY",
    "MATERIALIZATION_EVENT_SCHEMA",
    "build_materialization_event_payload",
    "normalize_materialization_context",
]
