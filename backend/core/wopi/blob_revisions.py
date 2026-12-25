"""Shared "save a new docx revision" helper.

Both the WOPI PutFile route (browser → Collabora → /api/wopi/files/{id}/contents)
and the agent's surgical-edit path (DocumentWorkspaceControlTool → UNO sidecar)
need to do the same thing after producing new docx bytes:

1. Mint a fresh blob etag (UUID4 string).
2. Write the bytes to object storage at a versioned key.
3. Update the workspace row's blob columns.
4. Create an immutable asset_versions row so the save shows up in
   history and is restorable.

Factored out so the two paths can't drift on what "save" means — a
diverged implementation would silently produce different history-list
shapes between agent-saved revisions and browser-saved revisions.

The blob is written BEFORE the DB row so a failed commit leaves a
stranded blob with no row referencing it (cleanup-safe). The reverse
order would leave a row that "knows of" a blob that doesn't exist —
the next GetFile would 500.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, NamedTuple, Optional

from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import (
    UnitCoverageWrite,
    create_provenance_operation,
    replace_current_unit_provenance,
    resolve_write_emitter,
)
from backend.modules.versions.core.service import create_version
from backend.modules.versions.snapshots.document_workspace import build_document_workspace_snapshot

logger = logging.getLogger(__name__)

_DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class DocxRevision(NamedTuple):
    """The outcome of one docx save.

    ``workspace`` is the row the revision actually landed on. Inside a project
    branch that is a working copy with a different id than the workspace the
    caller passed in, and every follow-on write (lineage edges, domain events,
    the re-extract enqueue) has to name that id or it will address the
    inherited Main row.
    """

    blob_etag: uuid.UUID
    workspace: DocumentWorkspace


def persist_new_docx_revision(
    session: Any,
    workspace: DocumentWorkspace,
    *,
    new_bytes: bytes,
    label: str,
    actor_id: Optional[uuid.UUID],
    origin_class: str = ORIGIN_HUMAN_AUTHORED,
    emitter: EmitterEnvelope | None = None,
    tool_name: str = "document_workspace.docx_revision",
) -> DocxRevision:
    """Write a new docx revision and capture it as an asset_version.

    Returns the new ``blob_etag`` (UUID minted for this revision) so
    the WOPI PutFile route can echo it in ``X-WOPI-ItemVersion``, together
    with the workspace row the revision landed on.

    Caller owns the outer transaction — this function ``session.add``s
    + ``session.flush()``es but does not commit; the caller decides
    when to ``session.commit()`` so the agent + WOPI paths can stitch
    this into their existing transactional units (lineage edges,
    domain events, etc.).
    """
    from backend.core.security.malware import scan_bytes

    scan_bytes(new_bytes)
    # This is the single choke point for docx revisions, so the branch copy is
    # taken here and nowhere else: the provenance operation, the blob key and
    # the asset_version below all have to name the same row.
    workspace = ensure_working_copy(
        session,
        workspace,
        resource_kind=AssetKind.DOCUMENT_WORKSPACE.value,
        display_name=workspace.name,
        actor_id=actor_id,
    )
    new_blob_etag = uuid.uuid4()
    new_blob_key = f"document-workspaces/{workspace.id}/v{new_blob_etag}.docx"
    operation = create_provenance_operation(
        session,
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        project_id=workspace.project_id,
        operation_type="docx_revision",
        origin_class=origin_class,
        emitter=resolve_write_emitter(emitter, actor_id=actor_id, tool_name=tool_name),
        tenant_id=workspace.tenant_id,
        metadata_json={"label": label, "blob_etag": str(new_blob_etag)},
    )

    # Blob first, DB row second. A failed commit leaves a stranded blob
    # with no referencing row — safe; a future cleanup sweeper removes
    # unreferenced versioned blobs.
    try:
        with project_storage_scope(workspace.tenant_id, workspace.project_id):
            get_object_storage().put(new_blob_key, new_bytes, content_type=_DOCX_CONTENT_TYPE)
    except Exception:
        logger.exception("failed to write docx revision for workspace %s", workspace.id)
        raise

    workspace.blob_key = new_blob_key
    workspace.blob_etag = str(new_blob_etag)
    workspace.size_bytes = len(new_bytes)
    if not workspace.format:
        workspace.format = "docx"
    session.add(workspace)
    session.flush()
    replace_current_unit_provenance(
        session,
        operation=operation,
        units=[
            UnitCoverageWrite(
                unit_key="asset:whole",
                locator={},
            )
        ],
    )

    snapshot = build_document_workspace_snapshot(workspace)
    create_version(
        session,
        AssetKind.DOCUMENT_WORKSPACE,
        workspace.id,
        snapshot,
        label=label,
        actor_id=actor_id,
        tenant_id=workspace.tenant_id,
    )
    return DocxRevision(blob_etag=new_blob_etag, workspace=workspace)


__all__ = ["DocxRevision", "persist_new_docx_revision"]
