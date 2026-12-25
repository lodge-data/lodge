"""Seed an initial docx blob for a newly created document workspace.

After the BlockNote -> Collabora cutover, every workspace must have a
``blob_key`` set before it can be opened in the iframe — the WOPI host
serves docx bytes, not the in-DB ``materialized_text``. The migration
script seeded blobs for every pre-existing workspace; this module is
the equivalent for the create-workspace path so a freshly created
workspace can be opened immediately.

Two routes mirror the migration script's design:

- **source_bytes** — when the workspace was forked from a corpus
  ``Document`` whose ``mime_type`` is already a docx variant and whose
  ``original_blob_key`` is available, copy those bytes verbatim. No
  conversion loss; this is the high-fidelity path.
- **pandoc** — otherwise, render the workspace's seed markdown
  (``materialized_text``) through pandoc to docx. Pandoc round-trips
  GFM extensions (tables, footnotes, fenced code) into docx without
  the lossy fallbacks ``soffice --convert-to`` produces.

A blank workspace (no source, empty text) feeds the empty string to
pandoc, which produces a valid empty docx. Lodge generates that docx
on demand rather than checking in a binary template, so pandoc behavior
and the runtime seeding path stay aligned.
"""

from __future__ import annotations

import logging
import subprocess
import uuid
from typing import Any, Optional

from backend.core.wopi.blob_revisions import persist_new_docx_revision
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.documents.documents import Document, document_parent_tenant_id
from backend.models.documents.workspaces import DocumentWorkspace
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope

logger = logging.getLogger(__name__)

# Word .docx variants. Word also legitimately uses
# ``application/vnd.openxmlformats-officedocument.wordprocessingml.template``
# for .dotx; the prefix match catches both without listing every
# member of the WordprocessingML family.
_DOCX_MIME_PREFIXES = ("application/vnd.openxmlformats-officedocument.wordprocessingml",)

# Pandoc subprocess timeout. Large markdown documents (book-length
# theses) convert in under a few seconds on the dev box; 120s is a
# generous ceiling that catches genuine hangs without spuriously
# failing legitimate conversions.
_PANDOC_TIMEOUT_SECONDS = 120


class WorkspaceSeedError(RuntimeError):
    """Raised when seeding the initial docx blob fails.

    The caller decides whether to surface this as a 500 to the API
    client or fall back to creating the workspace without a blob (which
    leaves it un-openable in Collabora until someone re-runs the
    migration script). Today every caller propagates as 500 — better to
    fail fast at creation than ship a half-broken workspace.
    """


