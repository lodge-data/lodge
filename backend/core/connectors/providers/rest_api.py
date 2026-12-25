"""Shared transport for token-authenticated provider REST APIs (HubSpot, Salesloft).

One place owns what every such connector must get right: the connection is
looked up inside its project and tenant, the grant for the exact action is
checked before each request, OAuth tokens refresh and rotate under the account
lock, reads honor ``Retry-After`` on HTTP 429 a bounded number of times, writes
are never retried, and every failure keeps the provider's complete response and
support reference. ``rest_tables`` turns the pages these clients read into
keyed Lodge tables.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from sqlmodel import Session

from backend.core.connectors.oauth.flow import OAuthFlowError
from backend.core.connectors.sources.errors import (
    ConnectorError,
    ConnectorErrorKind,
    parse_retry_after,
)
from backend.core.connectors.sources.http_retry import httpx_request_with_retries
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.utils.datetime import parse_iso_instant

logger = logging.getLogger(__name__)

READ_ATTEMPTS = 5
MAX_READ_WAIT_SECONDS = 60.0
TIMEOUT_SECONDS = 30.0


class ProviderApiError(RuntimeError):
    """A provider request failed; keeps the complete response and support reference."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        status_code: int | None = None,
        response: Any = None,
        request_id: str | None = None,
        retry_after: float | None = None,
        kind: ConnectorErrorKind | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.provider = provider
        self.status_code = status_code
        self.response = response
        self.request_id = request_id
        self.retry_after = retry_after

    def diagnostics(self) -> dict[str, Any]:
        return {
            "message": str(self),
            "status_code": self.status_code,
            "request_id": self.request_id,
            "response": self.response,
        }

    def failure_details(self) -> tuple[str, dict[str, Any]]:
        return f"{self.provider}_error", {
            "request_id": self.request_id,
            "status_code": self.status_code,
        }

    def write_error(self) -> ConnectorWriteError:
        return ConnectorWriteError(
            str(self),
            status_code=self.status_code,
            response=self.response,
            provider_details={"request_id": self.request_id},
        )


@dataclass(frozen=True)
class ProviderApi:
    """What differs between providers: origin, support headers, and error text."""

    connector_type: str
    display_name: str
    origin: str
    request_id_headers: tuple[str, ...]
    error_detail: Callable[[Any], str]
    body_request_id: Callable[[Any], str | None] = lambda _body: None

    def fail(self, message: str, **kwargs: Any) -> ProviderApiError:
        return ProviderApiError(message, provider=self.connector_type, **kwargs)


TokenReader = Callable[[str], str]
ClientT = TypeVar("ClientT", bound="ProviderClient")


def source_token_reader(
    api: ProviderApi,
    credentials: dict[str, Any],
    config: dict[str, Any],
    session_factory: Any,
    connector: Any,
) -> TokenReader:
    """A sync's token, refreshed and grant-checked under the account lock per request."""
    from backend.core.connectors.oauth.account_tokens import credential_reader

    reader = credential_reader(session_factory, connector, credentials, config)
    return lambda _action: _token(api, reader())


def unbound_token_reader(api: ProviderApi, credentials: dict[str, Any]) -> TokenReader:
    """The saved token, for a connection check made before the runtime is bound."""
    return lambda _action: _token(api, credentials)


def writer_token_reader(api: ProviderApi, context: WriteContext) -> TokenReader:
    """The connection inside its project, with the grant checked for each write action.

    Every provider writer loads its connection through ``write_connection``, so
    project, tenant, status, grant, and account-refresh rules live in one place.
    """
    from backend.core.connectors.writers.connection import write_connection

    return lambda action: _token(api, write_connection(context, api.connector_type, action).secrets)


def _token(api: ProviderApi, credentials: dict[str, Any]) -> str:
    token = credentials.get("access_token")
    if not isinstance(token, str) or not token:
        raise api.fail(
            f"Reconnect {api.display_name}: the connection has no access token.",
            kind=ConnectorErrorKind.AUTH_REVOKED,
        )
    return token


