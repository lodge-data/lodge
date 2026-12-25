"""HTTP caching of public-app responses.

Anonymous requests to an open link may use shared caches. Personalized reads
use the verified principal in the read-cache identity and private, no-cache
HTTP responses that vary on Authorization. Every reuse checks the credential
again. Strong ETags avoid transferring unchanged encoded responses.

Signed-in Lodge routes keep ``private`` caching; only this module writes ``public``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter

from backend.api.public_apps.scope import NO_STORE_HEADERS, PUBLIC_HEADERS
from backend.config import settings
from backend.modules.ontology.read_cache.identity import etag_matches

_JSON = "application/json"


def public_cache_control() -> str:
    return (
        f"public, max-age={settings.public_app_cache_max_age_seconds}, "
        f"stale-while-revalidate={settings.public_app_cache_stale_while_revalidate_seconds}"
    )


#: Every reuse is revalidated with the server, which checks the token again.
SIGNED_IN_CACHE_CONTROL = "private, no-cache"
SIGNED_IN_VARY = "Authorization, Accept-Encoding"


def cache_headers(*, signed_in: bool, public_policy: str) -> dict[str, str]:
    """``Cache-Control`` and ``Vary`` of a cacheable response.

    ``public_policy`` is what an anyone-with-the-link publication sends; a
    signed-in publication always sends the private policy instead.
    """

    if signed_in:
        return {"Cache-Control": SIGNED_IN_CACHE_CONTROL, "Vary": SIGNED_IN_VARY}
    # Open links may also carry a personalized lov_ credential. A shared
    # anonymous entry must never satisfy a request with Authorization.
    return {"Cache-Control": public_policy, "Vary": SIGNED_IN_VARY}


def _public_headers(response: Response, *, signed_in: bool) -> Response:
    headers = cache_headers(signed_in=signed_in, public_policy=public_cache_control())
    response.headers["Cache-Control"] = headers["Cache-Control"]
    for name, value in PUBLIC_HEADERS.items():
        response.headers[name] = value
    response.headers["Vary"] = headers["Vary"]
    return response


def _uncached(response: Response) -> Response:
    for name, value in NO_STORE_HEADERS.items():
        response.headers[name] = value
    return response


def body_etag(body: bytes) -> str:
    """A strong validator of exactly these bytes."""
    return '"' + hashlib.sha256(body).hexdigest()[:32] + '"'


PayloadEncoder = Callable[[Any], bytes]


def payload_encoder(response_model: Any) -> PayloadEncoder:
    """How the signed-in route encodes its return value, as FastAPI does.

    A route with a response model validates and dumps through it; one without
    goes through ``jsonable_encoder`` and ``JSONResponse``.
    """

    if response_model is None:
        return lambda payload: bytes(JSONResponse(content=jsonable_encoder(payload)).body)
    adapter: TypeAdapter[Any] = TypeAdapter(response_model)
    return lambda payload: adapter.dump_json(
        adapter.validate_python(payload, from_attributes=True), by_alias=True
    )


def public_response(
    request: Request, result: Any, *, encode: PayloadEncoder, signed_in: bool
) -> Response:
    """``result`` of a read handler as a cacheable public response."""

    if isinstance(result, Response):
        if result.status_code == 304 or (result.status_code == 200 and "etag" in result.headers):
            return _public_headers(result, signed_in=signed_in)
        raw = getattr(result, "body", None)
        if not isinstance(raw, (bytes, bytearray, memoryview)):
            # A streamed body cannot be validated by bytes; serve it uncached.
            return _uncached(result)
        body = bytes(raw)
        media_type = result.media_type or _JSON
        status_code = result.status_code
    else:
        body = encode(result)
        media_type = _JSON
        status_code = 200
    if status_code != 200:
        return _uncached(Response(content=body, status_code=status_code, media_type=media_type))
    etag = body_etag(body)
    if etag_matches(request.headers.get("if-none-match"), etag):
        return _public_headers(
            Response(status_code=304, headers={"ETag": etag}), signed_in=signed_in
        )
    return _public_headers(
        Response(content=body, media_type=media_type, headers={"ETag": etag}),
        signed_in=signed_in,
    )


__all__ = [
    "SIGNED_IN_CACHE_CONTROL",
    "SIGNED_IN_VARY",
    "PayloadEncoder",
    "body_etag",
    "cache_headers",
    "payload_encoder",
    "public_cache_control",
    "public_response",
]
