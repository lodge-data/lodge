"""Seed and fence realtime collaboration state (``collab_documents``).

A ``collab_documents`` row is a cache of an asset's editable content: the
realtime server replays its binary Y.Doc (``ydoc_state``) whenever one is
stored, and writes what the editor holds back onto the asset. So any write to
the asset that bypasses the editor must fence the cache, or the next editor
session replays the old content and its save overwrites the new one. Fencing
clears the Y.Doc, reseeds the materialized text and JSON from the asset, and
bumps ``schema_version`` so a token minted before the write is refused
(``Realtime document state is stale; reopen the editor``).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlmodel import Session, col

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.spreadsheets.workbook import normalize_workbook_bounds
from backend.models.documents.collab_documents import CollabDocument
from backend.modules.assets import AssetKind
from backend.modules.versions import build_transform_snapshot

#: Asset kinds whose content a realtime editor holds.
EDITABLE_KINDS = frozenset(
    {
        AssetKind.DOCUMENT_WORKSPACE.value,
        AssetKind.TRANSFORM.value,
        AssetKind.SPREADSHEET_WORKSPACE.value,
    }
)


def initial_materialization(asset_kind: AssetKind, asset: Any) -> tuple[str, dict[str, Any]]:
    """The materialized text and JSON a new editor session starts from."""

    if asset_kind is AssetKind.DOCUMENT_WORKSPACE:
        # Renamed in migration 0187 from ``materialized_json``. Realtime
        # sessions for document workspaces are not minted post-cutover
        # (Collabora has its own collab), but a legacy caller still sees a
        # coherent shape here.
        return getattr(asset, "materialized_text", "") or "", getattr(
            asset, "legacy_blocknote_json", {}
        ) or {}
    if asset_kind is AssetKind.DOCUMENT:
        return "", {"source_document_id": str(asset.id), "title": asset.title}
    if asset_kind is AssetKind.TRANSFORM:
        return getattr(asset, "source_code", "") or "", build_transform_snapshot(asset)
    if asset_kind is AssetKind.SPREADSHEET_WORKSPACE:
        return (
            "",
            normalize_workbook_bounds(
                getattr(asset, "state_json", {}) or {},
                workbook_name=getattr(asset, "name", None),
            ),
        )
    return "", {}


def fence_collab_documents(
    session: Session,
    *,
    asset_kind: str,
    asset: Any,
    owner: uuid.UUID | None,
    actor_id: uuid.UUID | None = None,
) -> int:
    """Reseed every collab row ``owner`` holds for ``asset``; the rows fenced."""

    if asset_kind not in EDITABLE_KINDS:
        return 0
    text_value, json_value = initial_materialization(AssetKind(asset_kind), asset)
    rows = session.scalars(
        select(CollabDocument)
        .where(col(CollabDocument.asset_kind) == asset_kind)
        .where(col(CollabDocument.asset_id) == asset.id)
        .where(owned_by_clause(CollabDocument, owner))
        .execution_options(include_all_project_branches=True)
    ).all()
    for collab in rows:
        collab.ydoc_state = None
        collab.materialized_text = text_value
        collab.materialized_json = json_value
        collab.schema_version = (collab.schema_version or 1) + 1
        collab.updated_by = actor_id
        session.add(collab)
    return len(rows)


__all__ = ["EDITABLE_KINDS", "fence_collab_documents", "initial_materialization"]
