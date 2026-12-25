"""HTTP client for the ``lodge-uno`` sidecar (headless LibreOffice).

The sidecar wraps soffice in a small FastAPI app and exposes six
operations for the rest of Lodge:

* ``convert``           office document → {pdf, html, txt, odt, docx, xlsx}
* ``extract_text``      docx → plaintext + paragraphs (for indexing)
* ``find_replace``      surgical text replacement, preserves formatting
* ``append_paragraph``  append at end-of-body with optional style
* ``insert_comment``    OOXML annotation anchored to a found text span
* ``list_comments``     enumerate annotations in document order

This client is the api-side consumer. It uses ``httpx.Client`` (sync)
because the only caller today is the agent's
:class:`DocumentWorkspaceControlTool`, which runs synchronously inside
``Tool.execute``'s thread. A future async variant can be added by
swapping ``httpx.AsyncClient`` if a request-path caller appears.

Bearer auth: every request carries ``Authorization: Bearer
<LODGE_UNO_TOKEN>``. Token is read from the environment at call time —
not cached — so a token rotation via env var + container restart
takes effect on the next invocation without rebuilding image layers.

Timeouts: ``DEFAULT_TIMEOUT_SECONDS = 30`` covers typical docx
operations (find_replace + a save is sub-second on a few-page doc).
Bigger documents or slow soffice profiles may need to bump this via
``LODGE_UNO_TIMEOUT_SECONDS``.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_SECONDS = 30
_DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class UnoSidecarError(RuntimeError):
    """Raised when the UNO sidecar returns a non-2xx response. ``status``
    is the HTTP status code; ``detail`` is the sidecar's error string
    (already scrubbed of soffice-internal paths by the iter-1 work)."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"uno sidecar returned {status}: {detail}")
        self.status = status
        self.detail = detail


class UnoSidecarUnavailable(RuntimeError):
    """Raised when the UNO sidecar can't be reached at all (network,
    DNS, or the container is down). Distinct from
    :class:`UnoSidecarError` (5xx from a healthy sidecar) so callers
    can decide to retry / surface a clearer message to the agent."""


@dataclass(frozen=True)
class Replacement:
    """One find/replace rule. ``regex`` and ``match_case`` map to
    UNO's SearchRegularExpression / SearchCaseSensitive descriptor
    fields. ``whole_word`` toggles SearchWords."""

    find: str
    replace: str
    regex: bool = False
    match_case: bool = False
    whole_word: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "find": self.find,
            "replace": self.replace,
            "regex": self.regex,
            "match_case": self.match_case,
            "whole_word": self.whole_word,
        }


def uno_base_url() -> str:
    """Internal Docker DNS name for the sidecar. Override via
    ``LODGE_UNO_URL`` (used by e.g. a separate test sidecar)."""
    return os.environ.get("LODGE_UNO_URL", "http://uno:9100").rstrip("/")


def uno_token() -> str:
    """Bearer the api sends on every UNO call. Raises if unset — fail-
    closed so a misconfigured deployment doesn't silently issue
    unauthenticated requests (which the sidecar would 401 anyway, but
    the clearer error helps the operator find the missing env var)."""
    token = os.environ.get("LODGE_UNO_TOKEN", "")
    if not token:
        raise RuntimeError(
            "LODGE_UNO_TOKEN must be set so the api can authenticate to the UNO sidecar."
        )
    return token


def _timeout_seconds() -> float:
    raw = os.environ.get("LODGE_UNO_TIMEOUT_SECONDS")
    try:
        return float(raw) if raw else float(_DEFAULT_TIMEOUT_SECONDS)
    except ValueError:
        return float(_DEFAULT_TIMEOUT_SECONDS)


def _bearer_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {uno_token()}"}


