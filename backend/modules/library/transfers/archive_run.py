"""Build a complete portable ZIP before publishing its lease-owned object."""

from __future__ import annotations

import io
import json
import tempfile
import uuid
import zipfile
from typing import Any

from backend.core.db.session import get_session
from backend.modules.library.transfers.admission import project_admission
from backend.modules.library.transfers.archive_content import export_entry
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.control import TransferControl
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.read_bindings import viewer_binding_scope
from backend.modules.object_storage.streaming import CheckedFile, verify_upload
from backend.modules.object_storage.tenant_scoped import project_storage_scope


def archive_prefix(job_id: uuid.UUID) -> str:
    return f"library/transfers/{job_id}/"


def run_archive(
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    request: dict[str, Any],
    control: TransferControl,
) -> None:
    key = archive_prefix(control.job_id) + str(control.lease) + ".zip"
    published = False
    with project_storage_scope(tenant_id, project_id):
        storage = get_object_storage()
        try:
            control.restart_archive()
            # A dead worker may have uploaded before losing its completion
            # receipt. Its object is never downloadable and is reclaimed here.
            for previous in storage.list(archive_prefix(control.job_id)):
                control.poll()
                storage.delete(previous)
            control.stage_archive(key)
            with (
                tempfile.TemporaryFile("w+b") as payload,
                tempfile.TemporaryFile("w+b") as manifest,
            ):
                manifest.write(
                    b'{"format":"lodge-library-archive","version":1,'
                    b'"configuration_policy":"Credentials and runtime execution state '
                    b'are excluded.",'
                    b'"items":['
                )
                with zipfile.ZipFile(
                    payload, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
                ) as archive:
                    first = True
                    while (entry := control.next_entry()) is not None:
                        control.checkpoint(label="Preparing archive")
                        writer = ArchiveWriter(archive, control.poll)
                        with viewer_binding_scope(request["binding"]) as user:
                            with get_session() as session:
                                project_admission(session, project_id, user, copy=False)
                                evidence = export_entry(session, project_id, user, entry, writer)
                        item = {
                            "type": entry.source_type,
                            "id": str(entry.source_id),
                            "name": entry.name,
                            "path": entry.relative_path,
                            "files": writer.members,
                        }
                        if not first:
                            manifest.write(b",")
                        manifest.write(
                            json.dumps(item, ensure_ascii=False, allow_nan=False).encode("utf-8")
                        )
                        first = False
                        control.record_export(entry.ordinal, evidence)
                    manifest.write(b"]}")
                    manifest.seek(0)
                    ArchiveWriter(archive, control.poll).stream("manifest.json", manifest)
                # Current admission is checked again when redeeming the signed
                # download. No archive object is exposed until this receipt.
                control.checkpoint(label="Uploading archive")
                size = payload.tell()
                payload.seek(0)
                with io.BufferedReader(CheckedFile(payload, control.poll)) as stream:
                    stored = storage.put(key, stream, content_type="application/zip")
                verify_upload(storage, key, stored, size)
                control.checkpoint()
                published = control.finish("succeeded", archive_key=key, filename="Library.zip")
        finally:
            if not published:
                storage.delete(key)
                control.forget_archive(key)


def cleanup_terminal_archive(job_id: uuid.UUID) -> None:
    """Retry a failed compensation using its durable exact-object intent."""
    from backend.models.assets.library_transfers import LibraryTransfer
    from backend.modules.library.transfers.control import ledger_session

    with ledger_session() as session:
        job = session.get(LibraryTransfer, job_id)
        if job is None or job.state not in ("failed", "cancelled") or not job.archive_key:
            return
        key, tenant, project = job.archive_key, job.tenant_id, job.project_id
    if not key.startswith(archive_prefix(job_id)):
        raise ValueError("Archive cleanup intent is outside its job")
    with project_storage_scope(tenant, project):
        get_object_storage().delete(key)
    with ledger_session() as session:
        job = session.get(LibraryTransfer, job_id, with_for_update=True)
        if job is not None and job.state in ("failed", "cancelled") and job.archive_key == key:
            job.archive_key = None
            session.add(job)
            session.commit()
