"""Client core: auth, base URL, timeout, and the namespace accessors.

Why httpx and not requests: one client serves sync and async, it is typed
first-class, and the backend uses it too, so a consumer that already pulls in
the backend adds no dependency.
"""

from __future__ import annotations

import json
import mimetypes
import time
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import httpx

from lodge_sdk.errors import ApiError
from lodge_sdk.http_resilience import (
    CachedResponse,
    ResponseCache,
    RetryPolicy,
    may_retry,
    request_key,
)

if TYPE_CHECKING:
    from lodge_sdk.access import Access
    from lodge_sdk.assets import AssetReads
    from lodge_sdk.network import NetworkReads
    from lodge_sdk.ontology import OntologyReads
    from lodge_sdk.operations import Operations
    from lodge_sdk.summary_retry import SummaryRetryPolicy

_DEFAULT_TIMEOUT_SECONDS = 65.0  # past nginx's 60 s, so the server's 503/504 arrives first
_DEFAULT_ETAG_CACHE_SIZE = 256

#: Statuses a byte-valued read answers with rather than fails on: 202 while a
#: network projection is still building, 304 against a caller's ETag, and 404
#: for an entity that simply has no avatar.
_BINARY_CONTROL_STATUSES = frozenset({202, 304, 404})


@dataclass(frozen=True)
class BinaryResponse:
    """A response the server sends as bytes rather than JSON.

    The status is carried rather than raised for the three control statuses
    above, so the reading module can treat them as the ordinary answers they
    are. Mirrors the TypeScript ``BinaryResponse``.
    """

    status: int
    content: bytes
    content_type: str
    headers: dict[str, Optional[str]]


class LodgeWarning(UserWarning):
    """Lodge accepted a request and says the result has a problem worth fixing."""


