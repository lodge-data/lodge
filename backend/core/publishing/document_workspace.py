"""Document workspace → published artifact adapter.

A published document workspace is an immutable, citable freeze of the
docx blob (``blob_key`` + ``blob_etag``) plus the cached
``materialized_text`` at publish time. Distinct from snapshots:

- **Snapshot** (asset_versions) — iterative checkpoint, intentionally
  numerous, NOT indexed.
- **Publication** (published_datasets, this adapter) — deliberately
  citable artifact with a stable ID. Few per workspace. Eligible to
  be chunked + embedded as its own indexable asset later (the search
  index for document workspaces currently scopes to the live working
  copy only).

The payload mirrors the snapshot shape used by
``build_document_workspace_snapshot`` so downstream consumers
(citation generators, OAI-PMH, BagIt export) can treat snapshot rows
and publication rows interchangeably for their text-extraction needs.

The adapter supports two source modes:

- **Live** (default) — payload reflects the workspace's current row
  state. The publish service records a fresh ``AssetVersion`` and
  pins the publication to it.
- **Version-pinned** — caller passes ``source_version_id`` for an
  existing ``AssetVersion`` snapshot. The payload is rebuilt from
  that snapshot, not live state, so the citation survives subsequent
  edits to the live workspace (including renames + content overwrites).
"""

from __future__ import annotations

import uuid
from typing import Any, ClassVar

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.publishing.base import PublishAdapter
from backend.models.assets.versions import AssetVersion
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind


