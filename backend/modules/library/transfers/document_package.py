"""Rewrite copied attachment links while streaming every original package member."""

from __future__ import annotations

import io
import re
import tempfile
import uuid
import zipfile
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.modules.library.transfers.blob_stream import (
    CHUNK_BYTES,
    ObjectReadStream,
)
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.streaming import CheckedFile, verify_upload
from backend.modules.object_storage.transaction_writes import track_transaction_writes


class AttachmentLinks:
    def __init__(self, source: uuid.UUID, target: uuid.UUID) -> None:
        self.target = target
        self.referenced_ids: set[uuid.UUID] = set()
        self.pattern = re.compile(
            rb"/api/document-workspaces/"
            + str(source).encode()
            + rb"/attachments/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
            rb"[0-9a-f]{4}-[0-9a-f]{12})/content",
            re.IGNORECASE,
        )

    def attachment_id(self, original: uuid.UUID) -> uuid.UUID:
        return uuid.uuid5(self.target, str(original))

    def replace(self, payload: bytes) -> bytes:
        def link(match: re.Match[bytes]) -> bytes:
            original = uuid.UUID(match[1].decode("ascii"))
            self.referenced_ids.add(original)
            identity = self.attachment_id(original)
            return f"/api/document-workspaces/{self.target}/attachments/{identity}/content".encode()

        return self.pattern.sub(link, payload)

    def json(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.replace(value.encode("utf-8")).decode("utf-8")
        if isinstance(value, dict):
            return {key: self.json(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.json(item) for item in value]
        return value


def copy_document_package(
    session: Session,
    source_key: str,
    target_key: str,
    content_type: str,
    links: AttachmentLinks,
    checkpoint: Callable[[], None],
) -> int:
    storage = get_object_storage()
    reader = storage.range_reader(source_key)
    session.connection()
    track_transaction_writes(session, [target_key])
    # Package compression uses bounded memory. Scratch bytes are removed by
    # TemporaryFile on every success, cancellation and storage/ZIP error.
    with tempfile.TemporaryFile(mode="w+b") as temporary:
        with io.BufferedReader(ObjectReadStream(reader, checkpoint), CHUNK_BYTES) as source:
            with zipfile.ZipFile(source) as original, zipfile.ZipFile(temporary, "w") as copied:
                copied.comment = original.comment
                for member in original.infolist():
                    checkpoint()
                    if member.is_dir():
                        copied.writestr(member, b"")
                        continue
                    xml = member.filename.endswith((".xml", ".rels"))
                    with (
                        original.open(member) as incoming,
                        copied.open(member, "w", force_zip64=True) as outgoing,
                    ):
                        tail = b""
                        while chunk := incoming.read(256 * 1024):
                            checkpoint()
                            if not xml:
                                outgoing.write(chunk)
                                continue
                            # Replacements have the same UUID/path byte length.
                            # Retain enough tail to match a URL crossing reads.
                            value = links.replace(tail + chunk)
                            split = max(0, len(value) - 256)
                            outgoing.write(value[:split])
                            tail = value[split:]
                        if tail:
                            outgoing.write(links.replace(tail))
        size = temporary.tell()
        temporary.seek(0)
        with io.BufferedReader(CheckedFile(temporary, checkpoint), CHUNK_BYTES) as stream:
            result = storage.put(target_key, stream, content_type=content_type)
        return verify_upload(storage, target_key, result, size)
