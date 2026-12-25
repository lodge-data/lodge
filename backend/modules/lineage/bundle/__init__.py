"""Lineage bundle export.

``build_bundle`` walks the asset DAG both directions from an origin
asset, materializes every reachable asset's canonical content via
the per-kind serializer registry, and packages everything into a
single ZIP keyed by ``<kind>/<asset_id><ext>``. A top-level
``manifest.json`` records every edge whose endpoint assets still
exist, with full provenance (citing/cited IDs, edge_type,
emitter_kind, locator, who/when) so the bundle is a self-contained
chain of evidence.

Caller-visible knobs:

- ``depth`` — BFS hops (default 10, max 10)
- ``max_bytes`` — total ZIP size cap (default 500 MiB)

Tenant + access filtering applies to *neighbors* — assets in
projects the caller can't reach, and readable assets whose ``export``
operation the caller does not hold, show up as manifest entries with
``accessible=False`` and no content file. Assets the caller cannot read
are absent. This mirrors the
``/lineage`` endpoint's redaction posture: the edge's existence is
visible to the origin asset's owner, but the cross-project content
isn't leaked.

A bundle is a file the caller takes out of Lodge, so every included
asset's content also requires the ``export`` operation. A readable
neighbor the caller may not export, completely, is listed with
``exportable=False`` and no content file; the caller (the API route)
refuses the whole request when the origin itself is not exportable.
"""

from __future__ import annotations

import io
import json
import logging
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.models.assets.edges import AssetEdge
from backend.modules.assets import AssetKind
from backend.modules.lineage.access import (
    accessible_project_ids,
    existing_asset_refs,
    load_project_ids,
    owned_conversation_ids,
    visible_asset_refs,
)
from backend.modules.lineage.bundle.serializers import (
    SerializedAsset,
    SerializeError,
    load_asset,
    serialize_asset,
)
from backend.modules.lineage.trace.traversal import LineageDirection, walk_lineage
from backend.modules.permissions.data_access.export_admission import (
    export_denials,
    require_document_export,
)

logger = logging.getLogger(__name__)


DEFAULT_DEPTH = 10
DEFAULT_MAX_BYTES = 500 * 1024 * 1024  # 500 MiB


class BundleSizeExceeded(RuntimeError):
    """Raised when the cumulative bundle size would exceed
    ``max_bytes``. Caller surfaces this as 413 (Payload Too Large)."""


@dataclass(frozen=True)
class BundleResult:
    """Output of :func:`build_bundle` — the ZIP bytes + a digest of
    what's inside (mirrored from the in-archive manifest so callers
    don't have to re-parse to log basic stats)."""

    content: bytes
    asset_count: int
    edge_count: int
    truncated: bool
    """``True`` if the BFS hit the depth cap (further neighbors exist
    beyond the bundle). Surface to the user so they know to widen
    depth if needed."""


