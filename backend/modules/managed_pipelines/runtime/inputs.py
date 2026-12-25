"""Runtime transform input contract for managed-pipeline nodes."""

from __future__ import annotations

import re
import uuid
from typing import Any, Optional

from backend.models.pipelines import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.assets import (
    first_output_asset,
    output_assets,
    upstream_connector_id,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.typed_io import PRIMITIVE_ASSET_BUNDLE

# Recorded on a run's input fingerprints: its function nodes read every
# document of the upstream connector instead of the latest sync's changes.
REPROCESS_ALL_DOCUMENTS_KEY = "reprocess_all_documents"


def managed_pipeline_materialization_context(
    *,
    project: Project,
    definition_node: ExecutionNode,
    run_node: ManagedPipelineRunNode,
    actor_id: Optional[uuid.UUID],
) -> dict[str, Any]:
    context: dict[str, Any] = {
        "producer_kind": "managed_pipeline",
        "producer_id": str(run_node.run_id),
        "managed_pipeline_run_id": str(run_node.run_id),
        "managed_pipeline_run_node_id": str(run_node.id),
        "managed_pipeline_definition_id": str(run_node.definition_id),
        "managed_pipeline_node_key": definition_node.node_key,
        "managed_pipeline_node_type": definition_node.node_type,
        "project_id": str(project.id),
    }
    if run_node.node_id is not None:
        context["managed_pipeline_node_id"] = str(run_node.node_id)
    if actor_id is not None:
        context["trigger_actor_id"] = str(actor_id)
    return context


def runtime_transform_inputs(
    definition_node: ExecutionNode,
    transform: Transform,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    all_connector_documents: bool = False,
) -> list[dict[str, Any]] | None:
    config = definition_node.config or {}
    original_inputs = [dict(entry) for entry in (transform.inputs or []) if isinstance(entry, dict)]
    bindings = runtime_transform_input_bindings(config, original_inputs)
    if config.get("input_bindings") is None:
        bindings = match_runtime_bindings_by_static_input_ids(
            bindings,
            original_inputs,
            run_nodes,
        )
    if not bindings:
        return None

    runtime_inputs: list[dict[str, Any]] = []
    bound_names: set[str] = set()
    consumed_indexes: set[int] = set()

    for binding in bindings:
        upstream_key = str(binding["upstream_node_key"])
        slot_index = binding.get("_slot_index")
        slot = (
            original_inputs[slot_index]
            if isinstance(slot_index, int) and slot_index < len(original_inputs)
            else {}
        )
        role = binding.get("role")
        asset_kind = str(binding.get("asset_kind") or slot.get("kind") or PRIMITIVE_ASSET_BUNDLE)
        if asset_kind == PRIMITIVE_ASSET_BUNDLE:
            asset_kind = infer_runtime_asset_kind(
                run_nodes,
                upstream_key,
                role=str(role) if isinstance(role, str) and role.strip() else None,
            )
        if asset_kind == AssetKind.DOCUMENT.value:
            entry = runtime_document_input(
                run_nodes,
                upstream_key,
                slot=slot,
                binding=binding,
                role=str(role) if isinstance(role, str) and role.strip() else None,
                all_connector_documents=all_connector_documents,
            )
            input_name = entry.get("name")
            if isinstance(input_name, str) and input_name.strip():
                bound_names.add(input_name.strip())
            if isinstance(slot_index, int):
                consumed_indexes.add(slot_index)
            runtime_inputs.append(entry)
            continue

        asset = first_output_asset(
            run_nodes,
            upstream_key,
            asset_kind=asset_kind,
            role=str(role) if isinstance(role, str) and role.strip() else None,
        )
        if asset is None:
            raise ManagedPipelineValidationError(
                f"upstream node {upstream_key!r} did not produce a usable {asset_kind} asset"
            )
        asset_entry: dict[str, Any] = {
            "kind": asset_kind,
            "id": str(asset["asset_id"]),
        }
        input_name = binding.get("input_name")
        if isinstance(input_name, str) and input_name.strip():
            asset_entry["name"] = input_name.strip()
            bound_names.add(input_name.strip())
        if isinstance(slot_index, int):
            consumed_indexes.add(slot_index)
            slot = original_inputs[slot_index] if slot_index < len(original_inputs) else {}
            slot_name = slot.get("name")
            if "name" not in asset_entry and isinstance(slot_name, str) and slot_name.strip():
                asset_entry["name"] = slot_name.strip()
                bound_names.add(slot_name.strip())
        if "name" not in asset_entry:
            fallback_name = binding.get("input_name")
            if isinstance(fallback_name, str) and fallback_name.strip():
                asset_entry["name"] = fallback_name.strip()
                bound_names.add(fallback_name.strip())
        runtime_inputs.append(asset_entry)

    for index, entry in enumerate(original_inputs):
        if index in consumed_indexes:
            continue
        entry_name = entry.get("name")
        if isinstance(entry_name, str) and entry_name in bound_names:
            continue
        runtime_inputs.append(entry)

    return runtime_inputs


def runtime_document_input(
    run_nodes: dict[str, ManagedPipelineRunNode],
    upstream_key: str,
    *,
    slot: dict[str, Any],
    binding: dict[str, Any],
    role: str | None,
    all_connector_documents: bool = False,
) -> dict[str, Any]:
    documents = output_assets(
        run_nodes,
        upstream_key,
        asset_kind=AssetKind.DOCUMENT.value,
        role=role,
    )
    document_ids = [str(asset["asset_id"]) for asset in documents if asset.get("asset_id")]
    if all_connector_documents and upstream_connector_id(run_nodes, upstream_key):
        document_ids = []
    if not document_ids:
        connector_id = upstream_connector_id(run_nodes, upstream_key)
        if connector_id is None:
            raise ManagedPipelineValidationError(
                f"upstream node {upstream_key!r} did not produce usable document assets"
            )
    else:
        connector_id = None

    entry = dict(slot)
    entry["kind"] = AssetKind.DOCUMENT.value
    input_name = binding.get("input_name") or slot.get("name")
    if isinstance(input_name, str) and input_name.strip():
        entry["name"] = input_name.strip()
    elif "name" not in entry:
        entry["name"] = "documents"

    where = document_query_where(slot)
    if document_ids:
        where["ids"] = document_ids
    elif connector_id:
        where["connector_id"] = connector_id
    entry["mode"] = "query"
    entry["where"] = where
    entry.pop("id", None)
    entry.pop("query", None)
    return entry


def document_query_where(slot: dict[str, Any]) -> dict[str, Any]:
    raw_where = slot.get("where")
    if isinstance(raw_where, dict):
        return dict(raw_where)
    raw_query = slot.get("query")
    if isinstance(raw_query, dict):
        return dict(raw_query)
    return {}


def runtime_transform_input_bindings(
    config: dict[str, Any],
    original_inputs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    raw_bindings = config.get("input_bindings")
    if raw_bindings is not None:
        if not isinstance(raw_bindings, list):
            raise ManagedPipelineValidationError("input_bindings must be a list")
        bindings: list[dict[str, Any]] = []
        for index, raw_binding in enumerate(raw_bindings):
            if not isinstance(raw_binding, dict):
                raise ManagedPipelineValidationError("input_bindings entries must be objects")
            upstream_key = raw_binding.get("upstream_node_key")
            if not isinstance(upstream_key, str) or not upstream_key.strip():
                continue
            binding = {key: value for key, value in raw_binding.items() if key != "_slot_index"}
            binding["upstream_node_key"] = upstream_key.strip()
            slot_index = input_slot_index(
                original_inputs,
                input_name=binding.get("input_name"),
                fallback_index=index,
                asset_kind=binding.get("asset_kind"),
            )
            if slot_index is not None:
                binding["_slot_index"] = slot_index
            if "asset_kind" not in binding or binding.get("asset_kind") == PRIMITIVE_ASSET_BUNDLE:
                slot_index = binding.get("_slot_index")
                if isinstance(slot_index, int) and slot_index < len(original_inputs):
                    binding["asset_kind"] = original_inputs[slot_index].get(
                        "kind",
                        PRIMITIVE_ASSET_BUNDLE,
                    )
                else:
                    binding["asset_kind"] = PRIMITIVE_ASSET_BUNDLE
            if "input_name" not in binding or not str(binding.get("input_name") or "").strip():
                slot_index = binding.get("_slot_index")
                slot_name = (
                    original_inputs[slot_index].get("name")
                    if isinstance(slot_index, int) and slot_index < len(original_inputs)
                    else None
                )
                binding["input_name"] = (
                    slot_name
                    if isinstance(slot_name, str) and slot_name.strip()
                    else runtime_input_name(upstream_key.strip(), index)
                )
            bindings.append(binding)
        return bindings

    upstream_keys = coerce_runtime_upstream_keys(config)
    if not upstream_keys:
        return []
    runtime_slots = [
        index
        for index, entry in enumerate(original_inputs)
        if entry.get("kind") in {AssetKind.DATATABLE.value, AssetKind.DOCUMENT.value}
    ]
    bindings = []
    for index, upstream_key in enumerate(upstream_keys):
        runtime_binding: dict[str, Any] = {
            "upstream_node_key": upstream_key,
            "asset_kind": PRIMITIVE_ASSET_BUNDLE,
            "input_name": runtime_input_name(upstream_key, index),
        }
        if index < len(runtime_slots):
            slot_index = runtime_slots[index]
            runtime_binding["_slot_index"] = slot_index
            runtime_binding["asset_kind"] = original_inputs[slot_index].get(
                "kind",
                PRIMITIVE_ASSET_BUNDLE,
            )
            slot_name = original_inputs[slot_index].get("name")
            if isinstance(slot_name, str) and slot_name.strip():
                runtime_binding["input_name"] = slot_name.strip()
        bindings.append(runtime_binding)
    return bindings


def match_runtime_bindings_by_static_input_ids(
    bindings: list[dict[str, Any]],
    original_inputs: list[dict[str, Any]],
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[dict[str, Any]]:
    """Match implicit runtime bindings by upstream asset id before order."""
    slots_by_asset: dict[tuple[str, str], int] = {}
    for index, entry in enumerate(original_inputs):
        kind = entry.get("kind")
        asset_id = entry.get("id")
        if isinstance(kind, str) and isinstance(asset_id, str) and asset_id.strip():
            slots_by_asset[(kind, asset_id.strip())] = index
    if not slots_by_asset:
        return bindings

    matched_slots: set[int] = set()
    next_bindings: list[dict[str, Any]] = []
    for binding in bindings:
        next_binding = dict(binding)
        upstream_key = str(next_binding.get("upstream_node_key") or "")
        if upstream_key:
            role = next_binding.get("role")
            role_filter = str(role).strip() if isinstance(role, str) and role.strip() else None
            for asset_kind in (AssetKind.DATATABLE.value, AssetKind.DOCUMENT.value):
                matched_this_binding = False
                for asset in output_assets(
                    run_nodes,
                    upstream_key,
                    asset_kind=asset_kind,
                    role=role_filter,
                ):
                    asset_id = str(asset.get("asset_id") or "")
                    slot_index = slots_by_asset.get((asset_kind, asset_id))
                    if slot_index is None or slot_index in matched_slots:
                        continue
                    slot = original_inputs[slot_index]
                    next_binding["_slot_index"] = slot_index
                    next_binding["asset_kind"] = slot.get("kind", asset_kind)
                    slot_name = slot.get("name")
                    if isinstance(slot_name, str) and slot_name.strip():
                        next_binding["input_name"] = slot_name.strip()
                    matched_slots.add(slot_index)
                    matched_this_binding = True
                    break
                if matched_this_binding:
                    break
        next_bindings.append(next_binding)
    return next_bindings


def infer_runtime_asset_kind(
    run_nodes: dict[str, ManagedPipelineRunNode],
    upstream_node_key: str,
    *,
    role: str | None = None,
) -> str:
    if first_output_asset(
        run_nodes,
        upstream_node_key,
        asset_kind=AssetKind.DATATABLE.value,
        role=role,
    ):
        return AssetKind.DATATABLE.value
    if output_assets(
        run_nodes,
        upstream_node_key,
        asset_kind=AssetKind.DOCUMENT.value,
        role=role,
    ):
        return AssetKind.DOCUMENT.value
    return AssetKind.DATATABLE.value


def runtime_input_name(upstream_node_key: str, index: int) -> str:
    candidate = re.sub(r"[^A-Za-z0-9_]+", "_", upstream_node_key).strip("_").lower()
    if not candidate:
        candidate = f"input_{index + 1}"
    if not candidate[0].isalpha():
        candidate = f"input_{candidate}"
    return candidate[:64]


def input_slot_index(
    original_inputs: list[dict[str, Any]],
    *,
    input_name: Any,
    fallback_index: int,
    asset_kind: Any = None,
) -> int | None:
    desired_kind = str(asset_kind) if isinstance(asset_kind, str) and asset_kind else None
    if desired_kind == PRIMITIVE_ASSET_BUNDLE:
        desired_kind = None
    if isinstance(input_name, str) and input_name.strip():
        for index, entry in enumerate(original_inputs):
            if (desired_kind is None or entry.get("kind") == desired_kind) and entry.get(
                "name"
            ) == input_name.strip():
                return index
    eligible_slots = [
        index
        for index, entry in enumerate(original_inputs)
        if desired_kind is None
        or entry.get("kind") == desired_kind
        or (
            desired_kind == AssetKind.DATATABLE.value
            and entry.get("kind") not in {AssetKind.DATATABLE.value, AssetKind.DOCUMENT.value}
        )
    ]
    return eligible_slots[fallback_index] if fallback_index < len(eligible_slots) else None


def coerce_runtime_upstream_keys(config: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    raw_single = config.get("upstream_node_key")
    if isinstance(raw_single, str) and raw_single.strip():
        keys.append(raw_single.strip())
    raw_many = config.get("upstream_node_keys")
    if raw_many is not None:
        if not isinstance(raw_many, list):
            raise ManagedPipelineValidationError("upstream_node_keys must be a list")
        for item in raw_many:
            if not isinstance(item, str) or not item.strip():
                raise ManagedPipelineValidationError(
                    "upstream_node_keys entries must be non-empty strings"
                )
            if item.strip() not in keys:
                keys.append(item.strip())
    return keys
