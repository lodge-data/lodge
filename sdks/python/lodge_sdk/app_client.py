"""Read a project through an app registered in Lodge, as the app's signed-in user.

For a backend that acts for one of your app's users with that user's own token
(from Supabase, Auth0, Clerk, Firebase, Cognito, or your own identity
provider), rather than with a Lodge API key::

    from lodge_sdk import LodgeAppClient

    with LodgeAppClient(
        base_url="https://lodge.example.com",
        app_id="lapp_...",
        token_provider=lambda force_refresh: session.access_token,
    ) as lodge:
        page = lodge.ontology().list_entities(entity_type="athlete", limit=50)
        viewer = lodge.get_viewer()

``app_id`` is the app's public id (``lapp_...``) or a hosted app's link
(``exapp_...``). When Lodge refuses a token (it expired), ``token_provider`` is
called again with ``force_refresh=True`` and the request is retried once.
Revalidation with ETags and waiting out ``Retry-After`` work as in
:class:`LodgeClient`. A backend holding a Lodge API key uses :class:`LodgeClient`
instead.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Optional

import httpx

from lodge_sdk.client import LodgeClient
from lodge_sdk.http_resilience import RetryPolicy

if TYPE_CHECKING:
    from lodge_sdk.ontology import OntologyReads
    from lodge_sdk.summary_retry import SummaryRetryPolicy

#: Called with ``force_refresh``; returns the user's token, or None when signed out.
TokenProvider = Callable[[bool], Optional[str]]

_APP_ID = re.compile(r"^(?:lapp_[0-9a-f]{32}|exapp_[0-9a-f]{48})$")
_CURRENT = "current"
_PROJECT_ONTOLOGY = f"/api/projects/{_CURRENT}/ontology/"


def public_app_path(app_id: str, path: str) -> str:
    """The public route an ontology or network read maps to; any other path is refused.

    The public path is the signed-in path without its project, so the app's
    project (``current``) is dropped; the server reads the publication's.
    """

    if path.startswith(_PROJECT_ONTOLOGY):
        return f"/api/public-apps/{app_id}/ontology/{path[len(_PROJECT_ONTOLOGY) :]}"
    for family in ("/api/ontology/", "/api/network/"):
        if path.startswith(family):
            return f"/api/public-apps/{app_id}/{path[len('/api/') :]}"
    raise ValueError(f"{path} is not available to an app; apps read the ontology and network only.")


class _AppTransport(LodgeClient):
    """A :class:`LodgeClient` whose requests go to one app's public routes."""

    def __init__(self, *, app_id: str, token_provider: Optional[TokenProvider], **kwargs: Any):
        super().__init__(api_key=None, **kwargs)
        self._app_id = app_id
        self._token_provider = token_provider

    def _token(self, force_refresh: bool) -> Optional[str]:
        if self._token_provider is None:
            return None
        return self._token_provider(force_refresh) or None

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[Any] = None,
        data: Optional[dict[str, Any]] = None,
        files: Optional[dict[str, Any]] = None,
        headers: Optional[dict[str, str]] = None,
        retry: bool = True,
        read: bool = False,
        deduplicated: bool = False,
    ) -> httpx.Response:
        if data is not None or files is not None:
            raise ValueError("An app makes reads only.")
        if not path.startswith(f"/api/public-apps/{self._app_id}/"):
            path = public_app_path(self._app_id, path)
        query = {k: v for k, v in (params or {}).items() if k != "project_id"}

        def attempt(token: Optional[str]) -> httpx.Response:
            sent = dict(headers or {})
            if token:
                sent["Authorization"] = f"Bearer {token}"
            # An app makes reads only: every POST here is a read.
            return super(_AppTransport, self)._send(
                method,
                path,
                params=query,
                json_body=json_body,
                headers=sent,
                retry=retry,
                read=True,
            )

        response = attempt(self._token(False))
        if response.status_code != 401 or self._token_provider is None:
            return response
        fresh = self._token(True)
        return attempt(fresh) if fresh else response


class LodgeAppClient:
    """Reads of one registered app's project, as its signed-in user."""

    def __init__(
        self,
        *,
        base_url: str,
        app_id: str,
        token_provider: Optional[TokenProvider] = None,
        timeout_seconds: float = 65.0,
        transport: Optional[httpx.BaseTransport] = None,
        retry: Optional[RetryPolicy] = None,
        etag_cache_size: int = 256,
    ) -> None:
        if not _APP_ID.fullmatch(app_id):
            raise ValueError("app_id must be an app id (lapp_...) or a link (exapp_...)")
        self._app_id = app_id
        self._http = _AppTransport(
            app_id=app_id,
            token_provider=token_provider,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            transport=transport,
            retry=retry,
            etag_cache_size=etag_cache_size,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "LodgeAppClient":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def ontology(self, *, summary_retry: Optional["SummaryRetryPolicy"] = None) -> "OntologyReads":
        """Bounded ontology reads of the app's project."""
        from lodge_sdk.ontology import OntologyReads

        return OntologyReads(self._http, _CURRENT, summary_retry=summary_retry)

    def get_viewer(self) -> dict[str, Any]:
        """``{"signed_in": True, "subject": ..., "claims": {...}}`` or ``{"signed_in": False}``."""

        viewer = self._http.get(f"/api/public-apps/{self._app_id}/viewer")
        if viewer.get("signed_in") and viewer.get("subject"):
            return {
                "signed_in": True,
                "subject": viewer["subject"],
                "claims": viewer.get("claims", {}),
            }
        return {"signed_in": False}


__all__ = ["LodgeAppClient", "TokenProvider", "public_app_path"]
