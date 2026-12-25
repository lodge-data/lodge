"""Google Calendar API v3 requests with the connected account's OAuth token."""

from __future__ import annotations

import re
import uuid
from typing import Any, Callable
from urllib.parse import quote

import httpx
from sqlmodel import Session

from backend.core.connectors.providers.connection_access import (
    ConnectionUnavailable,
    open_connection,
)
from backend.core.connectors.providers.http import ProviderError, json_body, send
from backend.core.connectors.sources.errors import ConnectorError, ConnectorErrorKind

API_BASE = "https://www.googleapis.com/calendar/v3"
EVENT_PAGE_SIZE = 2500
CALENDAR_PAGE_SIZE = 250
SEND_UPDATES = ("all", "externalOnly", "none")
EVENT_ID_RE = re.compile(r"[a-v0-9]{5,1024}")
RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"})


def _reasons(body: Any) -> list[str]:
    error = body.get("error") if isinstance(body, dict) else None
    errors = error.get("errors") if isinstance(error, dict) else None
    return [
        str(item.get("reason"))
        for item in (errors if isinstance(errors, list) else [])
        if isinstance(item, dict) and item.get("reason")
    ]


class GoogleCalendarError(ProviderError):
    """Google returns no support reference; its error reasons identify the refusal."""

    @property
    def reasons(self) -> list[str]:
        return _reasons(self.response)

    def provider_details(self) -> dict[str, Any]:
        return {"google_error_reasons": self.reasons}

    def connector_error(self) -> ConnectorError:
        if self.status_code in (403, 429) and RATE_LIMIT_REASONS.intersection(self.reasons):
            return ConnectorError.from_kind(
                ConnectorErrorKind.RATE_LIMITED, message=str(self), retry_after=self.retry_after
            )
        return super().connector_error()


def describe_error(body: Any) -> str:
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    reasons = _reasons(body)
    return " ".join(
        part for part in (str(message or ""), f"({', '.join(reasons)})" if reasons else "") if part
    )


def calendar_path(calendar_id: str) -> str:
    if not isinstance(calendar_id, str) or not calendar_id.strip():
        raise GoogleCalendarError("Choose a calendar.")
    return f"calendars/{quote(calendar_id, safe='')}/events"


def event_path(calendar_id: str, event_id: str) -> str:
    if not isinstance(event_id, str) or not EVENT_ID_RE.fullmatch(event_id):
        raise GoogleCalendarError("Choose a valid Google Calendar event ID.")
    return f"{calendar_path(calendar_id)}/{quote(event_id, safe='')}"


def event_id_for(request_id: str) -> str:
    """Google accepts a client-chosen event ID; a UUID's hex digits are valid base32hex."""
    return uuid.UUID(request_id).hex


class GoogleCalendarClient:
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

    def token(self, action: str = "read") -> str:
        try:
            grant = open_connection(
                self.session_factory,
                connector_id=self.connector_id,
                project_id=self.project_id,
                tenant_id=self.tenant_id,
                connector_type="google_calendar",
                actor_id=self.actor_id,
                background=self.background,
                action=action,
            )
        except ConnectionUnavailable as exc:
            raise GoogleCalendarError(str(exc)) from exc
        token = grant.credentials.get("access_token")
        if not isinstance(token, str) or not token:
            raise GoogleCalendarError("Reconnect Google Calendar: the access token is missing.")
        return token

    def request(
        self,
        method: str,
        path: str,
        *,
        action: str = "read",
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        if_match: str | None = None,
        ok_statuses: tuple[int, ...] = (),
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.token(action)}", "Accept": "application/json"}
        if if_match:
            headers["If-Match"] = if_match
        if action != "read" and self.before_write is not None:
            self.before_write()
        return send(
            method,
            f"{API_BASE}/{path}",
            error_type=GoogleCalendarError,
            provider="Google Calendar",
            describe=describe_error,
            request_id_header=None,
            headers=headers,
            params=params,
            json=body,
            ok_statuses=ok_statuses,
        )

    def _json(self, response: httpx.Response) -> dict[str, Any]:
        data = json_body(response, GoogleCalendarError, "Google Calendar")
        if not isinstance(data, dict):
            raise GoogleCalendarError("Google Calendar returned a malformed response.")
        return data

    def primary_calendar_id(self, action: str = "read") -> str:
        data = self._json(self.request("GET", "users/me/calendarList/primary", action=action))
        if not isinstance(data.get("id"), str) or not data["id"]:
            raise GoogleCalendarError("Google Calendar did not identify the primary calendar.")
        return data["id"]

    def calendar_page(self, page_token: str | None) -> dict[str, Any]:
        params: dict[str, Any] = {"maxResults": CALENDAR_PAGE_SIZE, "showHidden": "true"}
        if page_token:
            params["pageToken"] = page_token
        data = self._json(self.request("GET", "users/me/calendarList", params=params))
        items = data.get("items", [])
        if not isinstance(items, list) or any(
            not isinstance(item, dict) or not item.get("id") for item in items
        ):
            raise GoogleCalendarError("Google Calendar returned malformed calendars.")
        return {**data, "items": items}

    def event_page(
        self, calendar_id: str, *, sync_token: str | None, page_token: str | None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"maxResults": EVENT_PAGE_SIZE, "showDeleted": "true"}
        if sync_token:
            params["syncToken"] = sync_token
        if page_token:
            params["pageToken"] = page_token
        data = self._json(self.request("GET", calendar_path(calendar_id), params=params))
        items = data.get("items", [])
        if not isinstance(items, list) or any(
            not isinstance(item, dict) or not item.get("id") for item in items
        ):
            raise GoogleCalendarError("Google Calendar returned malformed events.")
        return {**data, "items": items}

    def event(self, calendar_id: str, event_id: str, action: str) -> dict[str, Any]:
        return self._json(self.request("GET", event_path(calendar_id, event_id), action=action))

    def insert_event(
        self, calendar_id: str, body: dict[str, Any], send_updates: str, action: str
    ) -> dict[str, Any] | None:
        """The created event, or None when an event with its ID already exists."""
        response = self.request(
            "POST",
            calendar_path(calendar_id),
            action=action,
            params={"sendUpdates": send_updates},
            body=body,
            ok_statuses=(409,),
        )
        return None if response.status_code == 409 else self._json(response)

    def patch_event(
        self,
        calendar_id: str,
        event_id: str,
        etag: str,
        body: dict[str, Any],
        send_updates: str,
        action: str,
    ) -> dict[str, Any]:
        response = self.request(
            "PATCH",
            event_path(calendar_id, event_id),
            action=action,
            params={"sendUpdates": send_updates},
            body=body,
            if_match=etag,
        )
        return self._json(response)

    def delete_event(
        self, calendar_id: str, event_id: str, etag: str, send_updates: str, action: str
    ) -> bool:
        """True when this request cancelled the event, False when it was already gone."""
        response = self.request(
            "DELETE",
            event_path(calendar_id, event_id),
            action=action,
            params={"sendUpdates": send_updates},
            if_match=etag,
            ok_statuses=(410,),
        )
        return response.status_code != 410
