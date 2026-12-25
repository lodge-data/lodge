"""ARM control-plane plumbing shared by Lodge's Azure Container Apps clients."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from backend.core.connectors.sources.errors import parse_retry_after


class AzureContainerAppsConfigurationError(RuntimeError):
    """Required Container Apps configuration is absent or unsafe."""


class AzureContainerAppsRequestError(RuntimeError):
    """Azure rejected a Container Apps control-plane or inference request."""

    def __init__(
        self,
        operation: str,
        status_code: int,
        detail: str,
        *,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(f"Azure Container Apps {operation} failed ({status_code}): {detail}")
        self.operation = operation
        self.status_code = status_code
        self.detail = detail
        #: How long Azure asked the caller to wait (``Retry-After``), when it said.
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class AzureArmScope:
    """The subscription and resource group Container Apps resources live in."""

    subscription_id: str
    resource_group: str
    api_version: str

    def __post_init__(self) -> None:
        missing = sorted(name for name, value in vars(self).items() if not str(value).strip())
        if missing:
            raise AzureContainerAppsConfigurationError(
                f"Missing Azure Container Apps settings: {', '.join(missing)}"
            )

    def url(self, resource_path: str) -> str:
        """Address ``Microsoft.App/<resource_path>``; callers quote their own names."""

        return (
            "https://management.azure.com/subscriptions/"
            f"{quote(self.subscription_id, safe='')}/resourceGroups/"
            f"{quote(self.resource_group, safe='')}/providers/Microsoft.App/{resource_path}"
            f"?api-version={quote(self.api_version, safe='')}"
        )


def raise_for_response(response: httpx.Response, operation: str) -> None:
    """Raise Azure's refusal with its error detail and any ``Retry-After``."""

    try:
        payload = response.json()
        detail = str(payload.get("error", payload)) if isinstance(payload, dict) else response.text
    except ValueError:
        detail = response.text
    raise AzureContainerAppsRequestError(
        operation,
        response.status_code,
        detail,
        retry_after_seconds=parse_retry_after(response.headers),
    )


def json_object(response: httpx.Response, operation: str) -> dict[str, Any]:
    """The response body as an object; an empty or unreadable body is an error.

    The error carries the real status, so a caller never mistakes an accepted
    request with a bad body for a network failure it may repeat.
    """

    try:
        payload = response.json()
    except ValueError as exc:
        raise AzureContainerAppsRequestError(
            operation, response.status_code, "response was not JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise AzureContainerAppsRequestError(operation, response.status_code, "non-object response")
    return payload


class AzureArmClient:
    """Synchronous ARM transport with a management-scope token per request."""

    def __init__(
        self,
        scope: AzureArmScope,
        *,
        credential: Any | None = None,
        transport: httpx.Client | None = None,
    ) -> None:
        if credential is None:
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        self.scope = scope
        self._credential = credential
        self._transport = transport or httpx.Client(timeout=30.0, follow_redirects=False)

    def _headers(self) -> dict[str, str]:
        token = self._credential.get_token("https://management.azure.com/.default")
        return {"Authorization": f"Bearer {token.token}", "Content-Type": "application/json"}

    def _send(
        self,
        method: str,
        url: str,
        *,
        operation: str,
        json_body: dict[str, Any] | None = None,
        allowed_statuses: set[int] | None = None,
    ) -> httpx.Response:
        response = self._transport.request(method, url, headers=self._headers(), json=json_body)
        accepted = allowed_statuses or set(range(200, 300))
        if response.status_code not in accepted:
            raise_for_response(response, operation)
        return response

    def _request(
        self,
        method: str,
        url: str,
        *,
        operation: str,
        json_body: dict[str, Any] | None = None,
        allowed_statuses: set[int] | None = None,
    ) -> dict[str, Any]:
        response = self._send(
            method,
            url,
            operation=operation,
            json_body=json_body,
            allowed_statuses=allowed_statuses,
        )
        return json_object(response, operation) if response.content else {}


__all__ = [
    "AzureArmClient",
    "AzureArmScope",
    "AzureContainerAppsConfigurationError",
    "AzureContainerAppsRequestError",
    "json_object",
    "raise_for_response",
]
