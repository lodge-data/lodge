"""Lodge UNO sidecar — HTTP wrapper around the soffice/UNO bridge.

The sidecar exposes a small HTTP API consumed only by the Lodge api
and worker containers over the internal Docker network. Each non-health
endpoint requires ``Authorization: Bearer <LODGE_UNO_TOKEN>``.

Endpoints accept docx bytes as ``application/octet-stream`` body (or a
``file`` multipart field, for endpoints that also need structured
params). Outputs are either raw bytes (``Content-Type`` set per format)
or JSON.

The bridge functions block the calling thread (they hold a lock + drive
soffice). Each handler offloads the call to FastAPI's default thread
pool via ``run_in_threadpool`` so the event loop stays responsive.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, File, Form, Header, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from app import uno_bridge

logger = logging.getLogger("lodge_uno")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

# Required env. We deliberately do NOT default it: an unauth'd sidecar
# would be a quiet security regression. Fail closed at startup if the
# operator forgot to wire it.
try:
    _UNO_TOKEN = os.environ["LODGE_UNO_TOKEN"]
except KeyError as exc:
    raise RuntimeError("LODGE_UNO_TOKEN env var is required") from exc

# Refuse the localdev default in any non-dev environment so a .env
# oversight can't ship the sidecar with a known-public token. Fail
# closed (RuntimeError → crash loop → operator sees it) rather than
# log-and-continue, matching other internal sidecar token checks
# its shared secret.
if _UNO_TOKEN == "localdev-uno-token" and os.environ.get("LODGE_UNO_ALLOW_DEV_TOKEN") != "1":
    raise RuntimeError(
        "LODGE_UNO_TOKEN is the localdev default; set a real value or "
        "explicitly opt in with LODGE_UNO_ALLOW_DEV_TOKEN=1"
    )

# Maximum docx upload size. 50 MB matches Lodge's max_upload_bytes for
# document_workspace attachments. Bytes above this are likely either
# an attachment misuse or a memory-blowing payload — soffice opens
# the entire doc in RAM.
_MAX_BYTES = 50 * 1024 * 1024

app = FastAPI(
    title="Lodge UNO sidecar",
    description="HTTP wrapper over headless LibreOffice for docx operations.",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


def _require_bearer(authorization: Annotated[str | None, Header()] = None) -> None:
    """Bearer auth for every endpoint except /health. Constant-time
    comparison so a tampered token can't be timing-leaked."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    presented = authorization.split(" ", 1)[1]
    if not secrets.compare_digest(presented, _UNO_TOKEN):
        raise HTTPException(status_code=401, detail="invalid bearer token")


def _read_bytes(payload: bytes | None) -> bytes:
    if payload is None or len(payload) == 0:
        raise HTTPException(status_code=400, detail="empty request body")
    if len(payload) > _MAX_BYTES:
        raise HTTPException(status_code=413, detail=f"payload exceeds {_MAX_BYTES} bytes")
    return payload


async def _read_upload(file: UploadFile) -> bytes:
    payload = await file.read()
    return _read_bytes(payload)


@app.get("/health")
async def health() -> JSONResponse:
    """Returns 200 with ``{status: ok}`` when uvicorn AND soffice are
    both reachable. 503 with ``status: degraded`` otherwise — the
    healthcheck treats non-2xx as unhealthy so the container restarts."""
    reachable = await run_in_threadpool(uno_bridge.soffice_reachable)
    if not reachable:
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "soffice": "unreachable"},
        )
    return JSONResponse(content={"status": "ok", "soffice": "connected"})


@app.post(
    "/convert",
    dependencies=[Depends(_require_bearer)],
    response_class=Response,
)
async def convert_endpoint(
    request_body: Annotated[bytes, Body(media_type="application/octet-stream")],
    to_format: Annotated[str, Header(alias="X-To-Format")] = "pdf",
    from_format: Annotated[str, Header(alias="X-From-Format")] = "docx",
) -> Response:
    """POST Office bytes; return bytes in ``to_format`` (pdf/html/txt/odt/docx).

    Target format passed via ``X-To-Format`` header rather than query string so
    the request stays a clean octet-stream upload. ``X-From-Format`` names the
    input's extension (docx/pptx/xlsx/...) so soffice picks the right import
    filter; it defaults to docx for back-compatibility.
    """
    fmt = to_format.strip().lower()
    if fmt not in uno_bridge.FILTERS:
        raise HTTPException(
            status_code=400,
            detail=f"unsupported to_format={fmt!r}; valid: {sorted(uno_bridge.FILTERS)}",
        )
    payload = _read_bytes(request_body)
    try:
        out = await run_in_threadpool(uno_bridge.convert, payload, fmt, from_format)
    except Exception as exc:
        logger.exception("convert failed")
        raise HTTPException(status_code=500, detail="soffice operation failed") from exc
    return Response(content=out, media_type=uno_bridge.CONTENT_TYPES[fmt])


