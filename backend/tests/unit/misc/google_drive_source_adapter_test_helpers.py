from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.core.storage.base import FileInfo


def fake_file(path: str, name: str = "fake.txt") -> FileInfo:
    return FileInfo(
        path=path,
        name=name,
        size=1024,
        modified_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
        mime_type="text/plain",
    )


class FakeDriveProvider:
    """Stand-in for GoogleDriveStorageProvider that returns a fixed list."""

    def __init__(self, files: list[FileInfo]) -> None:
        self._files = files
        self.list_calls = 0

    async def list_files(self) -> list[FileInfo]:
        self.list_calls += 1
        return list(self._files)


class StreamingFakeDriveProvider(FakeDriveProvider):
    def __init__(self, files: list[FileInfo]) -> None:
        super().__init__(files)
        self.iter_calls = 0

    async def iter_files(self, **_kwargs: Any):
        self.iter_calls += 1
        for file_info in self._files:
            yield file_info


class FakeDriveRequest:
    def __init__(self, response: dict[str, Any], payload: bytes = b"") -> None:
        self._response = response
        self.payload = payload

    def execute(self) -> dict[str, Any]:
        return self._response


class FakeDriveFilesResource:
    def __init__(
        self,
        pages_by_query: dict[str, dict[str, Any]],
        folder_metadata: dict[str, dict[str, Any]],
    ) -> None:
        self.pages_by_query = pages_by_query
        self.folder_metadata = folder_metadata
        self.list_calls: list[dict[str, Any]] = []
        self.get_calls: list[str] = []
        self.export_calls: list[dict[str, Any]] = []
        self.media_calls: list[dict[str, Any]] = []

    def list(self, **kwargs: Any) -> FakeDriveRequest:
        self.list_calls.append(kwargs)
        query = kwargs["q"]
        page_token = kwargs.get("pageToken")
        key = f"{query} page:{page_token}" if page_token else query
        return FakeDriveRequest(self.pages_by_query.get(key, {"files": []}))

    def get(self, **kwargs: Any) -> FakeDriveRequest:
        file_id = kwargs["fileId"]
        self.get_calls.append(file_id)
        return FakeDriveRequest(self.folder_metadata[file_id])

    def export_media(self, **kwargs: Any) -> FakeDriveRequest:
        self.export_calls.append(kwargs)
        return FakeDriveRequest({}, payload=b"exported-office-bytes")

    def get_media(self, **kwargs: Any) -> FakeDriveRequest:
        self.media_calls.append(kwargs)
        return FakeDriveRequest({}, payload=b"raw-file-bytes")


class FakeDriveService:
    def __init__(
        self,
        pages_by_query: dict[str, dict[str, Any]],
        folder_metadata: dict[str, dict[str, Any]],
    ) -> None:
        self.files_resource = FakeDriveFilesResource(pages_by_query, folder_metadata)

    def files(self) -> FakeDriveFilesResource:
        return self.files_resource
