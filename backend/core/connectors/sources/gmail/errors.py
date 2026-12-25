"""Google API error parsing for the Gmail source."""

from __future__ import annotations

from typing import Any

import requests


def _google_error_payload(exc: requests.HTTPError) -> dict[str, Any]:
    try:
        payload = exc.response.json() if exc.response is not None else {}
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _google_error(payload: dict[str, Any]) -> dict[str, Any]:
    error = payload.get("error")
    return error if isinstance(error, dict) else {}


def _google_error_details(payload: dict[str, Any]) -> list[dict[str, Any]]:
    details = _google_error(payload).get("details")
    if not isinstance(details, list):
        return []
    return [detail for detail in details if isinstance(detail, dict)]


def _legacy_google_errors(payload: dict[str, Any]) -> list[dict[str, Any]]:
    errors = _google_error(payload).get("errors")
    if not isinstance(errors, list):
        return []
    return [error for error in errors if isinstance(error, dict)]


def _is_gmail_api_disabled(payload: dict[str, Any]) -> bool:
    for detail in _google_error_details(payload):
        raw_metadata = detail.get("metadata")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        if (
            detail.get("reason") == "SERVICE_DISABLED"
            and metadata.get("service") == "gmail.googleapis.com"
        ):
            return True
    return any(
        error.get("reason") == "accessNotConfigured" for error in _legacy_google_errors(payload)
    )


def _is_insufficient_scope(payload: dict[str, Any]) -> bool:
    error = _google_error(payload)
    message = str(error.get("message") or "").lower()
    if "insufficient authentication scopes" in message:
        return True
    for detail in _google_error_details(payload):
        if detail.get("reason") == "ACCESS_TOKEN_SCOPE_INSUFFICIENT":
            return True
    return any(
        error.get("reason") == "insufficientPermissions" for error in _legacy_google_errors(payload)
    )


def _gmail_api_disabled_message(payload: dict[str, Any]) -> str:
    activation_url = ""
    project = ""
    for detail in _google_error_details(payload):
        raw_metadata = detail.get("metadata")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        if metadata.get("service") == "gmail.googleapis.com":
            activation_url = str(metadata.get("activationUrl") or "")
            consumer = str(metadata.get("consumer") or "")
            if consumer.startswith("projects/"):
                project = consumer.removeprefix("projects/")
            break

    parts = ["Gmail API is disabled for the Google Cloud project used by this OAuth client."]
    if project:
        parts.append(f"Project: {project}.")
    if activation_url:
        parts.append(f"Enable it here: {activation_url}")
    else:
        parts.append("Enable Gmail API in Google Cloud Console, then retry sync.")
    return " ".join(parts)


def _google_error_message(payload: dict[str, Any], *, fallback: str) -> str:
    message = _google_error(payload).get("message")
    return str(message) if message else fallback
