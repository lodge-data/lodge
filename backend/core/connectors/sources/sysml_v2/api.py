"""Paged reads from a SysML v2 Systems Modeling API server.

Every request goes through the egress guard (``lodge_egress``
with the public-host authorizer), which refuses private addresses, checks the
connected peer, and re-authorizes each redirect hop. The response headers are
needed for paging (the API announces the next page in a ``Link`` header), so
this calls the guard's ``fetch`` directly rather than the body-only helper.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, Optional
from urllib.parse import quote, urljoin, urlsplit

import anyio
import httpx
from lodge_egress import fetch as _egress_fetch
from lodge_egress import is_public_http_url

MAX_PAGE_BYTES = 128 * 1024 * 1024
MAX_PAGES = 100_000
REQUEST_TIMEOUT_SECONDS = 60.0
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_ATTEMPTS = 3
_LINK_NEXT = re.compile(r"<([^>]*)>\s*;[^,<]*\brel\s*=\s*\"?next\"?", re.IGNORECASE)


class SysmlApiError(RuntimeError):
    """The server answered with an error status."""

    def __init__(self, status: int, url: str) -> None:
        super().__init__(f"SysML v2 API returned HTTP {status} for {url}")
        self.status = status


class SysmlDataError(ValueError):
    """The server (or file) answered with something that is not SysML v2 JSON."""


async def _sleep(seconds: float) -> None:
    await anyio.sleep(seconds)


def next_link(headers: dict[str, str], current_url: str) -> Optional[str]:
    """The ``rel="next"`` target of a ``Link`` header, resolved against the request."""

    value = next((v for k, v in headers.items() if k.lower() == "link"), None)
    if not value:
        return None
    match = _LINK_NEXT.search(value)
    return urljoin(current_url, match.group(1)) if match else None


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or (443 if scheme == "https" else 80)


class SysmlApiClient:
    def __init__(
        self,
        base_url: str,
        token: Optional[str],
        *,
        page_size: int,
        is_cancelled: Callable[[], bool] = lambda: False,
    ) -> None:
        self._base = base_url
        self._page_size = page_size
        self._is_cancelled = is_cancelled
        self._headers = {"Accept": "application/json"}
        self._credential_host = (urlsplit(base_url).hostname or "").lower() if token else None
        if token:
            self._headers["Authorization"] = f"Bearer {token}"

    def project_url(self, project_id: str) -> str:
        return f"{self._base}/projects/{quote(project_id, safe='')}"

    def authorize(self, url: str) -> bool:
        """Whether a request, or a redirect hop, may go to ``url``.

        The egress guard re-sends the request headers on every redirect hop and
        only asks this whether the hop's host is allowed. With a bearer token
        configured, a hop to any other host would hand that host the token, so
        only the configured host is allowed then.
        """

        if not is_public_http_url(url):
            return False
        if self._credential_host is None:
            return True
        return (urlsplit(url).hostname or "").lower() == self._credential_host

    def _fetch_once(self, url: str) -> Any:
        return _egress_fetch(
            url,
            authorizer=self.authorize,
            headers=self._headers,
            timeout_seconds=REQUEST_TIMEOUT_SECONDS,
            max_bytes=MAX_PAGE_BYTES,
        )

    async def get(self, url: str) -> tuple[Any, dict[str, str]]:
        """GET ``url`` through the guard; return parsed JSON and headers."""

        for attempt in range(1, _ATTEMPTS + 1):
            try:
                result = await anyio.to_thread.run_sync(self._fetch_once, url)
            except httpx.TransportError:
                if attempt == _ATTEMPTS:
                    raise
                await _sleep(float(attempt))
                continue
            if result.status in _RETRY_STATUSES and attempt < _ATTEMPTS:
                await _sleep(float(attempt))
                continue
            if result.status >= 400:
                raise SysmlApiError(result.status, url)
            if result.truncated:
                raise SysmlDataError(
                    f"response from {url} exceeds the {MAX_PAGE_BYTES} byte page limit; "
                    "lower page_size"
                )
            try:
                return json.loads(result.body), dict(result.headers)
            except ValueError as exc:
                raise SysmlDataError(f"{url} did not answer with JSON: {exc}") from exc
        raise AssertionError("unreachable")  # pragma: no cover

    async def resolve_commit(
        self, project_id: str, commit_id: Optional[str], branch_id: Optional[str]
    ) -> str:
        """The commit to read: the one named, the branch head, or the default branch head."""

        if commit_id:
            return commit_id
        project_url = self.project_url(project_id)
        if not branch_id:
            project, _ = await self.get(project_url)
            default = project.get("defaultBranch") if isinstance(project, dict) else None
            ids = [default.get("@id")] if isinstance(default, dict) else []
            if not ids or not isinstance(ids[0], str):
                raise SysmlDataError(
                    f"project {project_id} has no default branch; set commit_id or branch_id"
                )
            branch_id = ids[0]
        branch, _ = await self.get(f"{project_url}/branches/{quote(branch_id, safe='')}")
        head = branch.get("head") if isinstance(branch, dict) else None
        head_id = head.get("@id") if isinstance(head, dict) else None
        if not isinstance(head_id, str) or not head_id:
            raise SysmlDataError(
                f"branch {branch_id} has no head commit (an empty project); set commit_id"
            )
        return head_id

    async def fetch_elements(self, project_id: str, commit_id: str) -> Optional[list[Any]]:
        """Every element of the commit, following ``Link: rel="next"`` to the last page.

        Returns None when cancelled so the caller never commits a partial model.
        """

        url: Optional[str] = (
            f"{self.project_url(project_id)}/commits/{quote(commit_id, safe='')}/elements"
            f"?page%5Bsize%5D={self._page_size}"
        )
        items: list[Any] = []
        seen: set[str] = set()
        while url is not None:
            if self._is_cancelled():
                return None
            if url in seen or len(seen) >= MAX_PAGES:
                raise SysmlDataError(f"paging did not terminate at {url}")
            seen.add(url)
            payload, headers = await self.get(url)
            if not isinstance(payload, list):
                raise SysmlDataError(
                    f"{url} did not answer with a JSON array of elements "
                    f"(found {type(payload).__name__})"
                )
            items.extend(payload)
            following = next_link(headers, url)
            if following is not None and _origin(following) != _origin(self._base):
                raise SysmlDataError(
                    "the server's next-page link points at a different host than base_url; "
                    "refusing to follow it with credentials"
                )
            url = following
        return items

    def check(self, project_id: str) -> None:
        """Synchronous reachability check of the project through the guard."""

        url = self.project_url(project_id)
        result = self._fetch_once(url)
        if result.status >= 400:
            raise SysmlApiError(result.status, url)


__all__ = [
    "MAX_PAGES",
    "SysmlApiClient",
    "SysmlApiError",
    "SysmlDataError",
    "next_link",
]