@app.post(
    "/extract_text",
    dependencies=[Depends(_require_bearer)],
)
async def extract_text_endpoint(
    request_body: Annotated[bytes, Body(media_type="application/octet-stream")],
) -> dict[str, Any]:
    """POST docx bytes; return ``{text, paragraphs: [{index, text, style}]}``."""
    payload = _read_bytes(request_body)
    try:
        return await run_in_threadpool(uno_bridge.extract_text, payload)
    except Exception as exc:
        logger.exception("extract_text failed")
        raise HTTPException(status_code=500, detail="soffice operation failed") from exc


@app.post(
    "/find_replace",
    dependencies=[Depends(_require_bearer)],
    response_class=Response,
)
async def find_replace_endpoint(
    file: Annotated[UploadFile, File()],
    replacements: Annotated[str, Form()],
) -> Response:
    """Multipart: ``file`` (docx) + ``replacements`` (JSON array of
    ``{find, replace, regex?, match_case?, whole_word?}``).

    Returns docx bytes with ``X-Replacements-Count`` carrying the
    total replacement count across all rules.
    """
    try:
        rules = json.loads(replacements)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"replacements is not JSON: {exc}")
    if not isinstance(rules, list) or not all(isinstance(r, dict) and "find" in r for r in rules):
        raise HTTPException(
            status_code=400,
            detail="replacements must be a list of {find, replace?, regex?, match_case?, whole_word?}",  # noqa: E501
        )
    payload = await _read_upload(file)
    try:
        out, count = await run_in_threadpool(uno_bridge.find_replace, payload, rules)
    except Exception as exc:
        logger.exception("find_replace failed")
        raise HTTPException(status_code=500, detail="soffice operation failed") from exc
    return Response(
        content=out,
        media_type=uno_bridge.CONTENT_TYPES["docx"],
        headers={"X-Replacements-Count": str(count)},
    )


@app.post(
    "/append_paragraph",
    dependencies=[Depends(_require_bearer)],
    response_class=Response,
)
async def append_paragraph_endpoint(
    file: Annotated[UploadFile, File()],
    text: Annotated[str, Form()],
    style: Annotated[str | None, Form()] = None,
) -> Response:
    """Multipart: ``file`` + ``text`` + optional ``style`` (e.g.
    ``"Heading 1"``). Returns the docx with the new paragraph appended."""
    if not text:
        raise HTTPException(status_code=400, detail="text must be non-empty")
    payload = await _read_upload(file)
    try:
        out = await run_in_threadpool(uno_bridge.append_paragraph, payload, text, style)
    except Exception as exc:
        logger.exception("append_paragraph failed")
        raise HTTPException(status_code=500, detail="soffice operation failed") from exc
    return Response(content=out, media_type=uno_bridge.CONTENT_TYPES["docx"])


@app.post(
    "/insert_comment",
    dependencies=[Depends(_require_bearer)],
    response_class=Response,
)
async def insert_comment_endpoint(
    file: Annotated[UploadFile, File()],
    anchor_find: Annotated[str, Form()],
    body: Annotated[str, Form()],
    author: Annotated[str, Form()],
    initials: Annotated[str | None, Form()] = None,
) -> Response:
    """Multipart: ``file`` + ``anchor_find`` (text to anchor the comment
    against; must occur in the doc) + ``body`` (comment text) + ``author``
    + optional ``initials``. Returns the docx with the comment inserted."""
    for field, name in ((anchor_find, "anchor_find"), (body, "body"), (author, "author")):
        if not field:
            raise HTTPException(status_code=400, detail=f"{name} must be non-empty")
    payload = await _read_upload(file)
    try:
        out = await run_in_threadpool(
            uno_bridge.insert_comment, payload, anchor_find, body, author, initials or ""
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("insert_comment failed")
        raise HTTPException(status_code=500, detail="soffice operation failed") from exc
    return Response(content=out, media_type=uno_bridge.CONTENT_TYPES["docx"])


@app.post(
    "/list_comments",
    dependencies=[Depends(_require_bearer)],
)
async def list_comments_endpoint(
    request_body: Annotated[bytes, Body(media_type="application/octet-stream")],
) -> list[dict[str, Any]]:
    """POST docx bytes; return every annotation in document order."""
    payload = _read_bytes(request_body)
    try:
        return await run_in_threadpool(uno_bridge.list_comments, payload)
    except Exception as exc:
        logger.exception("list_comments failed")
        raise HTTPException(status_code=500, detail="soffice operation failed") from exc
