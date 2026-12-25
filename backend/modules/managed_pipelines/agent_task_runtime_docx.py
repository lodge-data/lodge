"""DOCX render-verification availability checks for agent-task runs."""

from __future__ import annotations

import json
from ipaddress import ip_address
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import urlopen

_DOCX_RENDERER_UNAVAILABLE_MESSAGE = (
    "required document renderer is unavailable for this .docx pipeline step. "
    "Start the Lodge UNO document-renderer sidecar, then rerun the step."
)


def _requires_docx_render_verification(output_contract: dict[str, Any]) -> bool:
    """Return true when the task contract asks for a DOCX deliverable."""
    try:
        serialized = json.dumps(output_contract, sort_keys=True).lower()
    except TypeError:
        serialized = str(output_contract).lower()
    return ".docx" in serialized


def _document_renderer_available() -> bool:
    """Fast dependency probe for the UNO renderer used by verify_document."""
    import backend.core.wopi.uno_client as uno_client

    health_url = f"{uno_client.uno_base_url()}/health"
    if not _is_local_http_url(health_url):
        return False
    try:
        with urlopen(health_url, timeout=2) as response:  # nosec B310 - _is_local_http_url rejects non-HTTP and non-loopback hosts.
            return 200 <= response.status < 500
    except (OSError, URLError):
        return False


def _is_local_http_url(raw_url: str) -> bool:
    parsed = urlparse(raw_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


__all__ = [
    "_DOCX_RENDERER_UNAVAILABLE_MESSAGE",
    "_document_renderer_available",
    "_is_local_http_url",
    "_requires_docx_render_verification",
]
