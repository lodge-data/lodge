"""Public URLs providers call back on, for one connection."""

from __future__ import annotations

import uuid


def connector_callback_url(connector_id: uuid.UUID, path: str) -> str | None:
    """``{public origin}/api/connectors/{id}/{path}``, or None off public HTTPS.

    Providers only call public HTTPS endpoints; a local development Lodge has
    none, and callers say so instead of handing out a URL nobody can reach.
    """
    from backend.core.wopi.origin import public_origin

    origin = public_origin()
    if not origin.startswith("https://"):
        return None
    return f"{origin}/api/connectors/{connector_id}/{path.lstrip('/')}"
