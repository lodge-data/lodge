"""Redeem an archive only while its original disclosures remain admitted."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.library_transfers import LibraryTransfer
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import evidence, project_admission, source_or_404
from backend.modules.library.transfers.ledger import entry_page, job_or_404


@dataclass(frozen=True)
class LibraryDownload:
    key: str
    filename: str
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    content_type: str = "application/zip"


def library_download_scope(
    session: Session, job_id: uuid.UUID, user: AuthUser, exact_key: str
) -> LibraryDownload:
    job = session.get(LibraryTransfer, job_id)
    if job is None:
        raise HTTPException(404, "Download not found")
    job = job_or_404(session, job.project_id, job_id, user)
    if (
        job.state != "succeeded"
        or job.request.get("operation") != "download"
        or not exact_key
        or job.archive_key != exact_key
        or not job.filename
        or not job.plan_ready
    ):
        raise HTTPException(404, "Download not found")
    project_admission(session, job.project_id, user, copy=False)
    return LibraryDownload(job.archive_key, job.filename, job.project_id, job.tenant_id)


def library_download_or_404(
    session: Session, job_id: uuid.UUID, user: AuthUser, exact_key: str
) -> LibraryDownload:
    download = library_download_scope(session, job_id, user, exact_key)
    try:
        _check_archive_sources(session, job_id, user, download)
    except DBAPIError as exc:
        code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        if code in {"42501", "42704", "55000"}:
            raise HTTPException(404, "Download not found") from exc
        raise
    return download


def _check_archive_sources(
    session: Session, job_id: uuid.UUID, user: AuthUser, download: LibraryDownload
) -> None:
    captured: set[uuid.UUID] = set()
    with tenant_scope(download.tenant_id):
        seen = False
        offset = 0
        while True:
            entries = entry_page(
                session, download.project_id, job_id, user, "evidence", offset, 200
            )
            if not entries:
                break
            for entry in entries:
                _check_entry(session, download.project_id, user, entry, captured)
            seen = True
            offset += len(entries)
        if not seen:
            raise HTTPException(404, "Download not found")
        if captured:
            missing = session.execute(
                text(
                    "SELECT EXISTS(SELECT 1 FROM unnest(CAST(:tuples AS uuid[])) required(id) "
                    "WHERE NOT EXISTS(SELECT 1 FROM principal_visible_tuples visible "
                    "WHERE visible.tuple_id=required.id))"
                ),
                {"tuples": sorted(captured)},
            ).scalar_one()
            if missing:
                raise HTTPException(404, "Download not found")


def _check_entry(
    session: Session, project_id: uuid.UUID, user: AuthUser, entry: dict, captured: set[uuid.UUID]
) -> None:
    try:
        if entry["state"] != "exported" or not isinstance(entry["tuple_ids"], list):
            raise ValueError("Incomplete archive evidence")
        captured.update(uuid.UUID(identifier) for identifier in entry["tuple_ids"])
        sources = [
            ItemRef(entry["type"], uuid.UUID(entry["id"])),
            *(ItemRef(ref["type"], uuid.UUID(ref["id"])) for ref in entry.get("references", [])),
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(404, "Download not found") from exc
    if entry.get("type") in ("model", "model_studio") and "model_snapshots" not in entry:
        raise HTTPException(409, "Create a new model archive with original access evidence")
    _check_models(session, entry)
    for source in sources:
        source_or_404(session, project_id, user, source, copy=False)
        if source.type not in ("folder", "shortcut"):
            evidence(session, project_id, source, export=True)
        if source.type == "document":
            from backend.modules.permissions.data_access.operation_requirements import (
                admitted_document_payload_evidence,
            )

            admitted_document_payload_evidence(session, project_id, source.id, "export")


def _check_models(session: Session, entry: dict) -> None:
    from backend.modules.library.transfers.model_access import finish_snapshots

    finish_snapshots(session, entry.get("model_snapshots", ()))