def _post(
    path: str,
    *,
    content: bytes | None = None,
    files: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    url = f"{uno_base_url()}{path}"
    final_headers = _bearer_headers()
    if headers:
        final_headers.update(headers)
    try:
        with httpx.Client(timeout=_timeout_seconds()) as client:
            return client.post(
                url,
                content=content,
                files=files,
                data=data,
                headers=final_headers,
            )
    except httpx.HTTPError as exc:
        # Network / connect / read errors that never produced a
        # response. Distinct exception so the agent surfaces a clearer
        # "sidecar is down" message vs "sidecar returned 5xx."
        logger.warning("UNO sidecar unreachable at %s: %s", url, exc)
        raise UnoSidecarUnavailable(f"UNO sidecar at {url} did not respond") from exc


def _raise_for_status(response: httpx.Response) -> None:
    if response.is_success:
        return
    try:
        detail = response.json().get("detail")
    except Exception:
        detail = response.text or ""
    raise UnoSidecarError(status=response.status_code, detail=str(detail))


def convert(input_bytes: bytes, *, to_format: str, from_format: str = "docx") -> bytes:
    """Convert Office-family bytes through the UNO sidecar.

    ``from_format`` is the input's extension (docx/pptx/xlsx/...). The sidecar
    names its temp file with it so soffice picks the right import filter — a
    pptx mislabeled as docx fails to open. Defaults to docx.
    """
    response = _post(
        "/convert",
        content=input_bytes,
        headers={
            "Content-Type": "application/octet-stream",
            "X-To-Format": to_format,
            "X-From-Format": from_format,
        },
    )
    _raise_for_status(response)
    return response.content


def extract_text(input_bytes: bytes) -> dict[str, Any]:
    """docx → ``{text, paragraphs: [{index, text, style}]}``. Used by
    the indexing pipeline (iter 6) and by the agent's read_text path
    when the cached materialized_text needs a forced refresh."""
    response = _post(
        "/extract_text",
        content=input_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    _raise_for_status(response)
    return response.json()


def find_replace(input_bytes: bytes, replacements: list[Replacement]) -> tuple[bytes, int]:
    """Applies each replacement in order. Returns ``(new_docx, count)``.
    Empty replacement list raises early so we don't round-trip a
    no-op through the sidecar."""
    if not replacements:
        raise ValueError("at least one replacement is required")
    rules = [r.to_dict() for r in replacements]
    response = _post(
        "/find_replace",
        files={"file": ("input.docx", input_bytes, _DOCX_CONTENT_TYPE)},
        data={"replacements": json.dumps(rules)},
    )
    _raise_for_status(response)
    count_header = response.headers.get("x-replacements-count", "0")
    try:
        count = int(count_header)
    except ValueError:
        count = 0
    return response.content, count


def append_paragraph(input_bytes: bytes, *, text: str, style: str | None = None) -> bytes:
    """Inserts a new paragraph at end-of-body. Optional ``style``
    matches a LibreOffice paragraph style name (e.g. "Heading 1")."""
    if not text:
        raise ValueError("text must be non-empty")
    data: dict[str, Any] = {"text": text}
    if style:
        data["style"] = style
    response = _post(
        "/append_paragraph",
        files={"file": ("input.docx", input_bytes, _DOCX_CONTENT_TYPE)},
        data=data,
    )
    _raise_for_status(response)
    return response.content


def insert_comment(
    input_bytes: bytes,
    *,
    anchor_find: str,
    body: str,
    author: str,
    initials: str = "",
) -> bytes:
    """Inserts an OOXML annotation anchored to the first occurrence of
    ``anchor_find``. Raises :class:`UnoSidecarError` with status 404 if
    the anchor text isn't found (the sidecar's ValueError path)."""
    for value, name in ((anchor_find, "anchor_find"), (body, "body"), (author, "author")):
        if not value:
            raise ValueError(f"{name} must be non-empty")
    data: dict[str, Any] = {
        "anchor_find": anchor_find,
        "body": body,
        "author": author,
    }
    if initials:
        data["initials"] = initials
    response = _post(
        "/insert_comment",
        files={"file": ("input.docx", input_bytes, _DOCX_CONTENT_TYPE)},
        data=data,
    )
    _raise_for_status(response)
    return response.content


def list_comments(input_bytes: bytes) -> list[dict[str, Any]]:
    """Enumerate every OOXML annotation in the document, in document
    order."""
    response = _post(
        "/list_comments",
        content=input_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    _raise_for_status(response)
    return response.json()


__all__ = [
    "Replacement",
    "UnoSidecarError",
    "UnoSidecarUnavailable",
    "append_paragraph",
    "convert",
    "extract_text",
    "find_replace",
    "insert_comment",
    "list_comments",
    "uno_base_url",
    "uno_token",
]