class DocumentWorkspacePublishAdapter(PublishAdapter):
    """Freeze a document workspace's current state — or a stored
    snapshot — into a citable payload."""

    source_type: ClassVar[str] = "document_workspace"
    # v2: payload gained ``blob_key`` / ``blob_etag`` / ``format`` /
    # ``size_bytes`` so citation viewers can pin the docx bytes,
    # not just the (potentially stale) cached ``materialized_text``.
    schema_version: ClassVar[int] = 2

    def build_snapshot(
        self,
        session: Session,
        source_id: uuid.UUID,
        *,
        project_id: uuid.UUID,
        source_version_id: uuid.UUID | None = None,
        actor: AuthUser | None = None,
    ) -> tuple[dict[str, Any], str]:
        workspace = session.get(DocumentWorkspace, source_id)
        if workspace is None or workspace.project_id != project_id:
            # Mirrors the network adapter: lookup
            # error rather than HTTPException so the publishing
            # service can map every adapter's misses to a uniform
            # 404 without each adapter knowing about HTTP.
            raise LookupError(f"Document workspace {source_id} not found")

        if source_version_id is not None:
            return self._payload_from_version(session, workspace, source_version_id)

        return self._payload_from_live(workspace), workspace.name

    def _payload_from_live(self, workspace: DocumentWorkspace) -> dict[str, Any]:
        """Build a payload from the workspace's current row state."""
        return {
            "schema_version": self.schema_version,
            "source_type": self.source_type,
            "document_workspace_id": str(workspace.id),
            "project_id": str(workspace.project_id),
            "name": workspace.name,
            "description": workspace.description,
            # Live workspaces can derive from a corpus document; we
            # record the source-document id (and the version pinned
            # at create-time) so a citation can reference the upstream
            # corpus row by id even after the workspace is renamed.
            "source_document_id": (
                str(workspace.source_document_id) if workspace.source_document_id else None
            ),
            "source_document_version_id": (
                str(workspace.source_document_version_id)
                if workspace.source_document_version_id
                else None
            ),
            "content_format": workspace.content_format,
            "materialized_text": workspace.materialized_text or "",
            # ``legacy_blocknote_json`` (renamed from ``materialized_json``
            # in migration 0187) carries the preserved BlockNote JSON.
            # Parallel-emit under both keys for one release cycle so
            # downstream readers that haven't redeployed find it.
            "legacy_blocknote_json": workspace.legacy_blocknote_json or {},
            "materialized_json": workspace.legacy_blocknote_json or {},
            # Blob fields (v2): citation viewers fetch these bytes
            # directly for high-fidelity download/preview. Pre-migration
            # blocknote-only workspaces have all four NULL; consumers
            # fall back to ``materialized_text`` in that case.
            "blob_key": workspace.blob_key,
            "blob_etag": workspace.blob_etag,
            "format": workspace.format,
            "size_bytes": workspace.size_bytes,
            "created_at": workspace.created_at.isoformat(),
            "updated_at": workspace.updated_at.isoformat(),
            "version_pin": None,
        }

    def _payload_from_version(
        self,
        session: Session,
        workspace: DocumentWorkspace,
        version_id: uuid.UUID,
    ) -> tuple[dict[str, Any], str]:
        """Rebuild a payload from a stored ``AssetVersion`` snapshot.

        The version row MUST be a ``DOCUMENT_WORKSPACE`` snapshot for
        the same workspace id — otherwise we'd let project A pin
        project B's version (or one workspace pin another workspace's
        version), silently widening the source-id check.
        """
        version = session.get(AssetVersion, version_id)
        if version is None:
            raise LookupError(f"Asset version {version_id} not found")
        if version.asset_kind != AssetKind.DOCUMENT_WORKSPACE.value:
            raise LookupError(
                f"Asset version {version_id} is kind {version.asset_kind!r}, "
                f"expected {AssetKind.DOCUMENT_WORKSPACE.value!r}"
            )
        if version.asset_id != workspace.id:
            raise LookupError(
                f"Asset version {version_id} belongs to workspace "
                f"{version.asset_id}, not {workspace.id}"
            )

        snapshot = version.snapshot or {}
        # Snapshot keys mirror ``build_document_workspace_snapshot`` —
        # the publication payload reuses the same field shape so
        # downstream readers (citation generator, OAI-PMH, BagIt
        # exporter) can consume snapshot rows and publication rows
        # interchangeably.
        # Use ``is not None`` rather than ``or`` so an empty-string
        # frozen name (pathological but legal) is preserved instead of
        # silently falling through to the live workspace's current
        # name — that would defeat the whole freeze invariant.
        raw_frozen_name = snapshot.get("name")
        frozen_name = str(raw_frozen_name) if raw_frozen_name is not None else workspace.name
        return (
            {
                "schema_version": self.schema_version,
                "source_type": self.source_type,
                "document_workspace_id": str(workspace.id),
                "project_id": str(workspace.project_id),
                "name": frozen_name,
                "description": snapshot.get("description"),
                "source_document_id": snapshot.get("source_document_id"),
                "source_document_version_id": snapshot.get("source_document_version_id"),
                "content_format": str(snapshot.get("content_format") or workspace.content_format),
                "materialized_text": snapshot.get("materialized_text") or "",
                # Read legacy JSON from new key first, fall back to old
                # key for pre-rename snapshots. Parallel-emit on output.
                "legacy_blocknote_json": (
                    snapshot.get("legacy_blocknote_json") or snapshot.get("materialized_json") or {}
                ),
                "materialized_json": (
                    snapshot.get("legacy_blocknote_json") or snapshot.get("materialized_json") or {}
                ),
                # Blob fields (v2) — read from the snapshot dict so the
                # publication pins the historical docx bytes, never the
                # live workspace's current blob. Pre-migration snapshots
                # captured before columns existed return None here, which
                # is correct (the publication carries only the frozen
                # ``materialized_text`` in that case).
                "blob_key": snapshot.get("blob_key"),
                "blob_etag": snapshot.get("blob_etag"),
                "format": snapshot.get("format"),
                "size_bytes": snapshot.get("size_bytes"),
                # Frozen timestamps from the version row — the live
                # workspace's ``updated_at`` keeps moving, but this
                # publication is anchored to when the version was
                # captured.
                "created_at": snapshot.get("created_at") or workspace.created_at.isoformat(),
                "updated_at": snapshot.get("updated_at") or workspace.updated_at.isoformat(),
                "version_pin": {
                    "asset_version_id": str(version.id),
                    "version_number": version.version_number,
                    "captured_at": version.created_at.isoformat(),
                    "label": version.label,
                },
            },
            frozen_name,
        )


__all__ = ["DocumentWorkspacePublishAdapter"]