class ProviderClient:
    """Requests against one provider connection."""

    def __init__(
        self,
        api: ProviderApi,
        token: TokenReader,
        *,
        connector_id: uuid.UUID | None = None,
        project_id: uuid.UUID | None = None,
        tenant_id: uuid.UUID | None = None,
        session_factory: Callable[[], Session] | None = None,
    ) -> None:
        self.api = api
        self.token = token
        self.connector_id = connector_id
        self.project_id = project_id
        self.tenant_id = tenant_id
        self.session_factory = session_factory
        self._http: httpx.Client | None = None

    def http(self) -> httpx.Client:
        """One pooled connection per client, so a sync does not handshake per page."""
        if self._http is None:
            self._http = httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False)
        return self._http

    def close(self) -> None:
        if self._http is not None:
            self._http.close()
            self._http = None

    def pages(self, object_type: str) -> AsyncIterator[list[dict[str, Any]]]:
        """Every record of one object type, a provider page at a time."""
        raise NotImplementedError

    def read(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        """A read: HTTP 429 waits for ``Retry-After`` up to a bounded number of times."""
        return self._send(method, path, params=params, body=body, action="read", write=False)

    def write(
        self,
        method: str,
        path: str,
        *,
        action: str,
        before_write: Callable[[], None] | None,
        params: dict[str, Any] | None = None,
        body: Any = None,
    ) -> Any:
        """One provider write, sent once; the receipt path owns any retry."""
        return self._send(
            method,
            path,
            params=params,
            body=body,
            action=action,
            write=True,
            before_write=before_write,
        )

    def _headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None,
        body: Any,
        action: str,
        write: bool,
        before_write: Callable[[], None] | None = None,
    ) -> Any:
        token = self.token(action)
        if write and before_write is not None:
            before_write()
        url = f"{self.api.origin}{path}"
        headers = self._headers(token)
        client = self.http()
        try:
            if write:
                response = client.request(method, url, params=params, json=body, headers=headers)
            else:
                response = httpx_request_with_retries(
                    client,
                    method,
                    url,
                    max_attempts=READ_ATTEMPTS,
                    max_delay_seconds=MAX_READ_WAIT_SECONDS,
                    params=params,
                    json=body,
                    headers=headers,
                )
        except httpx.RequestError as exc:
            message = f"{self.api.display_name} request did not complete"
            message += (
                "; the write may or may not have been applied. Retry with the same request."
                if write
                else "; retry the sync."
            )
            raise self.api.fail(message) from exc
        return self._parse(response, method=method, path=path, token=token)

    def _parse(self, response: httpx.Response, *, method: str, path: str, token: str) -> Any:
        request_id = next(
            (
                response.headers[name]
                for name in self.api.request_id_headers
                if response.headers.get(name)
            ),
            None,
        )
        logger.info(
            "%s response connector=%s project=%s tenant=%s method=%s path=%s status=%s "
            "request_id=%s",
            self.api.display_name,
            self.connector_id,
            self.project_id,
            self.tenant_id,
            method,
            path,
            response.status_code,
            request_id,
        )
        if response.status_code == 401 and self.connector_id is not None:
            from types import SimpleNamespace

            from backend.core.connectors.security.step_tokens import record_rejected_token

            record_rejected_token(
                SimpleNamespace(
                    id=self.connector_id, project_id=self.project_id, tenant_id=self.tenant_id
                ),
                token,
                session_factory=self.session_factory,
            )
        if response.status_code == 204 or not response.content:
            data: Any = None
        else:
            try:
                data = response.json()
            except ValueError:
                data = {"body": response.text}
                if response.status_code < 300:
                    raise self.api.fail(
                        f"{self.api.display_name} returned an invalid JSON response.",
                        status_code=response.status_code,
                        response=data,
                        request_id=request_id,
                    ) from None
        request_id = request_id or self.api.body_request_id(data)
        if response.status_code >= 300:
            detail = self.api.error_detail(data)
            message = f"{self.api.display_name} rejected the request (HTTP {response.status_code})."
            if detail:
                message += f" {detail}"
            if request_id:
                message += f" Support reference: {request_id}."
            raise self.api.fail(
                message,
                status_code=response.status_code,
                response=data,
                request_id=request_id,
                retry_after=parse_retry_after(response.headers),
            )
        return data


def categorize(exc: BaseException) -> ConnectorError | None:
    """Classify a provider failure, or ``None`` for anything else."""
    if isinstance(exc, OAuthFlowError):
        return ConnectorError.from_kind(ConnectorErrorKind.AUTH_REVOKED, message=str(exc))
    if not isinstance(exc, ProviderApiError):
        return None
    status = exc.status_code
    if exc.kind is not None:
        kind = exc.kind
    elif status == 401:
        kind = ConnectorErrorKind.AUTH_REVOKED
    elif status == 403:
        kind = ConnectorErrorKind.PERMISSION_DRIFT
    elif status == 429:
        kind = ConnectorErrorKind.RATE_LIMITED
    elif status is not None and status >= 500:
        kind = ConnectorErrorKind.UPSTREAM_5XX
    elif status is None:
        kind = ConnectorErrorKind.NETWORK if exc.__cause__ else ConnectorErrorKind.CONFIG_INVALID
    elif 400 <= status < 500:
        kind = ConnectorErrorKind.CONFIG_INVALID
    else:
        kind = ConnectorErrorKind.UNKNOWN
    return ConnectorError.from_kind(kind, message=str(exc), retry_after=exc.retry_after)


def writer_client(cls: type[ClientT], api: ProviderApi, context: WriteContext) -> ClientT:
    """A provider client for one write, authorized per request by its action grant."""
    return cls(
        api,
        writer_token_reader(api, context),
        connector_id=context.connector_id,
        project_id=context.project_id,
        tenant_id=context.tenant_id,
        session_factory=context.session_factory,
    )


def refuse(message: str) -> ConnectorWriteError:
    """A record the provider would reject, refused before anything is reserved."""
    return ConnectorWriteError(message, status_code=400)


def require_version(
    api: ProviderApi,
    current: dict[str, Any],
    reviewed: str,
    field: str,
    *,
    current_values: dict[str, Any] | None = None,
) -> None:
    """Refuse an update whose reviewed version is no longer the provider's current one.

    Neither HubSpot nor Salesloft offers a conditional write, so the version is
    compared immediately before sending. Timestamps compare by instant.
    ``current_values`` (the record's current value of each field the update
    sets) is reported with a refusal, so the caller can tell a record that
    changed elsewhere from one whose written fields changed.
    """
    try:
        unchanged = parse_iso_instant(str(current.get(field))) == parse_iso_instant(reviewed)
    except ValueError:
        unchanged = False
    if not unchanged:
        raise ConnectorWriteError(
            f"This {api.display_name} record changed after it was reviewed (reviewed "
            f"{reviewed}, now {current.get(field)}). Review the current record and submit "
            "a new update.",
            status_code=409,
            response={
                "reviewed_version": reviewed,
                "current_version": current.get(field),
                **({"current_values": current_values} if current_values is not None else {}),
            },
        )


__all__ = [
    "ProviderApi",
    "ProviderApiError",
    "ProviderClient",
    "TokenReader",
    "categorize",
    "refuse",
    "require_version",
    "source_token_reader",
    "unbound_token_reader",
    "writer_client",
    "writer_token_reader",
]