def pandoc_md_to_docx(markdown: str) -> bytes:
    """Convert GFM markdown to docx bytes via the pandoc subprocess.

    Empty / whitespace-only input is valid and produces an empty docx
    (pandoc's own behavior). Raises :class:`WorkspaceSeedError` on
    pandoc exit failure or timeout — both cases carry pandoc's stderr
    truncated for log-noise control.

    The migration script has a standalone copy of this helper because
    migration modules must remain runnable from their original revision
    context. Both paths share the prefix list above so docx detection
    stays consistent.
    """
    try:
        proc = subprocess.run(
            ["pandoc", "--from=gfm", "--to=docx", "--output=-"],
            input=markdown.encode("utf-8"),
            capture_output=True,
            check=False,
            timeout=_PANDOC_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise WorkspaceSeedError(f"pandoc timed out after {_PANDOC_TIMEOUT_SECONDS}s") from exc
    except FileNotFoundError as exc:
        raise WorkspaceSeedError(
            "pandoc binary not on PATH — the api container Dockerfile "
            "must include the pandoc package"
        ) from exc
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise WorkspaceSeedError(f"pandoc exit {proc.returncode}: {stderr[:500]}")
    return proc.stdout


def _source_docx_bytes(session: Any, source_doc: Optional[Document]) -> Optional[bytes]:
    """Return the source ``Document``'s original docx bytes if the
    source is a docx-typed corpus row with its blob intact; otherwise
    None so the caller falls through to pandoc.

    The same gate the migration script uses — keeps the two paths from
    drifting on what counts as a high-fidelity source.
    """
    if source_doc is None:
        return None
    if not source_doc.original_blob_key:
        return None
    if not source_doc.mime_type or not any(
        source_doc.mime_type.startswith(p) for p in _DOCX_MIME_PREFIXES
    ):
        return None
    try:
        if source_doc.project_id is None:
            return get_object_storage().get(source_doc.original_blob_key)
        with project_storage_scope(
            document_parent_tenant_id(session, source_doc), source_doc.project_id
        ):
            return get_object_storage().get(source_doc.original_blob_key)
    except Exception:
        # Object-storage hiccup falls through to pandoc rather than
        # blocking workspace creation entirely. The materialized_text
        # path still produces a valid (if lower-fidelity) docx, and the
        # user can re-fork from the source later if they need the
        # original bytes.
        logger.warning(
            "source_bytes fast path failed for source_doc=%s; falling back to pandoc",
            source_doc.id,
            exc_info=True,
        )
        return None


def seed_initial_docx(
    session: Any,
    workspace: DocumentWorkspace,
    *,
    source_doc: Optional[Document],
    seed_markdown: str,
    actor_id: Optional[uuid.UUID],
    label: str = "initial",
) -> str:
    """Seed the workspace's first docx revision.

    Mutates ``workspace`` in place to set blob columns and inserts the
    v1 ``asset_versions`` row through :func:`persist_new_docx_revision`.
    Returns the path used (``"source_bytes"`` or ``"pandoc"``) for
    audit-log payloads.

    Caller owns the transaction — this function flushes but does not
    commit, mirroring ``persist_new_docx_revision``. That keeps the
    create-workspace endpoint's commit single-shot so a failed seed
    rolls the whole workspace row back rather than leaving an
    un-openable orphan in the DB.
    """
    bytes_from_source = _source_docx_bytes(session, source_doc)
    if bytes_from_source is not None:
        new_bytes = bytes_from_source
        path = "source_bytes"
    else:
        new_bytes = pandoc_md_to_docx(seed_markdown or "")
        path = "pandoc"

    persist_new_docx_revision(
        session,
        workspace,
        new_bytes=new_bytes,
        label=label,
        actor_id=actor_id,
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_SYSTEM, user_id=actor_id),
        tool_name="document_workspace.seed_docx",
    )
    return path


def load_or_recover_docx_blob(
    session: Any,
    workspace: DocumentWorkspace,
    *,
    actor_id: Optional[uuid.UUID],
    label: str = "recovered missing docx blob",
) -> tuple[bytes, bool]:
    """Load current docx bytes, repairing a stale blob reference if needed.

    Local/dev object stores and disaster-recovery restores can leave the
    database pointing at a versioned docx key whose bytes are gone. The
    workspace still has ``materialized_text`` as the search/index cache, so
    recover by producing a fresh docx revision from that text. The recovery is
    intentionally versioned through ``persist_new_docx_revision`` so the repair
    is visible in history and future reads use the new blob key.
    """

    if not workspace.blob_key:
        raise WorkspaceSeedError("workspace has no docx blob")
    try:
        with project_storage_scope(workspace.tenant_id, workspace.project_id):
            return get_object_storage().get(workspace.blob_key), False
    except ObjectNotFoundError:
        logger.warning(
            "docx blob missing for workspace=%s key=%s; recovering from materialized_text",
            workspace.id,
            workspace.blob_key,
            exc_info=True,
        )

    recovered = pandoc_md_to_docx(workspace.materialized_text or "")
    persist_new_docx_revision(
        session,
        workspace,
        new_bytes=recovered,
        label=label,
        actor_id=actor_id,
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_SYSTEM, user_id=actor_id),
        tool_name="document_workspace.recover_docx",
    )
    return recovered, True


__all__ = [
    "WorkspaceSeedError",
    "load_or_recover_docx_blob",
    "pandoc_md_to_docx",
    "seed_initial_docx",
]
