"""Read one bounded upload part without spilling its payload onto local disk."""

import hashlib
import io
import re

from fastapi import HTTPException, Request
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

CHUNK_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {
            "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["chunk", "sha256"],
                    "properties": {
                        "chunk": {"type": "string", "format": "binary"},
                        "sha256": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"},
                    },
                },
            },
        },
    },
    "parameters": [
        {
            "name": "X-Lodge-SHA256",
            "in": "header",
            "required": False,
            "description": "Required for application/octet-stream; SHA-256 of this complete part.",
            "schema": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"},
        }
    ],
}


async def read_chunk(request: Request, limit: int) -> tuple[io.BytesIO, int, str, str]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type == "application/octet-stream":
        payload = bytearray()
        async for block in request.stream():
            if len(payload) + len(block) > limit:
                raise HTTPException(413, f"Chunk exceeds {limit} bytes")
            payload.extend(block)
        declared = request.headers.get("x-lodge-sha256", "")
        data = bytes(payload)
    elif content_type == "multipart/form-data":

        class MemoryChunkParser(MultiPartParser):
            spool_max_size = limit + 1
            part_size = 0

            def on_part_begin(self) -> None:
                self.part_size = 0
                super().on_part_begin()

            def on_part_data(self, data: bytes, start: int, end: int) -> None:
                self.part_size += end - start
                part_limit = limit if self._current_part.file is not None else 256
                if self.part_size > part_limit:
                    raise MultiPartException(f"Chunk exceeds {limit} bytes")
                super().on_part_data(data, start, end)

        async def bounded_body():
            total = 0
            async for block in request.stream():
                total += len(block)
                if total > limit + 65_536:
                    raise MultiPartException("Upload part request is too large")
                yield block

        parser = MemoryChunkParser(
            request.headers, bounded_body(), max_files=1, max_fields=1, max_part_size=256
        )
        try:
            form = await parser.parse()
        except MultiPartException as exc:
            raise HTTPException(413, exc.message) from exc
        try:
            chunk = form.get("chunk")
            if not isinstance(chunk, UploadFile) or set(form.keys()) != {"chunk", "sha256"}:
                raise HTTPException(400, "Upload requires one chunk and its SHA-256")
            data = await chunk.read()
            declared = str(form.get("sha256", ""))
        finally:
            await form.close()
    else:
        raise HTTPException(415, "Use application/octet-stream or multipart/form-data")
    if re.fullmatch(r"[0-9a-fA-F]{64}", declared) is None:
        raise HTTPException(400, "A SHA-256 digest is required for each chunk")
    return io.BytesIO(data), len(data), hashlib.sha256(data).hexdigest(), declared.lower()