def build_bundle(
    session: Session,
    *,
    origin_kind: AssetKind,
    origin_id: uuid.UUID,
    user: AuthUser,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
    depth: int = DEFAULT_DEPTH,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> BundleResult:
    """Walk + serialize + package the lineage subgraph as a ZIP."""
    if depth < 0:
        raise ValueError("depth must be >= 0")
    if max_bytes <= 0:
        raise ValueError("max_bytes must be > 0")

    # BFS both directions. Same traversal the lineage endpoint uses,
    # so the resulting node + edge set is identical-shape to what the
    # user already sees in the lineage graph view.
    walk = walk_lineage(
        session,
        asset_kind=origin_kind,
        asset_id=origin_id,
        direction=LineageDirection.BOTH,
        depth=depth,
        tenant_id=tenant_id,
    )

    # Resolve every traversed node's containing project for the
    # access check + redaction. The origin's project is always
    # reachable (caller already passed verify_project_access upstream).
    node_refs = [(n.kind, n.id) for n in walk.nodes]
    project_map = load_project_ids(session, node_refs)
    existing_refs = existing_asset_refs(project_map)
    other_pids = {pid for pid in project_map.values() if pid is not None and pid != project_id}
    visible = accessible_project_ids(session, other_pids, user)
    visible.add(project_id)
    visible_refs = visible_asset_refs(
        session,
        refs=existing_refs,
        project_map=project_map,
        visible_project_ids=visible,
        user=user,
    )
    existing_refs -= {
        ref for ref in existing_refs if project_map.get(ref) in visible and ref not in visible_refs
    }
    visible_conversation_ids = owned_conversation_ids(session, existing_refs, user)
    unexportable = _export_denied_refs(session, visible_refs, project_map)

    # Serialize each accessible asset, accumulating manifest entries
    # and ZIP byte content. Size cap is enforced incrementally so we
    # never finish a bundle larger than the cap (vs. discovering it
    # at the end and discarding the work).
    buffer = io.BytesIO()
    asset_entries: list[dict[str, Any]] = []
    running_size = 0
    truncated_size = False
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for node in walk.nodes:
            if (node.kind, node.id) not in existing_refs:
                continue
            node_pid = project_map.get((node.kind, node.id))
            accessible = (node.kind, node.id) in visible_refs
            entry: dict[str, Any] = {
                "kind": node.kind.value,
                "id": str(node.id),
                "depth": node.depth,
                "project_id": str(node_pid) if node_pid is not None else None,
                "accessible": accessible,
                "content_path": None,
                "error": None,
            }
            if not accessible:
                # Redacted neighbor: present the edge exists, omit
                # the content. Matches the lineage endpoint posture.
                asset_entries.append(entry)
                continue
            if (node.kind, node.id) in unexportable or not _document_exportable(
                session, node.kind, node.id, node_pid
            ):
                # Readable but not exportable: say so instead of silently
                # dropping the asset or any part of it.
                entry["accessible"] = False
                entry["exportable"] = False
                entry["error"] = "export restricted"
                asset_entries.append(entry)
                continue
            try:
                asset = load_asset(session, node.kind, node.id)
            except SQLAlchemyError:
                # PendingRollbackError, OperationalError, or other DB
                # failures from a poisoned transaction. Roll back to
                # recover and record the absence; non-SQLAlchemy
                # exceptions (KeyError from a missing model_for
                # registration, etc.) intentionally escape so they
                # fail loud instead of silently producing a stub.
                logger.exception("bundle load_asset failed for %s/%s", node.kind.value, node.id)
                session.rollback()
                entry["error"] = "asset load failed (logged)"
                asset_entries.append(entry)
                continue
            if asset is None:
                # Hard-deleted between edge creation and now. Record
                # the absence; no content file written.
                entry["error"] = "asset row missing"
                asset_entries.append(entry)
                continue
            try:
                serialized = serialize_asset(session, node.kind, asset, exporter=user)
            except SerializeError as exc:
                # Content couldn't be materialized at this runtime
                # (e.g. source content missing from storage). Write a
                # sibling error stub so the bundle still has a file
                # per asset; the manifest records the error.
                error_stub = f"# Serialization error for {node.kind.value} {node.id}\n\n{exc}\n"
                serialized = SerializedAsset(".error.txt", error_stub.encode("utf-8"))
                entry["error"] = str(exc)
                # A SerializeError raised mid-query (e.g. a DB-touching
                # serializer that converted a DatabaseError) leaves the
                # transaction aborted. Rollback so the next node's
                # load_asset/serializer call gets a clean session.
                session.rollback()
            except Exception:  # noqa: BLE001 — last-resort guard
                # Per-asset serialization shouldn't take the whole
                # bundle down. Log + emit an error stub.
                logger.exception("bundle serialize failed for %s/%s", node.kind.value, node.id)
                serialized = SerializedAsset(
                    ".error.txt",
                    f"# Internal error serializing {node.kind.value} {node.id}\n".encode("utf-8"),
                )
                entry["error"] = "internal error (logged)"
                # Same rollback posture as the SerializeError branch —
                # unguarded DB errors poison the session.
                session.rollback()

            in_zip_path = f"{node.kind.value}/{node.id}{serialized.extension}"
            running_size += len(serialized.content)
            if running_size > max_bytes:
                truncated_size = True
                entry["error"] = f"omitted: bundle would exceed {max_bytes}-byte cap"
                entry["content_path"] = None
                asset_entries.append(entry)
                # Don't break — keep recording other small assets'
                # manifest entries even if a single big one tripped
                # the cap. The next big serialization will also be
                # gated by the running_size check above.
                running_size -= len(serialized.content)
                continue
            zf.writestr(in_zip_path, serialized.content)
            entry["content_path"] = in_zip_path
            asset_entries.append(entry)

        # Edges — full provenance for every walked edge. No size
        # gating on the manifest itself; edge rows are tiny.
        edge_entries = []
        for edge in walk.edges:
            try:
                upstream_ref = (AssetKind(edge.upstream_kind), edge.upstream_id)
                downstream_ref = (AssetKind(edge.downstream_kind), edge.downstream_id)
            except ValueError:
                continue
            if upstream_ref not in existing_refs or downstream_ref not in existing_refs:
                continue
            edge_entries.append(
                _edge_to_manifest_entry(edge, visible_conversation_ids=visible_conversation_ids)
            )

        manifest = {
            "schema": "lodge-lineage-bundle-v1",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "origin": {
                "kind": walk.origin.kind.value,
                "id": str(walk.origin.id),
            },
            "depth": depth,
            "max_bytes": max_bytes,
            "truncated_by_size": truncated_size,
            "asset_count": len(asset_entries),
            "edge_count": len(edge_entries),
            "assets": asset_entries,
            "edges": edge_entries,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True))

    return BundleResult(
        content=buffer.getvalue(),
        asset_count=len(asset_entries),
        edge_count=len(edge_entries),
        truncated=truncated_size,
    )


