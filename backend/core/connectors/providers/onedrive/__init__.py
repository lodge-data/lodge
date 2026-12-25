"""
OneDrive storage provider backed by Microsoft Graph.

Parallel to `google_drive.py` — implements `StorageProvider` so the
existing ingestion handlers (`DocumentTextHandler`,
`StructuredTableHandler`, `MediaRegisterHandler`) can consume
OneDrive files without any changes. The provider:

1. Holds an encrypted refresh_token (stored in ConnectorConfig).
2. Exchanges it for a short-lived access_token on each sync via
   `backend.core.connectors.oauth.flow.refresh_access_token`.
3. Lists the operator-scoped drive/folder recursively.
4. Downloads file bytes via Graph's `/me/drive/items/{id}/content`
   endpoint, which returns the native format — `.docx`, `.xlsx`,
   `.pdf`, etc. — so no export step is needed (unlike Google Drive,
   which keeps its own app formats).

Unlike Google Drive, Microsoft Graph does not need the client
secret to refresh tokens for public clients. We still use
confidential-client flow (client_secret in the refresh request)
because that's what our app registration is configured for and
it's the simpler default for self-hosted deployments.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import quote

import httpx

from backend.core.connectors.oauth.flow import OAuthFlowError, refresh_access_token
from backend.core.connectors.oauth.providers import ONEDRIVE_OAUTH, TENANT_CLIENT_CREDENTIAL_KEY
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.storage.base import FileInfo, StorageProvider

logger = logging.getLogger(__name__)


_GRAPH_ROOT = "https://graph.microsoft.com/v1.0"

# File entries to skip at listing time. Graph returns folders with
# the `folder` facet and files with the `file` facet; anything with
# neither (e.g. notebook pages) is skipped along with folders.
#
# OneNote notebooks, Forms, and similar Microsoft-only formats don't
# map cleanly onto bytes-in, bytes-out ingestion — skip them rather
# than produce empty documents.
_SKIP_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "application/onenote",
    }
)


class OneDriveAuthError(RuntimeError):
    """Raised when token refresh fails mid-sync."""


class OneDriveStorageProvider(StorageProvider):
    """Read-only OneDrive provider.

    Initialized with a `credentials` dict containing at minimum a
    `refresh_token`. The `config` dict may contain:

    - `folder_id`: scope the sync to a single folder by its Graph item id.
      When absent, the entire user drive is walked from `root`.
    - `drive_id`: bind to a specific drive (personal vs. shared drive).
      When absent, `/me/drive` is used.
    """

    def __init__(
        self,
        credentials: dict[str, Any],
        folder_id: Optional[str] = None,
        drive_id: Optional[str] = None,
    ) -> None:
        if not credentials.get("refresh_token"):
            raise OneDriveAuthError(
                "OneDrive credentials missing refresh_token; reconnect the connector."
            )
        self._refresh_token = credentials["refresh_token"]
        self._client_tenant_id = credentials.get(TENANT_CLIENT_CREDENTIAL_KEY) or None
        self._folder_id = folder_id
        self._drive_id = drive_id
        # Lazy-populated on first call. We could refresh eagerly in
        # __init__, but that would do an extra HTTP round-trip for
        # every sync even when we end up caching an access token.
        self._access_token: Optional[str] = None
        self.account_credentials = None

    # ------------------------------------------------------------------
    # Token lifecycle
    # ------------------------------------------------------------------

    async def _ensure_access_token(self) -> str:
        """Return a valid access token, refreshing via the OAuth module if needed.

        Uses `asyncio.to_thread` to run the synchronous
        `refresh_access_token` (which wraps a blocking `httpx.Client`
        call) off the event loop. Calling it directly from inside an
        `async with httpx.AsyncClient` block would freeze the loop
        for up to 30 seconds per the token endpoint's timeout.
        """
        if self._access_token:
            return self._access_token
        try:
            resp = await asyncio.to_thread(
                refresh_access_token,
                ONEDRIVE_OAUTH,
                self._refresh_token,
                tenant_id=self._client_tenant_id,
            )
        except OAuthFlowError as exc:
            raise OneDriveAuthError(f"Failed to refresh OneDrive access token: {exc}") from exc
        token = resp.get("access_token")
        if not token:
            raise OneDriveAuthError("OneDrive token refresh returned no access_token")
        self._access_token = token
        # Microsoft rotates refresh tokens on some account types; if a
        # new one is returned, keep using it in-process. Persisting
        # rotated tokens back to ConnectorConfig is not done here
        # (it requires a session + encryption round-trip in a hot
        # path); the sync worker's retry on next run would re-request
        # a fresh token via the original stored refresh token anyway.
        new_refresh = resp.get("refresh_token")
        if new_refresh and new_refresh != self._refresh_token:
            logger.warning(
                "OneDrive rotated refresh token; new value held in memory only. "
                "A subsequent process restart will fall back to the original "
                "stored token, which may have been invalidated by the provider. "
                "If syncs start failing with auth errors, re-authorize the connector."
            )
            self._refresh_token = new_refresh
        return token

    async def _auth_headers(self) -> dict[str, str]:
        if self.account_credentials is not None:
            credentials = await asyncio.to_thread(self.account_credentials)
            return {"Authorization": f"Bearer {credentials['access_token']}"}
        return {"Authorization": f"Bearer {await self._ensure_access_token()}"}

    # ------------------------------------------------------------------
    # Graph URL helpers
    # ------------------------------------------------------------------

    def _drive_base(self) -> str:
        """Return the base URL for this provider's drive scope.

        `self._drive_id` is operator-supplied config. Even though the
        API layer validates it against `_FOLDER_ID_RE` (alphanumeric
        + `!_-` only), we `quote(safe="")` here as defense-in-depth
        against any path-traversal bypass through a config_json
        patch endpoint we might add in the future.
        """
        if self._drive_id:
            return f"{_GRAPH_ROOT}/drives/{quote(self._drive_id, safe='')}"
        return f"{_GRAPH_ROOT}/me/drive"

    def _children_url(self, item_id: str) -> str:
        """Return the URL to list children of a given item (folder)."""
        if item_id == "root":
            return f"{self._drive_base()}/root/children"
        return f"{self._drive_base()}/items/{quote(item_id, safe='')}/children"

    def _content_url(self, item_id: str) -> str:
        """Return the URL to fetch file content by item id."""
        return f"{self._drive_base()}/items/{quote(item_id, safe='')}/content"

    # ------------------------------------------------------------------
    # StorageProvider interface
    # ------------------------------------------------------------------

    async def list_files(
        self,
        prefix: str = "",
        extensions: Optional[list[str]] = None,
    ) -> list[FileInfo]:
        """Walk the configured scope and return every non-folder file."""
        del prefix, extensions  # unused; scope comes from folder_id/drive_id
        start_item = self._folder_id or "root"
        files: list[FileInfo] = []
        headers = await self._auth_headers()
        async with httpx.AsyncClient(timeout=60.0, headers=headers) as client:
            ancestry = await self._scope_ancestry(client, start_item)
            await self._walk(client, start_item, files, ancestry=ancestry)
        logger.info("OneDrive list_files returned %d files", len(files))
        return files

    async def _scope_ancestry(
        self,
        client: httpx.AsyncClient,
        item_id: str,
    ) -> list[dict[str, str]]:
        if item_id == "root":
            return []
        url = f"{self._drive_base()}/items/{quote(item_id, safe='')}?$select=id,name"
        response = await async_httpx_request_with_retries(client, "GET", url)
        if response.status_code == 401:
            self._access_token = None
            client.headers.update(await self._auth_headers())
            response = await async_httpx_request_with_retries(client, "GET", url)
        if response.is_error:
            logger.warning(
                "Could not resolve OneDrive folder ancestry for %s: %s",
                item_id,
                response.text[:300],
            )
            return []
        body = response.json()
        return [{"id": str(body.get("id") or item_id), "name": str(body.get("name") or item_id)}]

    async def _walk(
        self,
        client: httpx.AsyncClient,
        item_id: str,
        out: list[FileInfo],
        *,
        ancestry: list[dict[str, str]],
    ) -> None:
        """Depth-first walk starting from `item_id`, appending file entries."""
        url: Optional[str] = self._children_url(item_id)
        while url:
            response = await async_httpx_request_with_retries(client, "GET", url)
            if response.status_code == 401:
                # Access token may have expired mid-walk. Refresh once
                # and retry the same URL before bailing.
                self._access_token = None
                client.headers.update(await self._auth_headers())
                response = await async_httpx_request_with_retries(client, "GET", url)
            response.raise_for_status()
            body = response.json()
            for entry in body.get("value", []):
                await self._process_entry(client, entry, out, ancestry=ancestry)
            url = body.get("@odata.nextLink")

    async def _process_entry(
        self,
        client: httpx.AsyncClient,
        entry: dict[str, Any],
        out: list[FileInfo],
        *,
        ancestry: list[dict[str, str]],
    ) -> None:
        """Either recurse into a folder or append a FileInfo for a file."""
        if "folder" in entry:
            child_id = entry.get("id")
            if child_id:
                child_ancestry = [
                    *ancestry,
                    {
                        "id": str(child_id),
                        "name": str(entry.get("name") or child_id),
                    },
                ]
                await self._walk(client, child_id, out, ancestry=child_ancestry)
            return

        if "file" not in entry:
            # Neither file nor folder — notebook, package, etc.
            return

        file_facet = entry["file"]
        mime_type = (file_facet or {}).get("mimeType") or "application/octet-stream"
        if mime_type in _SKIP_CONTENT_TYPES:
            return

        item_id = entry.get("id")
        if not item_id:
            return

        modified_raw = entry.get("lastModifiedDateTime")
        modified = _parse_graph_datetime(modified_raw)
        hashes = file_facet.get("hashes") or {}
        # Prefer SHA-256 (newer field), fall back to quickXorHash which
        # MS returns for personal OneDrive.
        content_hash = hashes.get("sha256Hash") or hashes.get("quickXorHash")

        out.append(
            FileInfo(
                path=item_id,
                name=entry.get("name") or "",
                size=int(entry.get("size") or 0),
                modified_at=modified,
                mime_type=mime_type,
                content_hash=content_hash,
                folder_path="/".join(item["name"] for item in ancestry) or None,
                provider_ancestry=[dict(item) for item in ancestry],
            )
        )

    async def read_file(self, path: str) -> bytes:
        """Download a file's bytes by Graph item id.

        `path` is the Graph item id (what `list_files` put in
        `FileInfo.path`). Graph's content endpoint 302-redirects to
        a signed pre-authed URL; httpx follows redirects by default.
        """
        headers = await self._auth_headers()
        async with httpx.AsyncClient(
            timeout=300.0, headers=headers, follow_redirects=True
        ) as client:
            response = await async_httpx_request_with_retries(
                client,
                "GET",
                self._content_url(path),
            )
            if response.status_code == 401:
                self._access_token = None
                client.headers.update(await self._auth_headers())
                response = await async_httpx_request_with_retries(
                    client,
                    "GET",
                    self._content_url(path),
                )
            response.raise_for_status()
            return response.content

    async def write_file(self, path: str, data: bytes) -> FileInfo:
        raise NotImplementedError("OneDrive connector is read-only")

    async def delete_file(self, path: str) -> bool:
        raise NotImplementedError("OneDrive connector is read-only")

    async def list_changes_since(
        self,
        since: datetime,
        prefix: str = "",
    ) -> list[FileInfo]:
        # The worker's correctness model is full reconcile plus
        # Documents-table dedup. Returning the full scoped listing keeps
        # callers correct even if they ask through the incremental-shaped
        # provider interface.
        _ = since
        return await self.list_files(prefix=prefix)


def _parse_graph_datetime(value: Optional[str]) -> datetime:
    """Parse a Microsoft Graph ISO-8601 timestamp.

    Graph returns values like "2024-10-16T14:51:33.000Z". Python's
    `fromisoformat` handles the naive Z suffix in 3.11+, but we
    defensively normalize to UTC-aware on return.
    """
    if not value:
        return datetime.fromtimestamp(0, tz=timezone.utc)
    try:
        # Python 3.11+ accepts 'Z' directly; earlier versions choke.
        normalized = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return datetime.fromtimestamp(0, tz=timezone.utc)
