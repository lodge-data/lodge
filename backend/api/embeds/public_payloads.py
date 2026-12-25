"""Public embed payload helpers for embed-token routes."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session

from backend.core.registry import get_workspace_module_by_type
from backend.modules.assets.registry import model_for

# Defense-in-depth blocklist applied recursively to the
# embed-surfaced payload. A whitelist (built per source_type by
# ``_extract_embed_content``) is the primary defense — this is a
# second wall that catches any field of the right shape the
# whitelist accidentally lets through. Adding a key here is free;
# it's a name-collision check, not a payload structure choice.
_FORBIDDEN_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        # Tenancy / authorship correlators
        "project_id",
        "tenant_id",
        "published_by",
        "visibility",
        "created_by",
        "owner_id",
        "user_id",
        "author_id",
        "actor_id",
        # Source-row UUIDs: an embed visitor with these could
        # probe authenticated endpoints (/api/document-workspaces/{id},
        # authenticated asset routes once they obtain a session
        # through any other path. The whitelist already drops
        # them; this is the "what if we add a new adapter and
        # forget" fallback.
        "asset_id",
        "asset_version_id",
        "pinned_asset_version_id",
        "workspace_id",
        "document_workspace_id",
        "datatable_id",
        "network_workspace_id",
        "transform_id",
        "mapping_id",
        "source_id",
        "source_document_id",
        "source_document_version_id",
        "data_source_id",
        "branch_id",
        "commit_id",
        "head_commit_id",
        "snapshot_id",
    }
)


def sanitize_embed_payload(value: object) -> object:
    """Return a copy without tenancy/source-row-correlating keys."""
    if isinstance(value, dict):
        return {
            key: sanitize_embed_payload(child)
            for key, child in value.items()
            if key not in _FORBIDDEN_PAYLOAD_KEYS
        }
    if isinstance(value, list):
        return [sanitize_embed_payload(child) for child in value]
    return value


def opaque_graph_ids(extracted: dict) -> dict:
    """Replace record ids in a frozen graph with ids that mean nothing outside it.

    A snapshot embed is public. Its nodes and edges only need ids to connect to
    each other, so they get per-payload sequence ids instead of the record UUIDs
    an anonymous visitor could otherwise probe authenticated routes with.
    """
    nodes = extracted.get("nodes")
    edges = extracted.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return extracted
    node_ids: dict[object, str] = {}
    opaque_nodes = []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        opaque = f"n{index}"
        node_ids[node.get("id")] = opaque
        opaque_nodes.append({**node, "id": opaque})
    opaque_edges = []
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict):
            continue
        source = node_ids.get(edge.get("source"))
        target = node_ids.get(edge.get("target"))
        if source is None or target is None:
            continue
        opaque_edges.append({**edge, "id": f"e{index}", "source": source, "target": target})
    return {**extracted, "nodes": opaque_nodes, "edges": opaque_edges}


def extract_embed_content(source_type: str, payload: dict) -> Optional[dict]:
    """Return the registry-declared public embed projection."""
    module = get_workspace_module_by_type(source_type)
    if module is None or module.embed_content_extractor is None:
        return None
    return module.embed_content_extractor(payload)


def _interactive_shell(extracted: dict) -> dict:
    """An interactive token's renderer selector, without the frozen records.

    The live graph is served record by record through the public graph routes,
    which apply release rules to each read; the frozen snapshot is not part of
    an interactive embed and is never sent with one.
    """
    return {
        "source_kind": extracted.get("source_kind"),
        "nodes": [],
        "edges": [],
        "stats": None,
    }


def build_embed_payload(
    session: Session, asset_kind: str, asset_id: uuid.UUID, *, content_mode: str = "snapshot"
) -> dict:
    """Build the embed-safe payload for a given asset."""
    from backend.api.platform.branding_helpers import resolve_asset_tenant_branding
    from backend.modules.assets.registry import get_kind

    info = get_kind(asset_kind)
    model = model_for(asset_kind)
    asset = session.get(model, asset_id)
    if asset is None:
        raise LookupError(f"asset {asset_kind}:{asset_id} not found")
    label = getattr(asset, info.name_column, None)
    if not isinstance(label, str) or not label:
        label = str(asset_id)
    payload: dict = {"label": label}
    if asset_kind == "published_dataset":
        payload["description"] = getattr(asset, "description", None)
        payload["source_name_at_publish"] = getattr(asset, "source_name_at_publish", None)
        payload["citation_metadata"] = getattr(asset, "citation_metadata", None)
        source_type = getattr(asset, "source_type", None)
        payload["source_type"] = source_type
        raw_payload = getattr(asset, "payload", None)
        if isinstance(raw_payload, dict) and isinstance(source_type, str):
            extracted = extract_embed_content(source_type, raw_payload)
            if extracted is not None and content_mode != "snapshot":
                extracted = _interactive_shell(extracted)
            elif extracted is not None:
                extracted = opaque_graph_ids(extracted)
            payload["payload"] = (
                sanitize_embed_payload(extracted) if extracted is not None else None
            )
        else:
            payload["payload"] = None
    else:
        payload["description"] = None
        payload["source_name_at_publish"] = None
        payload["citation_metadata"] = None
        payload["source_type"] = None
        payload["payload"] = None
    payload["branding"] = resolve_asset_tenant_branding(session, asset)
    return payload


__all__ = [
    "build_embed_payload",
    "extract_embed_content",
    "opaque_graph_ids",
    "sanitize_embed_payload",
]