# The access registry (``lodge_private.access_asset_table``) governs every
# kind except the project's single shared Model workspace, which has no
# record rules to apply.
_UNGOVERNED_KINDS = frozenset({AssetKind.MODEL_STUDIO, AssetKind.ONTOLOGY_STUDIO})


def _export_denied_refs(
    session: Session,
    refs: set[tuple[AssetKind, uuid.UUID]],
    project_map: dict[tuple[AssetKind, uuid.UUID], Optional[uuid.UUID]],
) -> set[tuple[AssetKind, uuid.UUID]]:
    """Batch whole-content refusals; entity fields use the canonical renderer."""
    groups: dict[tuple[uuid.UUID, AssetKind], list[uuid.UUID]] = {}
    for kind, identity in refs:
        project = project_map.get((kind, identity))
        if project is None or kind in _UNGOVERNED_KINDS:
            continue
        groups.setdefault((project, kind), []).append(identity)
    denied: set[tuple[AssetKind, uuid.UUID]] = set()
    for (project, kind), identities in groups.items():
        denied.update(
            (kind, identity)
            for identity, fields in export_denials(session, project, kind, identities).items()
            if kind != AssetKind.ENTITY or "" in fields
        )
    return denied


def _document_exportable(
    session: Session, kind: AssetKind, identity: uuid.UUID, project_id: Optional[uuid.UUID]
) -> bool:
    """A document's content is its chunks; each must be exportable too."""
    if kind != AssetKind.DOCUMENT or project_id is None:
        return True
    try:
        require_document_export(session, project_id, identity)
    except HTTPException as exc:
        if exc.status_code == 403:
            return False
        raise
    return True


def _edge_to_manifest_entry(
    edge: AssetEdge,
    *,
    visible_conversation_ids: set[uuid.UUID],
) -> dict[str, Any]:
    return {
        "id": str(edge.id),
        "upstream_kind": edge.upstream_kind,
        "upstream_id": str(edge.upstream_id),
        "downstream_kind": edge.downstream_kind,
        "downstream_id": str(edge.downstream_id),
        "edge_type": edge.edge_type,
        "edge_metadata": edge.edge_metadata,
        "locator": edge.locator,
        "emitter_kind": edge.emitter_kind,
        "model_id": edge.model_id,
        "conversation_id": (
            str(edge.conversation_id)
            if edge.conversation_id is not None and edge.conversation_id in visible_conversation_ids
            else None
        ),
        "created_by": str(edge.created_by) if edge.created_by is not None else None,
        "created_at": (edge.created_at.isoformat() if edge.created_at is not None else None),
    }


__all__ = [
    "BundleResult",
    "BundleSizeExceeded",
    "DEFAULT_DEPTH",
    "DEFAULT_MAX_BYTES",
    "build_bundle",
]
