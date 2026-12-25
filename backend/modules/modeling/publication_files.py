"""Admit every qualification file through the ordinary project/branch/content boundary."""

import hashlib
import io
import uuid

from fastapi import HTTPException

from backend.api.files.access import readable_file_or_404
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.modeling.publication_certification import EvidenceReference
from backend.modules.object_storage import get_object_storage, project_storage_scope


class QualificationFiles:
    def __init__(
        self,
        session_factory,
        *,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        actor: AuthUser,
        checkpoint,
        source_guard,
    ):
        self.session_factory = session_factory
        self.project_id = project_id
        self.tenant_id = tenant_id
        self.actor = actor
        self.checkpoint = checkpoint
        self.source_guard = source_guard
        self.sources: dict[uuid.UUID, str] = {}

    def __call__(self, reference: EvidenceReference) -> bytes:
        self.checkpoint("Reading qualification evidence", len(self.sources), None)
        if (
            reference.file_id in self.sources
            and self.sources[reference.file_id] != reference.sha256
        ):
            raise HTTPException(409, "A qualification file changed within the same job")
        with tenant_scope(self.tenant_id), self.session_factory() as session:
            asset = readable_file_or_404(session, self.project_id, reference.file_id, self.actor)
            self.source_guard(session, reference.file_id, reference.sha256)
            blob_key, size_bytes = asset.blob_key, asset.size_bytes
            session.commit()  # only this source session's original-floor receipt, never caller work
        with project_storage_scope(self.tenant_id, self.project_id):
            try:
                reader = get_object_storage().range_reader(blob_key)
                if reader.size != size_bytes:
                    raise HTTPException(409, "Qualification file byte count changed")
                output = io.BytesIO()
                while output.tell() < size_bytes:
                    self.checkpoint("Downloading qualification evidence", output.tell(), size_bytes)
                    requested = min(1_048_576, size_bytes - output.tell())
                    chunk = reader.read(output.tell(), requested)
                    if not chunk or len(chunk) > requested:
                        raise HTTPException(
                            409, "Qualification file returned an invalid byte range"
                        )
                    output.write(chunk)
                payload = output.getvalue()
            except NotImplementedError:
                raise HTTPException(
                    409, "Evidence needs the current cancellable file storage format"
                ) from None
        # External object I/O cannot preserve a previously admitted clearance.
        with tenant_scope(self.tenant_id), self.session_factory() as session:
            asset = readable_file_or_404(session, self.project_id, reference.file_id, self.actor)
            if asset.blob_key != blob_key or asset.size_bytes != size_bytes:
                raise HTTPException(409, "Qualification file changed during content I/O")
            self.source_guard(session, reference.file_id, reference.sha256)
            session.commit()
        if len(payload) != size_bytes or hashlib.sha256(payload).hexdigest() != reference.sha256:
            raise HTTPException(409, "Complete qualification file failed content verification")
        self.sources[reference.file_id] = reference.sha256
        self.checkpoint("Reading qualification evidence", len(self.sources), None)
        return payload
