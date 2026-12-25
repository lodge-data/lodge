"""Output-asset lookup contract for managed-pipeline run nodes."""

from __future__ import annotations

from typing import Any

from backend.models.pipelines import ManagedPipelineRunNode


def output_assets(
    run_nodes: dict[str, ManagedPipelineRunNode],
    upstream_node_key: str,
    *,
    asset_kind: str,
    role: str | None = None,
) -> list[dict[str, Any]]:
    upstream = run_nodes.get(upstream_node_key)
    if upstream is None:
        return []
    assets: list[dict[str, Any]] = []
    for asset in upstream.output_assets or []:
        if not isinstance(asset, dict):
            continue
        if asset.get("asset_kind") != asset_kind:
            continue
        if role and asset.get("role") != role:
            continue
        if asset.get("asset_id"):
            assets.append(asset)
    return assets


def first_output_asset(
    run_nodes: dict[str, ManagedPipelineRunNode],
    upstream_node_key: str,
    *,
    asset_kind: str,
    role: str | None = None,
) -> dict[str, Any] | None:
    assets = output_assets(
        run_nodes,
        upstream_node_key,
        asset_kind=asset_kind,
        role=role,
    )
    return assets[0] if assets else None


def upstream_connector_id(
    run_nodes: dict[str, ManagedPipelineRunNode],
    upstream_node_key: str,
) -> str | None:
    upstream = run_nodes.get(upstream_node_key)
    if upstream is None:
        return None
    for asset in upstream.output_assets or []:
        if not isinstance(asset, dict):
            continue
        if asset.get("asset_kind") != "ingestion_job":
            continue
        connector_id = asset.get("connector_id")
        if isinstance(connector_id, str) and connector_id.strip():
            return connector_id.strip()
    return None
