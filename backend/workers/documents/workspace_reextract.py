"""Dramatiq actor: re-extract plaintext from a workspace's docx blob.

Called via ``enqueue_reextract(workspace_id)`` (in
:mod:`backend.modules.document_workspaces.reextract`) every time a
docx revision lands — WOPI PutFile from Collabora, agent surgical
edits via UNO, or the one-shot blocknote→docx migration script. The
actor:

1. Loads the workspace row + checks ``blob_key`` is set (skip otherwise).
2. Streams the blob bytes from object storage.
3. POSTs to the UNO sidecar's ``/extract_text`` endpoint.
4. Computes SHA-256 of the resulting text.
5. If the hash matches ``workspace.materialized_text_hash``, the
   content is unchanged — return silently (idempotent re-runs from
   the WOPI auto-save firing too often are free).
6. Otherwise updates ``materialized_text`` + ``materialized_text_hash``,
   clears ``materialized_text_indexed_hash``, and emits a
   ``document_workspace.update`` domain event. The
   existing indexer CDC sweep
   (:func:`backend.modules.document_workspaces.indexing.dispatch_recent_workspace_events`)
   walks these events on its 2-minute cron and re-chunks the changed
   workspaces into pgvector — so a save propagates to semantic search
   automatically.

Why an async worker (not synchronous inside PutFile): UNO
``extract_text`` runs soffice for ~500ms-3s on typical docs; blocking
PutFile that long would push Collabora past its save-timeout window
and the editor would show a spurious "save failed" toast. The async
path lets PutFile return immediately and the cache catches up
within the worker's next dispatch.

Retry policy: 3 retries with exponential backoff. UNO sidecar
restarts, brief network blips, or a transient soffice crash all
self-resolve inside a minute. After max retries the message is
dead-lettered; the cache stays at the previous content until the
next save fires another reextract.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timezone

import dramatiq
from sqlmodel import Session

import backend.core.wopi.uno_client as uno_client
from backend.core.ontology.branch_scope import (
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.workers import runtime

logger = logging.getLogger(__name__)


def _get_engine():
    """Use the worker's budgeted process-local SQL engine."""
    return runtime.get_engine()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reextract_with_session(session: Session, wid: uuid.UUID) -> None:
    """Inner driver — does the actual extract + update. Factored out
    so tests can pass their own savepoint-wrapped session instead of
    forcing the actor to open a fresh one (which wouldn't see in-flight
    seeded fixtures)."""
    # The enqueued id is whatever the save path knew. Inside a branch the
    # revision landed on a working copy, so resolve through the overlay or the
    # extract would read Main's stale blob and try to write Main's row.
    workspace = visible_scoped_row_or_none(session, DocumentWorkspace, wid)
    if workspace is None:
        logger.info("reextract skipped: workspace %s not found", wid)
        return
    if not workspace.blob_key:
        # Pre-migration workspace (BlockNote-era). The cache stays
        # whatever materialized_text held; nothing to extract.
        logger.info("reextract skipped: workspace %s has no blob_key", wid)
        return

    try:
        with project_storage_scope(workspace.tenant_id, workspace.project_id):
            blob_bytes = get_object_storage().get(workspace.blob_key)
    except Exception:
        logger.exception(
            "reextract failed: object storage read for workspace %s key %s",
            wid,
            workspace.blob_key,
        )
        raise

    try:
        payload = uno_client.extract_text(blob_bytes)
    except uno_client.UnoSidecarUnavailable:
        # Sidecar down — let dramatiq retry. Don't crash the worker.
        logger.warning("UNO sidecar unavailable; retrying reextract for %s", wid)
        raise
    except uno_client.UnoSidecarError as exc:
        # The sidecar responded with an error (5xx, malformed
        # input, etc.). Log + re-raise so dramatiq retries with
        # backoff. If it's a permanently-broken blob, max-retries
        # eventually dead-letters; the cache stays at its prior
        # value until the next save fires a fresh reextract.
        logger.warning(
            "UNO sidecar refused extract for workspace %s (status=%s): %s",
            wid,
            exc.status,
            exc.detail,
        )
        raise

    text = (payload.get("text") or "") if isinstance(payload, dict) else ""
    new_hash = _hash(text)
    if new_hash == workspace.materialized_text_hash:
        # Idempotent: the cache already reflects this content.
        # Common case after the migration script seeds the cache
        # and the user opens the doc in Collabora without editing.
        logger.debug("reextract no-op (hash match) for workspace %s", wid)
        return

    workspace = ensure_working_copy(
        session,
        workspace,
        resource_kind=AssetKind.DOCUMENT_WORKSPACE.value,
        display_name=workspace.name,
    )
    record_asset_state_write(
        session,
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        project_id=workspace.project_id,
        tenant_id=workspace.tenant_id,
        actor_id=None,
        operation_type="document_workspace.reextract",
        tool_name="workspace_reextract",
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        unit_key="materialized_text",
        locator={},
    )
    workspace.materialized_text = text
    workspace.materialized_text_hash = new_hash
    workspace.materialized_text_indexed_hash = None
    workspace.updated_at = datetime.now(timezone.utc)
    session.add(workspace)
    publish_and_persist(
        session,
        build_domain_event(
            verb="document_workspace.update",
            asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
            asset_id=workspace.id,
            project_id=workspace.project_id,
            actor_id=None,
            payload={
                "source": "reextract",
                "text_length": len(text),
                "text_hash": new_hash,
            },
        ),
    )
    session.commit()
    logger.info("reextract updated workspace %s (text_len=%s)", wid, len(text))


@dramatiq.actor(max_retries=3, min_backoff=2000, max_backoff=60_000)
def reextract_workspace_text(
    workspace_id: str,
    project_branch_id: str | None = None,
) -> None:
    """Refresh ``materialized_text`` + text/index hashes from
    the workspace's current docx blob via the UNO sidecar."""
    try:
        wid = uuid.UUID(workspace_id)
    except (TypeError, ValueError):
        logger.warning("invalid workspace_id for reextract: %r", workspace_id)
        return

    from backend.core.project_branches.runtime import resolve_project_branch_argument

    try:
        scope = resolve_project_branch_argument(project_branch_id)
    except ValueError:
        logger.warning("invalid project_branch_id for reextract: %r", project_branch_id)
        return

    engine = _get_engine()
    with selected_branch_scope(scope), Session(engine) as session:
        _reextract_with_session(session, wid)
