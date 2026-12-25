"""A refused dataset request, reported with what the host said.

A host's error body is usually the only thing that tells a bad key from a
missing one: KenPom answers 401 both for "Missing API key" and for "Invalid API
key". Raising on the status alone left the connection showing only "401
Unauthorized", and the person who pasted the key could not tell why it failed.
"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

#: How much of a refusal's body is read and shown.
BODY_LIMIT = 2048


def refusal_error(
    response: httpx.Response, body: bytes, redact: Callable[[str], str]
) -> httpx.HTTPStatusError:
    """The ``HTTPStatusError`` for a refused ``response``, naming the host's answer."""

    host = urlsplit(str(response.request.url)).hostname or "the host"
    text = body[:BODY_LIMIT].decode("utf-8", errors="replace").strip()
    shown = " ".join(text.split())
    clipped = f" (first {BODY_LIMIT:,} bytes)" if len(body) > BODY_LIMIT else ""
    message = f"{response.status_code} {response.reason_phrase} from {host}"
    if shown:
        message += f": {shown}{clipped}"
    return httpx.HTTPStatusError(redact(message), request=response.request, response=response)


__all__ = ["BODY_LIMIT", "refusal_error"]
