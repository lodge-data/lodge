"""Compact graph summaries for the automation builder agent tool."""

from __future__ import annotations

from typing import Any


def summarize_graph_nodes(
    graph_nodes: list[dict[str, Any]],
    node_dependencies: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    dependencies = node_dependencies or {}
    return [
        {
            "node_key": str(node.get("node_key") or ""),
            "node_type": str(node.get("node_type") or ""),
            "display_name": str(node.get("display_name") or node.get("node_key") or ""),
            "upstream_node_keys": _unique_strings(
                [
                    *dependencies.get(str(node.get("node_key") or ""), []),
                    *_string_list(node.get("upstream_node_keys")),
                ]
            ),
            "declared_inputs": _declared_assets(node.get("declared_inputs")),
            "declared_output": _declared_asset(node.get("declared_output")),
            "latest_run": _latest_run(node.get("last_run")),
        }
        for node in graph_nodes
    ]


def _declared_assets(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [
        asset
        for item in value
        if (asset := _declared_asset(item)) is not None
    ]


def _declared_asset(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    return {
        "asset_kind": value.get("asset_kind"),
        "asset_id": str(value["asset_id"]) if value.get("asset_id") else None,
        "display_name": value.get("display_name"),
        "role": value.get("role"),
    }


def _latest_run(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    return {
        "status": value.get("status"),
        "started_at": value.get("started_at"),
        "finished_at": value.get("finished_at"),
        "output_assets": _output_assets(value.get("output_assets")),
    }


def _output_assets(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    assets: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        assets.append(
            {
                "asset_kind": item.get("asset_kind"),
                "asset_id": str(item["asset_id"]) if item.get("asset_id") else None,
                "display_name": item.get("display_name") or item.get("name"),
                "role": item.get("role"),
            }
        )
    return assets


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _unique_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out