class LodgeClient:
    """Sync client for the Lodge HTTP API.

    Constructed once per host and reused across requests. Wraps
    an ``httpx.Client`` so connection pooling + keep-alive carry
    across calls; close it explicitly via ``client.close()`` or
    use the context-manager form.

    The low-level ``request/get/post/...`` shortcuts are exposed
    deliberately, so a caller can reach an endpoint the namespace
    modules do not cover yet — at the cost of typing.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: Optional[str] = None,
        tenant_id: Optional[str] = None,
        project_branch_id: Optional[str] = None,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        transport: Optional[httpx.BaseTransport] = None,
        retry: Optional[RetryPolicy] = None,
        etag_cache_size: int = _DEFAULT_ETAG_CACHE_SIZE,
    ) -> None:
        """``retry`` bounds how a 429/503 with ``Retry-After`` is waited out;
        ``etag_cache_size`` is how many ETag-validated responses are kept for
        ``If-None-Match`` revalidation (0 turns it off). See ``http_resilience``."""
        if not base_url:
            raise ValueError("base_url is required")
        # Strip trailing slashes so per-call path composition stays
        # predictable.
        base_url = base_url.rstrip("/")

        headers: dict[str, str] = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if tenant_id:
            headers["X-Tenant-Id"] = tenant_id
        if project_branch_id:
            headers["X-Lodge-Branch-Id"] = project_branch_id

        self._http = httpx.Client(
            base_url=base_url,
            headers=headers,
            timeout=timeout_seconds,
            transport=transport,
        )
        self._base_url = base_url
        self._api_key = api_key
        self._tenant_id = tenant_id
        self._project_branch_id = project_branch_id
        self._retry = retry or RetryPolicy()
        self._responses = ResponseCache(etag_cache_size)

    @property
    def base_url(self) -> str:
        return self._base_url

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "LodgeClient":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[Any] = None,
        headers: Optional[dict[str, str]] = None,
        data: Optional[dict[str, Any]] = None,
        files: Optional[dict[str, Any]] = None,
        retry: bool = True,
        read: bool = False,
        deduplicated: bool = False,
    ) -> Any:
        """Low-level call. Returns the parsed JSON for 2xx responses
        (or ``None`` on 204), raises :class:`ApiError` on 4xx/5xx.

        Path is appended to ``base_url`` — pass ``"/api/projects"``,
        not the full URL. The namespace modules use this same
        helper so the auth + base-URL config flows through one
        chokepoint. ``retry=False`` leaves a 429/503 to a caller that
        waits it out under its own policy (summary reads). ``read`` and
        ``deduplicated`` mark a request whose 503 is safe to retry (:func:`may_retry`).
        """
        merged_headers: dict[str, str] = {}
        if headers:
            merged_headers.update(headers)

        if json_body is not None and (data is not None or files is not None):
            raise ValueError("json_body cannot be combined with multipart data or files")
        response = self._send(
            method,
            path,
            params=params,
            json_body=json_body,
            data=data,
            files=files,
            headers=merged_headers,
            retry=retry,
            read=read,
            deduplicated=deduplicated,
        )

        if response.status_code == 204:
            return None

        body: Any = None
        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            try:
                body = response.json()
            except json.JSONDecodeError:
                body = None
        else:
            body = response.text

        if response.is_success:
            if path.startswith("/api/transforms") and isinstance(body, dict):
                # Lodge saved it anyway, so nothing else would tell the author.
                for message in body.get("warnings") or []:
                    warnings.warn(str(message), LodgeWarning, stacklevel=3)
            return body
        raise ApiError(
            response.status_code,
            f"{method} {path} -> {response.status_code}",
            body,
            response.headers.get("retry-after"),
        )

    def request_binary(
        self,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
    ) -> BinaryResponse:
        """Read a byte-valued route.

        Unlike :meth:`request` this does not raise for the control statuses,
        because on these routes they are answers: the caller's module decides
        what a 202 or a 404 means. Every other non-2xx is still an
        :class:`ApiError`.
        """
        response = self._send(
            "GET", path, params=params, headers={"Accept": "application/octet-stream"}
        )

        if not response.is_success and response.status_code not in _BINARY_CONTROL_STATUSES:
            raise ApiError(
                response.status_code,
                f"GET {path} -> {response.status_code}",
                response.text,
                response.headers.get("retry-after"),
            )
        return BinaryResponse(
            status=response.status_code,
            content=response.content,
            content_type=response.headers.get("content-type", ""),
            headers={k.lower(): v for k, v in response.headers.items()},
        )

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
        """One call: revalidated against a remembered ETag, retried as the server asks."""

        query = {k: v for k, v in (params or {}).items() if v is not None}
        request_headers = dict(headers or {})
        accept = request_headers.get("Accept", "application/json")
        key = (
            request_key(method, path, query, json_body, accept)
            if self._responses.enabled and data is None and files is None
            else None
        )
        cached = self._responses.get(key) if key is not None else None
        if cached is not None:
            request_headers["If-None-Match"] = cached.etag
        attempt = 0
        while True:
            try:
                response = self._http.request(
                    method,
                    path,
                    params=query,
                    json=json_body,
                    data=data,
                    files=files,
                    headers=request_headers,
                )
            except httpx.TimeoutException as exc:
                raise ApiError(504, f"Request to {method} {path} timed out: {exc}", None) from exc
            if not may_retry(response.status_code, method, read=read, deduplicated=deduplicated):
                break
            attempt += 1
            delay = (
                self._retry.delay(response.headers.get("retry-after"), attempt) if retry else None
            )
            if delay is None:
                break
            time.sleep(delay)
        if response.status_code == 304 and cached is not None:
            return httpx.Response(
                cached.status,
                content=cached.content,
                headers=cached.headers,
                request=response.request,
            )
        etag = response.headers.get("etag")
        if key is not None and etag and response.is_success:
            self._responses.put(
                key,
                CachedResponse(
                    etag=etag,
                    status=response.status_code,
                    content=response.content,
                    # ``content`` is already decoded, so the encoding headers
                    # no longer describe it.
                    headers={
                        k.lower(): v
                        for k, v in response.headers.items()
                        if k.lower() not in {"content-encoding", "content-length"}
                    },
                ),
            )
        return response

    def operations(self, project_id: str) -> "Operations":
        """Operation reads and writes scoped to one project."""
        from lodge_sdk.operations import Operations

        return Operations(self, project_id)

    def access(self, project_id: str) -> "Access":
        """Access setup, drafted access changes and who sees what, for one project.

        Drafts wait for a person to approve them in Lodge.
        """
        from lodge_sdk.access import Access

        return Access(self, project_id)

    def assets(self, project_id: str) -> "AssetReads":
        """Lineage, citations, evidence, search, previews, avatars, files."""
        from lodge_sdk.assets import AssetReads

        return AssetReads(self, project_id)

    def network(self, project_id: str) -> "NetworkReads":
        """The packed network graph."""
        from lodge_sdk.network import NetworkReads

        return NetworkReads(self, project_id)

    def ontology(
        self, project_id: str, *, summary_retry: Optional["SummaryRetryPolicy"] = None
    ) -> "OntologyReads":
        """Bounded ontology reads scoped to one project.

        The same methods App Workspace code calls from ``@lodge/sdk``, so a
        workflow moves between the two without changing its data access.
        Summary reads retry a retryable refusal (a projection still warming
        up, a busy summary lane) on their own; ``summary_retry`` tunes that.
        """
        from lodge_sdk.ontology import OntologyReads

        return OntologyReads(self, project_id, summary_retry=summary_retry)

    # ------------------------------------------------------------------
    # Verb shortcuts
    # ------------------------------------------------------------------

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> Any:
        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> Any:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> Any:
        return self.request("DELETE", path, **kwargs)

    def upload_project_file(
        self,
        project_id: str,
        path: str | Path,
        *,
        content_type: Optional[str] = None,
    ) -> Any:
        """Upload a complete file as a governed branch-scoped File asset."""
        source = Path(path)
        if not source.is_file():
            raise ValueError(f"file does not exist: {source}")
        media_type = content_type
        if media_type is None and source.suffix.lower() == ".glb":
            media_type = "model/gltf-binary"
        media_type = media_type or mimetypes.guess_type(source.name)[0]
        media_type = media_type or "application/octet-stream"
        with source.open("rb") as payload:
            return self.post(
                f"/api/projects/{project_id}/files/upload",
                files={"file": (source.name, payload, media_type)},
            )

    def list_ontology_entities(
        self,
        project_id: str,
        *,
        entity_type: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
    ) -> Any:
        """Summary rows of branch-visible entities, by position.

        A thin alias over ``ontology(project_id).list_entities(view="summary")``
        kept for callers that only need identity rows.
        """
        return self.ontology(project_id).list_entities(
            entity_type=entity_type, limit=limit, offset=offset, view="summary"
        )["items"]

    def create_ontology_entity(
        self,
        project_id: str,
        *,
        entity_type: str,
        canonical_name: str,
        properties: Optional[dict[str, Any]] = None,
        context_summary: str = "",
    ) -> Any:
        """Materialize one entity through Lodge's governed manual projection."""
        return self.post(
            "/api/ontology/entities",
            json_body={
                "project_id": project_id,
                "entity_type": entity_type,
                "canonical_name": canonical_name,
                "properties": properties or {},
                "context_summary": context_summary,
            },
        )

    def create_ontology_relationship(
        self,
        project_id: str,
        *,
        from_entity_id: str,
        to_entity_id: str,
        relationship_type: str,
        properties: Optional[dict[str, Any]] = None,
        valid_from: Optional[str] = None,
        valid_to: Optional[str] = None,
    ) -> Any:
        """Create a native relationship, including its optional validity interval."""
        return self.post(
            "/api/ontology/relationships",
            json_body={
                "project_id": project_id,
                "from_entity_id": from_entity_id,
                "to_entity_id": to_entity_id,
                "relationship_type": relationship_type,
                "properties": properties or {},
                "valid_from": valid_from,
                "valid_to": valid_to,
            },
        )

    def insert_entity_timeseries_observations(
        self,
        project_id: str,
        *,
        entity_id: str,
        property_name: str,
        observations: list[dict[str, Any]],
    ) -> Any:
        """Insert sparse native point or interval observations without a DataTable."""
        if not observations:
            raise ValueError("observations cannot be empty")
        return self.post(
            f"/api/ontology/entities/{entity_id}/timeseries/{property_name}/observations",
            json_body={"project_id": project_id, "observations": observations},
        )

    def create_ontology_type(
        self,
        project_id: str,
        *,
        name: str,
        display_name: str,
        description: str,
        properties: Optional[list[dict[str, Any]]] = None,
    ) -> Any:
        """Create one project ontology type through the schema boundary."""
        return self.post(
            "/api/admin/entity-types",
            json_body={
                "project_id": project_id,
                "name": name,
                "display_name": display_name,
                "description": description,
                "properties": properties or [],
            },
        )

    def create_spatial_reconstruction(
        self,
        model_id: str,
        *,
        revision_name: str,
        entities: list[dict[str, Any]],
    ) -> Any:
        """Create one immutable reconstruction revision from entity geometry."""
        if not revision_name.strip():
            raise ValueError("revision_name is required")
        if not entities:
            raise ValueError("entities cannot be empty")
        return self.post(
            f"/api/network/site-models/{model_id}/reconstruction-revisions",
            json_body={"revision_name": revision_name, "entities": entities},
        )


__all__ = ["LodgeClient"]
