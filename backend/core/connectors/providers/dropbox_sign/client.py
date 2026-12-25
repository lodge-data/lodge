"""Dropbox Sign API requests authenticated with the account's API key."""

from __future__ import annotations

import re
import uuid
from typing import Any, Callable
from urllib.parse import quote

import httpx
from sqlmodel import Session

from backend.core.connectors.oauth.providers import PROVIDER_SIGN_IN_CREDENTIAL_KEY
from backend.core.connectors.providers.connection_access import (
    ConnectionUnavailable,
    open_connection,
)
from backend.core.connectors.providers.http import ProviderError, json_body, send

API_BASE = "https://api.hellosign.com/v3"
PAGE_SIZE = 100
# Requests Lodge sends carry this metadata key so an uncertain delivery can be
# found on retry instead of being sent to the signers a second time.
REQUEST_MARKER = "lodge_request_id"
REQUEST_ID_RE = re.compile(r"[0-9a-f]{40}")


class DropboxSignError(ProviderError):
    request_id_name = "dropbox_sign_request_id"


def describe_error(body: Any) -> str:
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return ""
    return ": ".join(str(error[key]) for key in ("error_name", "error_msg") if error.get(key))


def request_path(signature_request_id: str, prefix: str = "signature_request") -> str:
    if not isinstance(signature_request_id, str) or not REQUEST_ID_RE.fullmatch(
        signature_request_id
    ):
        raise DropboxSignError("Choose a valid Dropbox Sign signature request ID.")
    return f"{prefix}/{quote(signature_request_id, safe='')}"


class DropboxSignClient:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        connector_id: uuid.UUID,
        project_id: uuid.UUID,
        tenant_id: uuid.UUID | None,
        actor_id: uuid.UUID | str | None = None,
        background: bool = False,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.connector_id = connector_id
        self.project_id = project_id
        self.tenant_id = tenant_id
        self.actor_id = actor_id
        self.background = background
        self.before_write = before_write

    def authorization(self, action: str = "read") -> tuple[httpx.Auth | str, dict[str, Any]]:
        """(Request auth, connection settings) after re-checking the grant: the
        renewed bearer token of a Dropbox Sign sign-in, or the pasted API key."""
        try:
            grant = open_connection(
                self.session_factory,
                connector_id=self.connector_id,
                project_id=self.project_id,
                tenant_id=self.tenant_id,
                connector_type="dropbox_sign",
                actor_id=self.actor_id,
                background=self.background,
                action=action,
            )
        except ConnectionUnavailable as exc:
            raise DropboxSignError(str(exc)) from exc
        token = grant.credentials.get("access_token")
        if grant.credentials.get(PROVIDER_SIGN_IN_CREDENTIAL_KEY) is True:
            if not isinstance(token, str) or not token:
                raise DropboxSignError("Reconnect Dropbox Sign to keep using this connection.")
            return f"Bearer {token}", grant.config
        api_key = grant.credentials.get("api_key")
        if not isinstance(api_key, str) or not api_key.strip():
            raise DropboxSignError("Add the Dropbox Sign API key to this connection.")
        return httpx.BasicAuth(api_key.strip(), ""), grant.config

    def request(
        self,
        method: str,
        path: str,
        *,
        action: str = "read",
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        auth, _ = self.authorization(action)
        if action != "read" and self.before_write is not None:
            self.before_write()
        return send(
            method,
            f"{API_BASE}/{path}",
            error_type=DropboxSignError,
            provider="Dropbox Sign",
            describe=describe_error,
            request_id_header="X-Request-Id",
            reset_header="X-Ratelimit-Reset",
            auth=auth if isinstance(auth, httpx.Auth) else None,
            headers={"Accept": "application/json"}
            | ({"Authorization": auth} if isinstance(auth, str) else {}),
            params=params,
            json=body,
        )

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        data = json_body(response, DropboxSignError, "Dropbox Sign")
        if not isinstance(data, dict):
            raise DropboxSignError("Dropbox Sign returned a malformed response.", response=data)
        return data

    def account(self) -> dict[str, Any]:
        account = self._json(self.request("GET", "account")).get("account")
        if not isinstance(account, dict) or not account.get("account_id"):
            raise DropboxSignError("Dropbox Sign did not identify the connected account.")
        return account

    def account_id(self) -> str:
        return str(self.account()["account_id"])

    def set_callback_url(self, url: str) -> None:
        """Send this account's events to ``url`` (Dropbox Sign tests it before saving)."""
        self.request("PUT", "account", body={"callback_url": url})

    def list_page(self, page: int, *, include_team: bool, action: str = "read") -> dict[str, Any]:
        params: dict[str, Any] = {"page": page, "page_size": PAGE_SIZE}
        if include_team:
            params["account_id"] = "all"
        data = self._json(
            self.request("GET", "signature_request/list", action=action, params=params)
        )
        requests = data.get("signature_requests")
        if not isinstance(requests, list) or any(
            not isinstance(row, dict) or not row.get("signature_request_id") for row in requests
        ):
            raise DropboxSignError(
                "Dropbox Sign returned malformed signature requests.", response=data
            )
        return data

    def signature_request(self, signature_request_id: str) -> dict[str, Any]:
        data = self._json(self.request("GET", request_path(signature_request_id)))
        found = data.get("signature_request")
        if not isinstance(found, dict) or found.get("signature_request_id") != signature_request_id:
            raise DropboxSignError("Dropbox Sign returned a different request.", response=data)
        return found

    def signed_pdf(self, signature_request_id: str) -> bytes:
        response = self.request(
            "GET",
            request_path(signature_request_id, "signature_request/files"),
            params={"file_type": "pdf"},
        )
        if not response.content.startswith(b"%PDF"):
            raise DropboxSignError(
                "Dropbox Sign did not return the signed PDF.", status_code=response.status_code
            )
        return response.content

    def find_sent(self, request_id: str, action: str) -> dict[str, Any] | None:
        """A request an earlier attempt already sent, found among the newest page."""
        page = self.list_page(1, include_team=False, action=action)
        matches = [
            row
            for row in page["signature_requests"]
            if isinstance(row.get("metadata"), dict)
            and row["metadata"].get(REQUEST_MARKER) == request_id
        ]
        if len(matches) > 1:
            raise DropboxSignError(
                "Dropbox Sign holds more than one request for this write; review them "
                "before sending again."
            )
        return matches[0] if matches else None

    def send_with_template(self, body: dict[str, Any], action: str) -> dict[str, Any]:
        response = self.request(
            "POST", "signature_request/send_with_template", action=action, body=body
        )
        sent = self._json(response).get("signature_request")
        if not isinstance(sent, dict) or not sent.get("signature_request_id"):
            raise DropboxSignError(
                "Dropbox Sign did not confirm the signature request ID.",
                status_code=response.status_code,
                request_id=response.headers.get("X-Request-Id"),
            )
        return sent

    def cancel(self, signature_request_id: str, action: str) -> None:
        self.request(
            "POST", request_path(signature_request_id, "signature_request/cancel"), action=action
        )
