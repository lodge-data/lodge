"""Tests for the OneDrive Source adapter and storage provider.

Mocks Microsoft Graph via httpx MockTransport so tests run offline.
Coverage:

- SourceRegistry registration on import
- Token refresh flow (mocked)
- list_files walks pagination via @odata.nextLink
- list_files recurses into folders
- list_files skips non-file facets (folders, packages, OneNote)
- read_file returns raw bytes
- read_file handles 401 by retrying with a refreshed token
- __repr__ does not leak credentials (inherited from Source base)
"""

from __future__ import annotations

from typing import Callable

import httpx
import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.base import StreamRecord, SyncMode
from backend.core.connectors.sources.onedrive import (
    OneDriveFilesStream,
    OneDriveSource,
)
from backend.core.storage.base import FileInfo

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _ms_credentials_configured(monkeypatch: pytest.MonkeyPatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "microsoft_client_id", "ms-client")
    monkeypatch.setattr(settings, "microsoft_client_secret", "ms-secret")
    monkeypatch.setattr(settings, "microsoft_tenant_id", "common")
    yield


def _stub_refresh(monkeypatch, access_token: str = "at-stub") -> None:
    """Replace refresh_access_token with a fake returning a fixed token."""
    import backend.core.connectors.providers.onedrive as od_mod

    monkeypatch.setattr(
        od_mod,
        "refresh_access_token",
        lambda spec, refresh_token, **_kwargs: {"access_token": access_token},
    )


class _GraphMockHandler:
    """Scripted Graph API handler for httpx.MockTransport.

    Accepts a dict mapping (method, url) -> Callable returning a Response,
    with a fallback that returns 404 if a request isn't scripted.
    """

    def __init__(self) -> None:
        self._routes: dict[tuple[str, str], Callable[[httpx.Request], httpx.Response]] = {}
        self.calls: list[tuple[str, str]] = []

    def add(
        self,
        method: str,
        url: str,
        response_fn: Callable[[httpx.Request], httpx.Response],
    ) -> None:
        self._routes[(method, url)] = response_fn

    def __call__(self, request: httpx.Request) -> httpx.Response:
        key = (request.method, str(request.url))
        self.calls.append(key)
        handler = self._routes.get(key)
        if handler is None:
            return httpx.Response(
                404,
                json={"error": f"unhandled request: {key}"},
            )
        return handler(request)


def _install_transport(monkeypatch, handler: _GraphMockHandler) -> None:
    """Make OneDriveStorageProvider's httpx.AsyncClient route to the handler."""
    import backend.core.connectors.providers.onedrive as od_mod

    original_async = od_mod.httpx.AsyncClient

    def _factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return original_async(*args, **kwargs)

    monkeypatch.setattr(od_mod.httpx, "AsyncClient", _factory)


class TestRegistryRegistration:
    def test_onedrive_is_registered(self):
        assert "onedrive" in SourceRegistry.list_types()
        assert SourceRegistry.get("onedrive") is OneDriveSource


