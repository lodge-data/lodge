"""One-shot migration: convert BlockNote document workspaces to docx blobs.

Walks every ``document_workspaces`` row without a ``blob_key`` and:

1. **High-fidelity fast path** — when the workspace was forked from a
   source ``Document`` whose ``mime_type`` is already a docx, copy the
   source's original bytes from object storage. No conversion loss.
2. **Pandoc path** — otherwise, render the workspace's
   ``materialized_text`` (markdown) through pandoc to docx. Pandoc is
   the only converter that round-trips GFM extensions (tables,
   footnotes, fenced code) into docx without lossy fallbacks.

For each conversion, ``persist_new_docx_revision`` writes the blob
to object storage, advances the workspace's blob columns, and
inserts an ``asset_versions`` row labeled ``"blocknote→docx migration"``.
That makes a migrated workspace look identical in history to a
workspace that was freshly saved through the WOPI host or the agent
tool — no special case to remember downstream.

Progress is tracked in ``document_workspace_migration_state`` (migration
0186). Re-runs skip succeeded rows and retry failed ones. SIGINT-safe:
each workspace commits in its own transaction, so an interrupt mid-walk
leaves a clean prefix of succeeded rows plus a pending tail.

Cleanup pass: deletes ``collab_documents`` rows where
``asset_kind = "document_workspace"`` — the BlockNote workspaces used
Hocuspocus for realtime collab; Collabora has its own collab so these
rows are orphans once the workspace's editor flips.

Usage::

    # Dry run: count + per-row plan, no DB writes, no blob writes.
    python -m backend.scripts.ops.migrate_blocknote_to_docx --dry-run

    # Real run.
    python -m backend.scripts.ops.migrate_blocknote_to_docx

    # Single-workspace targeted run (debugging a fixture).
    python -m backend.scripts.ops.migrate_blocknote_to_docx \\
        --workspace-id 11111111-1111-1111-1111-111111111111

    # Limit to N workspaces (canary run).
    python -m backend.scripts.ops.migrate_blocknote_to_docx --limit 5
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import create_engine, delete
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.wopi.blob_revisions import persist_new_docx_revision
from backend.models.access.users import User  # noqa: F401 — FK target
from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.assets.versions import AssetVersion  # noqa: F401 — FK target
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document
from backend.models.documents.workspace_migrations import DocumentWorkspaceMigrationState
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project  # noqa: F401 — FK target
from backend.modules.assets import AssetKind
from backend.modules.object_storage.factory import get_object_storage

# ``Project``, ``User``, and ``AssetVersion`` are imported but not
# referenced — they're FK targets on ``DocumentWorkspace``
# (project_id, created_by, source_document_version_id). Without these
# imports, SQLAlchemy's metadata registry doesn't know about the
# target tables when ``session.flush()`` fires inside
# ``persist_new_docx_revision``, and the flush raises
# "Foreign key associated with column 'document_workspaces.project_id'
# could not find table 'projects'". The dry-run path masks this bug
# because it skips the flush; the real-run path needs the imports
# preloaded so operator-initiated retries (or reuse for future blob
# migrations) don't need a python -c wrapper.

logger = logging.getLogger("blocknote_to_docx")

_DOCX_MIME_PREFIXES = ("application/vnd.openxmlformats-officedocument.wordprocessingml",)


# ---------------------------------------------------------------------------
# Result shapes
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MigrationOutcome:
    workspace_id: uuid.UUID
    status: str  # "succeeded" | "failed" | "skipped" | "dry_run"
    path: Optional[str] = None  # "source_bytes" | "pandoc" | None for skipped/dry
    detail: str = ""


# ---------------------------------------------------------------------------
# pandoc wrapper
# ---------------------------------------------------------------------------


def pandoc_md_to_docx(markdown: str) -> bytes:
    """Run pandoc as a subprocess to convert GFM markdown to docx bytes.

    Empty / whitespace-only input produces a valid empty docx (pandoc's
    own behavior). Errors surface as :class:`RuntimeError` carrying
    pandoc's stderr.
    """
    proc = subprocess.run(
        ["pandoc", "--from=gfm", "--to=docx", "--output=-"],
        input=markdown.encode("utf-8"),
        capture_output=True,
        check=False,
        timeout=120,
    )
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"pandoc exit {proc.returncode}: {stderr}")
    return proc.stdout


# ---------------------------------------------------------------------------
# Per-workspace migration
# ---------------------------------------------------------------------------


def _source_bytes_path(session: Session, workspace: DocumentWorkspace) -> tuple[bytes, str] | None:
    """If the workspace forked from a docx-typed source Document with
    its original bytes still in object storage, return (bytes, path).
    Otherwise return None so the caller falls through to pandoc."""
    if not workspace.source_document_id:
        return None
    source = session.get(Document, workspace.source_document_id)
    if source is None:
        return None
    if not source.original_blob_key:
        return None
    if not any(source.mime_type.startswith(p) for p in _DOCX_MIME_PREFIXES):
        return None
    try:
        data = get_object_storage().get(source.original_blob_key)
    except Exception as exc:
        logger.warning(
            "source_bytes fast path failed for workspace=%s source=%s: %s",
            workspace.id,
            source.id,
            exc,
        )
        return None
    return data, "source_bytes"


def _migrate_one(
    session: Session,
    workspace: DocumentWorkspace,
    *,
    dry_run: bool,
) -> MigrationOutcome:
    """Migrate a single workspace. Caller owns the transaction; this
    function ``session.commit()``s on success so partial progress is
    durable on SIGINT."""
    if workspace.blob_key:
        return MigrationOutcome(workspace.id, "skipped", detail="already has blob_key")

    state = session.get(DocumentWorkspaceMigrationState, workspace.id)
    if state is None:
        state = DocumentWorkspaceMigrationState(
            workspace_id=workspace.id,
            status="pending",
            attempted_at=datetime.now(timezone.utc),
        )
        session.add(state)
    else:
        state.status = "pending"
        state.attempted_at = datetime.now(timezone.utc)
        state.error = None
    if not dry_run:
        session.flush()

    # Choose conversion route.
    routed: Optional[tuple[bytes, str]] = _source_bytes_path(session, workspace)
    try:
        if routed is not None:
            new_bytes, path = routed
        else:
            new_bytes = pandoc_md_to_docx(workspace.materialized_text or "")
            path = "pandoc"
    except Exception as exc:
        detail = str(exc)[:1000]
        if not dry_run:
            state.status = "failed"
            state.path = "pandoc"
            state.error = detail
            session.commit()
        return MigrationOutcome(workspace.id, "failed", path="pandoc", detail=detail)

    if dry_run:
        return MigrationOutcome(
            workspace.id,
            "dry_run",
            path=path,
            detail=f"would write {len(new_bytes)} bytes via {path}",
        )

    try:
        persist_new_docx_revision(
            session,
            workspace,
            new_bytes=new_bytes,
            label="blocknote→docx migration",
            actor_id=None,
            origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
            emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_SYSTEM),
            tool_name="document_workspace.blocknote_migration",
        )
        state.status = "succeeded"
        state.path = path
        state.succeeded_at = datetime.now(timezone.utc)
        state.error = None
        session.commit()
    except Exception as exc:
        session.rollback()
        # Re-fetch state in the new session-cycle so the error row
        # persists (the rollback above wiped the previous mutations).
        retry_state = session.get(DocumentWorkspaceMigrationState, workspace.id)
        if retry_state is None:
            retry_state = DocumentWorkspaceMigrationState(
                workspace_id=workspace.id,
                status="failed",
                path=path,
                error=str(exc)[:1000],
                attempted_at=datetime.now(timezone.utc),
            )
            session.add(retry_state)
        else:
            retry_state.status = "failed"
            retry_state.path = path
            retry_state.error = str(exc)[:1000]
            retry_state.attempted_at = datetime.now(timezone.utc)
        session.commit()
        return MigrationOutcome(workspace.id, "failed", path=path, detail=str(exc)[:1000])

    return MigrationOutcome(
        workspace.id,
        "succeeded",
        path=path,
        detail=f"{len(new_bytes)} bytes",
    )


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


def _select_workspaces(
    session: Session,
    *,
    workspace_id: Optional[uuid.UUID],
    limit: Optional[int],
) -> Iterable[DocumentWorkspace]:
    """Return workspaces that still need migration. Excludes archived
    rows because they're not user-reachable and migrating them just
    wastes the run (the cutover can leave them on legacy)."""
    stmt = (
        select(DocumentWorkspace)
        .where(col(DocumentWorkspace.blob_key).is_(None))
        .where(col(DocumentWorkspace.archived_at).is_(None))
        .order_by(col(DocumentWorkspace.created_at).asc())
    )
    if workspace_id is not None:
        stmt = stmt.where(col(DocumentWorkspace.id) == workspace_id)
    if limit is not None:
        stmt = stmt.limit(limit)
    return session.scalars(stmt).all()


def _cleanup_orphan_collab_documents(session: Session, *, dry_run: bool) -> int:
    """Delete ``CollabDocument`` rows for ``asset_kind = "document_workspace"``.
    These tracked the Hocuspocus sessions BlockNote workspaces used for
    realtime collab; Collabora has its own collab protocol so the rows
    are orphans after the cutover. Returns the count for the summary
    line."""
    kind = AssetKind.DOCUMENT_WORKSPACE.value
    if dry_run:
        rows = session.scalars(
            select(CollabDocument).where(col(CollabDocument.asset_kind) == kind)
        ).all()
        return len(rows)
    result = session.execute(delete(CollabDocument).where(col(CollabDocument.asset_kind) == kind))
    session.commit()
    # ``rowcount`` is set by every dbapi SQLAlchemy supports but the
    # typed base ``Result[Any]`` doesn't declare it. ``getattr`` keeps
    # mypy happy without an outright ``# type: ignore``.
    rowcount = getattr(result, "rowcount", 0)
    return int(rowcount or 0)


def _run_with_session(
    session: Session,
    *,
    dry_run: bool,
    workspace_id: Optional[uuid.UUID],
    limit: Optional[int],
) -> list[MigrationOutcome]:
    """Inner driver. Walks every pending workspace via the supplied
    session and returns per-workspace outcomes."""
    outcomes: list[MigrationOutcome] = []
    targets = _select_workspaces(session, workspace_id=workspace_id, limit=limit)
    for workspace in targets:
        outcome = _migrate_one(session, workspace, dry_run=dry_run)
        outcomes.append(outcome)
        logger.info(
            "workspace=%s status=%s path=%s detail=%s",
            outcome.workspace_id,
            outcome.status,
            outcome.path,
            outcome.detail,
        )
    # Run the orphan cleanup AFTER per-workspace migration so any
    # workspaces that hit a transient failure didn't already lose
    # their collab pointer in the same run.
    if workspace_id is None and limit is None:
        removed = _cleanup_orphan_collab_documents(session, dry_run=dry_run)
        if removed:
            logger.info(
                "%s orphan collab_documents rows %s (asset_kind=document_workspace)",
                removed,
                "would be deleted" if dry_run else "deleted",
            )
    return outcomes


def run(
    *,
    dry_run: bool = False,
    workspace_id: Optional[uuid.UUID] = None,
    limit: Optional[int] = None,
    session: Optional[Session] = None,
) -> list[MigrationOutcome]:
    """Public entry point. The CLI is a thin wrapper.

    ``session`` is optional — when omitted, the script opens its own
    engine from ``settings.database_url``. Tests pass their own session
    (the savepoint-wrapped one from the conftest) so the seeded rows
    are visible inside the migration's selects.
    """
    if session is not None:
        return _run_with_session(
            session,
            dry_run=dry_run,
            workspace_id=workspace_id,
            limit=limit,
        )
    engine = create_engine(settings.database_url)
    with Session(engine) as owned_session:
        return _run_with_session(
            owned_session,
            dry_run=dry_run,
            workspace_id=workspace_id,
            limit=limit,
        )


def _summary(outcomes: list[MigrationOutcome]) -> str:
    counts: dict[str, int] = {}
    for o in outcomes:
        counts[o.status] = counts.get(o.status, 0) + 1
    return ", ".join(f"{status}: {count}" for status, count in sorted(counts.items()))


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="One-shot BlockNote → docx migration for document workspaces.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Plan + count without writing any blobs or DB rows.",
    )
    parser.add_argument(
        "--workspace-id",
        type=str,
        default=None,
        help="Migrate only this workspace (UUID). Useful for retrying a single failure.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Stop after this many workspaces (canary run).",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="DEBUG-level logging instead of the default INFO.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )
    workspace_id: Optional[uuid.UUID] = None
    if args.workspace_id:
        try:
            workspace_id = uuid.UUID(args.workspace_id)
        except ValueError:
            print(
                f"ERROR: --workspace-id must be a UUID, got {args.workspace_id!r}", file=sys.stderr
            )
            return 2
    outcomes = run(dry_run=args.dry_run, workspace_id=workspace_id, limit=args.limit)
    print(f"\nDONE — {_summary(outcomes) or 'no workspaces matched'}")
    # Return non-zero when any workspace failed so CI / deploy automation
    # surfaces the partial-success state.
    return 0 if not any(o.status == "failed" for o in outcomes) else 1


if __name__ == "__main__":
    # Required env var sanity check up front so the operator sees a
    # clear error before pandoc + Postgres connections are attempted.
    if not os.environ.get("LODGE_DATABASE_URL"):
        print("ERROR: LODGE_DATABASE_URL must be set.", file=sys.stderr)
        sys.exit(2)
    sys.exit(main())
