"""Shared Gmail connector test fixtures."""

from __future__ import annotations

import base64
import json

import requests
import responses
from responses import matchers

GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
DEFAULT_CONFIG: dict = {}
DEFAULT_CREDS = {"access_token": "sentinel-test-token-not-a-secret"}


def gmail_label(label_id: str, name: str, label_type: str = "user") -> dict:
    return {
        "id": label_id,
        "name": name,
        "messageListVisibility": "show",
        "labelListVisibility": "labelShow",
        "type": label_type,
    }


def gmail_thread(thread_id: str, snippet: str) -> dict:
    return {
        "id": thread_id,
        "snippet": snippet,
        "historyId": "12345",
    }


def gmail_message(
    message_id: str,
    *,
    subject: str,
    body: str,
    mime_type: str = "text/plain",
    content_type: str | None = None,
    sender: str = "alice@example.com",
    recipient: str = "team@example.com",
) -> dict:
    return {
        "id": message_id,
        "snippet": body[:80],
        "payload": {
            "mimeType": mime_type,
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": sender},
                {"name": "To", "value": recipient},
                {"name": "Date", "value": "Tue, 12 May 2026 10:00:00 -0500"},
                {"name": "Content-Type", "value": content_type or f"{mime_type}; charset=UTF-8"},
            ],
            "body": {"data": _body_data(body)},
        },
    }


def gmail_multipart_message(message_id: str, *, subject: str, plain: str, html: str) -> dict:
    return {
        "id": message_id,
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": "alice@example.com"},
                {"name": "To", "value": "team@example.com"},
                {"name": "Date", "value": "Tue, 12 May 2026 10:00:00 -0500"},
            ],
            "parts": [
                {
                    "mimeType": "text/html",
                    "headers": [{"name": "Content-Type", "value": "text/html; charset=UTF-8"}],
                    "body": {"data": _body_data(html)},
                },
                {
                    "mimeType": "text/plain",
                    "headers": [{"name": "Content-Type", "value": "text/plain; charset=UTF-8"}],
                    "body": {"data": _body_data(plain)},
                },
            ],
        },
    }


def gmail_thread_detail(thread_id: str, *, subject: str, body: str) -> dict:
    return {
        "id": thread_id,
        "historyId": "12345",
        "snippet": body[:80],
        "messages": [
            gmail_message(
                f"{thread_id}-message-1",
                subject=subject,
                body=body,
            )
        ],
    }


def add_gmail_thread_detail(
    thread_id: str,
    *,
    subject: str | None = None,
    body: str | None = None,
) -> None:
    responses.add(
        responses.GET,
        f"{GMAIL_BASE}/threads/{thread_id}",
        match=[matchers.query_param_matcher({"format": "full"})],
        json=gmail_thread_detail(
            thread_id,
            subject=subject or f"Subject for {thread_id}",
            body=body or f"Readable body for {thread_id}",
        ),
        status=200,
    )


def gmail_http_error(status_code: int, payload: dict) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status_code
    response.url = f"{GMAIL_BASE}/labels"
    response._content = json.dumps(payload).encode("utf-8")
    response.headers["Content-Type"] = "application/json"
    return requests.HTTPError(f"{status_code} Client Error", response=response)


def gmail_service_disabled_payload() -> dict:
    return {
        "error": {
            "code": 403,
            "message": "Gmail API has not been used in project 687703290222 before.",
            "status": "PERMISSION_DENIED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": "SERVICE_DISABLED",
                    "domain": "googleapis.com",
                    "metadata": {
                        "service": "gmail.googleapis.com",
                        "consumer": "projects/687703290222",
                        "activationUrl": (
                            "https://console.developers.google.com/apis/api/"
                            "gmail.googleapis.com/overview?project=687703290222"
                        ),
                    },
                }
            ],
        }
    }


def _body_data(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")