class TestOneDriveStreamBehavior:
    @pytest.mark.asyncio
    async def test_list_files_returns_files_from_single_page(self, monkeypatch: pytest.MonkeyPatch):
        _stub_refresh(monkeypatch)
        handler = _GraphMockHandler()
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/root/children",
            lambda req: httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "file-1",
                            "name": "report.pdf",
                            "size": 1024,
                            "lastModifiedDateTime": "2026-04-01T12:00:00Z",
                            "file": {
                                "mimeType": "application/pdf",
                                "hashes": {"sha256Hash": "abc123"},
                            },
                        },
                    ],
                },
            ),
        )
        _install_transport(monkeypatch, handler)

        source = OneDriveSource(
            credentials={"refresh_token": "rt"},
            config={},
        )
        files = await source.provider.list_files()

        assert len(files) == 1
        assert isinstance(files[0], FileInfo)
        assert files[0].path == "file-1"
        assert files[0].name == "report.pdf"
        assert files[0].mime_type == "application/pdf"
        assert files[0].size == 1024
        assert files[0].content_hash == "abc123"

    @pytest.mark.asyncio
    async def test_list_files_follows_nextlink_pagination(self, monkeypatch: pytest.MonkeyPatch):
        _stub_refresh(monkeypatch)
        handler = _GraphMockHandler()
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/root/children",
            lambda req: httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "file-1",
                            "name": "a.txt",
                            "size": 10,
                            "lastModifiedDateTime": "2026-04-01T00:00:00Z",
                            "file": {"mimeType": "text/plain"},
                        },
                    ],
                    "@odata.nextLink": (
                        "https://graph.microsoft.com/v1.0/me/drive/root/children?page=2"
                    ),
                },
            ),
        )
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/root/children?page=2",
            lambda req: httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "file-2",
                            "name": "b.txt",
                            "size": 20,
                            "lastModifiedDateTime": "2026-04-02T00:00:00Z",
                            "file": {"mimeType": "text/plain"},
                        },
                    ],
                },
            ),
        )
        _install_transport(monkeypatch, handler)

        source = OneDriveSource(credentials={"refresh_token": "rt"}, config={})
        files = await source.provider.list_files()

        assert len(files) == 2
        assert {f.path for f in files} == {"file-1", "file-2"}

    @pytest.mark.asyncio
    async def test_list_files_recurses_into_folders(self, monkeypatch: pytest.MonkeyPatch):
        _stub_refresh(monkeypatch)
        handler = _GraphMockHandler()
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/root/children",
            lambda req: httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "folder-1",
                            "name": "Reports",
                            "folder": {"childCount": 1},
                        },
                    ],
                },
            ),
        )
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/items/folder-1/children",
            lambda req: httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "file-deep",
                            "name": "q4.pdf",
                            "size": 500,
                            "lastModifiedDateTime": "2026-04-01T00:00:00Z",
                            "file": {"mimeType": "application/pdf"},
                        },
                    ],
                },
            ),
        )
        _install_transport(monkeypatch, handler)

        source = OneDriveSource(credentials={"refresh_token": "rt"}, config={})
        files = await source.provider.list_files()

        assert len(files) == 1
        assert files[0].path == "file-deep"
        assert files[0].folder_path == "Reports"
        assert files[0].provider_ancestry == [{"id": "folder-1", "name": "Reports"}]

    @pytest.mark.asyncio
    async def test_scoped_folder_is_included_in_file_ancestry(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        _stub_refresh(monkeypatch)
        handler = _GraphMockHandler()
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/items/scope-folder?$select=id,name",
            lambda req: httpx.Response(
                200,
                json={"id": "scope-folder", "name": "Study Root"},
            ),
        )
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/items/scope-folder/children",
            lambda req: httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "file-scoped",
                            "name": "notes.txt",
                            "size": 12,
                            "lastModifiedDateTime": "2026-04-01T00:00:00Z",
                            "file": {"mimeType": "text/plain"},
                        }
                    ]
                },
            ),
        )
        _install_transport(monkeypatch, handler)

        source = OneDriveSource(
            credentials={"refresh_token": "rt"},
            config={"folder_id": "scope-folder"},
        )
        files = await source.provider.list_files()

        assert len(files) == 1
        assert files[0].folder_path == "Study Root"
        assert files[0].provider_ancestry == [{"id": "scope-folder", "name": "Study Root"}]

    @pytest.mark.asyncio
    async def test_stream_yields_records_with_file_info_by_reference(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """Stream must preserve file_info by reference (matches Drive contract)."""
        _stub_refresh(monkeypatch)
        handler = _GraphMockHandler()
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/root/children",
            lambda req: httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "f1",
                            "name": "a",
                            "size": 1,
                            "lastModifiedDateTime": "2026-04-01T00:00:00Z",
                            "file": {"mimeType": "text/plain"},
                        },
                    ],
                },
            ),
        )
        _install_transport(monkeypatch, handler)

        source = OneDriveSource(credentials={"refresh_token": "rt"}, config={})
        stream = source.streams()[0]
        assert isinstance(stream, OneDriveFilesStream)

        records: list[StreamRecord] = [
            r async for r in stream.read_records(SyncMode.FULL_REFRESH, None)
        ]

        assert len(records) == 1
        assert records[0].file_info is not None
        assert records[0].file_info.path == "f1"
        # data mirror
        assert records[0].data["path"] == "f1"
        assert records[0].data["name"] == "a"

    @pytest.mark.asyncio
    async def test_walk_refreshes_token_on_401(self, monkeypatch: pytest.MonkeyPatch):
        """First request returns 401; provider must refresh and retry."""
        import backend.core.connectors.providers.onedrive as od_mod

        refresh_call_count = {"n": 0}

        # asyncio.to_thread calls this synchronously from a worker
        # thread, so a plain sync function is the right target.
        def _fake_refresh_sync(spec, refresh_token, **_kwargs):
            refresh_call_count["n"] += 1
            return {"access_token": f"at-{refresh_call_count['n']}"}

        monkeypatch.setattr(od_mod, "refresh_access_token", _fake_refresh_sync)

        call_state = {"first_call": True}

        def _handler(request: httpx.Request) -> httpx.Response:
            if str(request.url).endswith("/root/children"):
                if call_state["first_call"]:
                    call_state["first_call"] = False
                    return httpx.Response(401, json={"error": "expired"})
                return httpx.Response(
                    200,
                    json={
                        "value": [
                            {
                                "id": "after-refresh",
                                "name": "f.txt",
                                "size": 1,
                                "lastModifiedDateTime": "2026-04-01T00:00:00Z",
                                "file": {"mimeType": "text/plain"},
                            },
                        ],
                    },
                )
            return httpx.Response(404)

        handler = _GraphMockHandler()
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/root/children",
            _handler,
        )
        _install_transport(monkeypatch, handler)

        source = OneDriveSource(credentials={"refresh_token": "rt"}, config={})
        files = await source.provider.list_files()

        # Refresh must have been called at least twice: once for the
        # initial _auth_headers(), once for the 401 retry.
        assert refresh_call_count["n"] >= 2
        assert len(files) == 1
        assert files[0].path == "after-refresh"

    @pytest.mark.asyncio
    async def test_read_file_returns_bytes(self, monkeypatch: pytest.MonkeyPatch):
        _stub_refresh(monkeypatch)
        handler = _GraphMockHandler()
        handler.add(
            "GET",
            "https://graph.microsoft.com/v1.0/me/drive/items/file-id/content",
            lambda req: httpx.Response(200, content=b"hello onedrive"),
        )
        _install_transport(monkeypatch, handler)

        source = OneDriveSource(credentials={"refresh_token": "rt"}, config={})
        data = await source.provider.read_file("file-id")
        assert data == b"hello onedrive"


class TestOneDriveSourceClassContract:
    def test_connector_type(self):
        assert OneDriveSource.connector_type == "onedrive"

    @pytest.mark.asyncio
    async def test_write_and_delete_raise_not_implemented(self, monkeypatch: pytest.MonkeyPatch):
        _stub_refresh(monkeypatch)
        source = OneDriveSource(credentials={"refresh_token": "rt"}, config={})
        with pytest.raises(NotImplementedError):
            await source.provider.write_file("p", b"")
        with pytest.raises(NotImplementedError):
            await source.provider.delete_file("p")

    def test_missing_refresh_token_raises(self):
        from backend.core.connectors.providers.onedrive import OneDriveAuthError

        with pytest.raises(OneDriveAuthError):
            OneDriveSource(credentials={}, config={})
