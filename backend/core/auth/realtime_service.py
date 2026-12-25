"""Authenticate usage reports from the trusted collaboration server."""

import hmac

from starlette.requests import Request

from backend.config import settings


def realtime_service_authenticated(request: Request) -> bool:
    supplied = request.headers.get("X-Lodge-Realtime-Token", "")
    expected = settings.realtime_service_token
    return bool(expected) and hmac.compare_digest(supplied.encode(), expected.encode())
