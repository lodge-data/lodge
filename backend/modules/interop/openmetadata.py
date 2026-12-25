"""OpenMetadata-compatible metadata export.

OpenMetadata (Collate / Apache 2.0) is the other major
open-source data catalog institutional research deployments run
alongside DataHub. Pushing publication metadata in lets dataset
search hit a third store from one query.

Pattern mirrors the DataHub adapter:
  - Pure builders turn ``PublishedDataset`` +
    ``CitationMetadata`` into OpenMetadata's flat ``Container``
    JSON shape
  - ``OpenMetadataPusher`` class POSTs via injected
    ``HttpPoster`` (matches alert / webhook / Slack /
    OpenLineage / DataHub patterns)
  - PUT for upsert (OpenMetadata's idempotent create-or-update
    verb)
  - Disabled by default; fail-open on transport failures

Why ``Container``: OpenMetadata's entity types are
domain-specific (Table, Topic, Dashboard, Pipeline, MlModel).
None map cleanly to a research publication. ``Container`` is
the catch-all for "self-contained data asset" — explicitly
documented by OpenMetadata as the right home for
non-tabular file-or-document collections. A "publications" or
"experiments" custom entity type would be cleaner long-term;
that's an OpenMetadata-side schema change Lodge can't do
on the operator's behalf.

Fully-qualified name: ``<service_name>.publication-<UUID>``.
The publication UUID is the canonical identifier (matches the
DataHub URN scheme) — labels can rename, UUIDs don't.

Disabled mode: ``OpenMetadataPusher.push`` short-circuits when
``settings.openmetadata_enabled`` is False or the URL is empty.
Admin preview always builds the JSON regardless of the flag —
operators inspect what WOULD be sent before they enable.

Fail-open: every dispatch path logs at WARNING and returns
without raising. Catalog outage must not block the publish
workflow.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional, Protocol

from backend.config import settings as default_settings
from backend.models.publishing import PublishedDataset

logger = logging.getLogger(__name__)


# OpenMetadata REST endpoint paths. The pusher composes onto
# ``settings.openmetadata_url``. PUT is OpenMetadata's
# create-or-update verb — second push for the same FQN
# updates the existing entity rather than 409-ing.
CONTAINERS_PATH = "/v1/containers"

# Cap on the JSON payload body. Mirrors the DataHub adapter's
# cap (1 MB) — OpenMetadata accepts much more, but bounding our
# outbound bandwidth is the same defensive posture.
MAX_PAYLOAD_BYTES = 1 * 1024 * 1024

# Service name allowlist. OpenMetadata FQNs use dots as
# separators; allowing dots / parens / etc. here would let a
# malformed config produce an FQN that confuses OpenMetadata's
# parser.
_SERVICE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")

# Strip ALL ASCII control chars before any user-derived value
# lands in the JSON body — null bytes, vertical tabs, DEL.
# Same widening applied in the DataHub adapter.
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


class InvalidServiceNameError(ValueError):
    """Raised when ``openmetadata_service_name`` doesn't match
    the allowlist. Endpoint maps this to 422."""


class HttpPoster(Protocol):
    """Same shape as the DataHub / OpenLineage emitters' poster
    — tests pass a fake. Contract: NO raises, return
    ``(status_code, error_message)``."""

    def post(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[Optional[int], Optional[str]]:
        """Return ``(status_code, error_message)``. ``error_message``
        is ``None`` on a received HTTP response (any status); a
        short string ONLY on transport failure."""
        ...


def _validate_service_name(service_name: str) -> None:
    if not _SERVICE_NAME_RE.match(service_name):
        raise InvalidServiceNameError(
            f"openmetadata_service_name {service_name!r} must match {_SERVICE_NAME_RE.pattern}"
        )


def container_fqn(*, service_name: str, publication_id: str) -> str:
    """Compose the OpenMetadata FQN for one publication.

    OpenMetadata uses ``<service>.<entity_name>`` dotted form.
    The publication UUID is the entity name; using a UUID gives
    a stable identifier across label renames (same rationale as
    the DataHub URN scheme).
    """
    _validate_service_name(service_name)
    return f"{service_name}.publication-{publication_id}"


def _safe_str(value: Any) -> Optional[str]:
    """Coerce defensively against JSONB drift."""
    if value is None or not isinstance(value, str):
        return None
    cleaned = _CONTROL_CHAR_RE.sub("", value).strip()
    return cleaned or None


@dataclass(frozen=True)
class OpenMetadataPushResult:
    success: bool


def build_container_body(
    *,
    publication: PublishedDataset,
    citation_metadata: Optional[dict],
    service_name: str,
    owner_email: Optional[str] = None,
    frontend_url: Optional[str] = None,
) -> dict[str, Any]:
    """Build the OpenMetadata Container entity body — the JSON
    OpenMetadata's PUT ``/v1/containers`` accepts.

    Fields:
      - ``name`` / ``displayName`` / ``description`` — visible
        in the OpenMetadata UI
      - ``service`` — references the storage-service entity by
        name; OpenMetadata uses this to scope the FQN
      - ``extension`` — custom-property bag for the rich
        Lodge citation metadata that doesn't fit the core
        Container shape
      - ``owners`` — populated when an owner email is known
      - ``sourceUrl`` — clickthrough back to the Lodge
        publication page

    Defensive on JSONB drift in citation_metadata: missing /
    malformed fields fall back to publication-level columns
    (same fallback chain as the JSON-LD adapter).
    """
    cm = citation_metadata or {}
    base_url = frontend_url if frontend_url is not None else (default_settings.frontend_url or "")

    name = _safe_str(cm.get("title")) or publication.label
    display_name = name
    description = _safe_str(cm.get("abstract")) or _safe_str(publication.description) or None

    extension: dict[str, str] = {}
    if publication.source_type:
        extension["sourceType"] = publication.source_type
    if publication.visibility:
        extension["visibility"] = publication.visibility
    publisher = _safe_str(cm.get("publisher"))
    if publisher:
        extension["publisher"] = publisher
    license_value = _safe_str(cm.get("license"))
    if license_value:
        extension["license"] = license_value
    doi = _safe_str(cm.get("doi"))
    if doi:
        extension["doi"] = doi
    year = cm.get("publication_year")
    if isinstance(year, int) and 1600 <= year <= 9999:
        extension["publicationYear"] = str(year)

    body: dict[str, Any] = {
        "name": f"publication-{publication.id}",
        "displayName": display_name,
        "service": service_name,
    }
    if description:
        body["description"] = description
    if extension:
        body["extension"] = extension

    clean_base = (base_url or "").rstrip("/")
    if clean_base:
        body["sourceUrl"] = f"{clean_base}/publications/{publication.id}"

    if owner_email:
        cleaned_email = _CONTROL_CHAR_RE.sub("", owner_email).strip()[:256]
        if cleaned_email and "@" in cleaned_email:
            # OpenMetadata's owner reference shape: type=user +
            # name=email. The catalog resolves the user id by
            # email lookup at the receiver.
            body["owners"] = [
                {"type": "user", "name": cleaned_email},
            ]

    return body


class OpenMetadataPusher:
    """Façade over the Container builder + injected HTTP
    poster. Construction is cheap. ``push`` short-circuits
    when the feature flag is off."""

    def __init__(
        self,
        *,
        poster: HttpPoster,
        settings: Any = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        self._poster = poster
        self._settings = settings if settings is not None else default_settings
        self._timeout = timeout_seconds

    def push(
        self,
        *,
        publication: PublishedDataset,
        owner_email: Optional[str] = None,
    ) -> OpenMetadataPushResult:
        """Push one publication to OpenMetadata. Returns
        ``OpenMetadataPushResult.success=False`` on any
        failure (disabled / no URL / non-2xx / transport).
        Never raises."""
        if not self._settings.openmetadata_enabled:
            return OpenMetadataPushResult(success=False)
        url_base = (self._settings.openmetadata_url or "").strip()
        if not url_base:
            logger.warning("openmetadata push skipped: enabled=true but URL is empty")
            return OpenMetadataPushResult(success=False)
        try:
            _validate_service_name(self._settings.openmetadata_service_name)
        except InvalidServiceNameError:
            logger.exception("openmetadata service name validation failed")
            return OpenMetadataPushResult(success=False)

        body = build_container_body(
            publication=publication,
            citation_metadata=publication.citation_metadata,
            service_name=self._settings.openmetadata_service_name,
            owner_email=owner_email,
        )
        encoded = json.dumps(body, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_PAYLOAD_BYTES:
            logger.warning(
                "openmetadata body for publication %s exceeds %d bytes; skipping",
                publication.id,
                MAX_PAYLOAD_BYTES,
            )
            return OpenMetadataPushResult(success=False)

        url = f"{url_base.rstrip('/')}{CONTAINERS_PATH}"
        # NOTE: OpenMetadata's Dropwizard backend does NOT honor
        # ``X-HTTP-Method-Override``. The real upsert verb is
        # PUT — the adapter's ``_HttpxPoster.post`` method
        # issues an httpx ``client.put`` under the hood despite
        # the Protocol name. POST against ``/v1/containers``
        # would create-only and 409 on every retry.
        headers = {"Content-Type": "application/json"}
        jwt = (self._settings.openmetadata_jwt or "").strip()
        if jwt:
            headers["Authorization"] = f"Bearer {jwt}"
        try:
            status_code, error = self._poster.post(
                url,
                json_body=body,
                headers=headers,
                timeout=self._timeout,
            )
        except Exception:
            logger.exception("openmetadata poster raised; treating as transport failure")
            return OpenMetadataPushResult(success=False)
        if error is not None:
            logger.warning(
                "openmetadata dispatch failed: status=%s error=%s url=%s",
                status_code,
                error,
                url,
            )
            return OpenMetadataPushResult(success=False)
        if status_code is None or not (200 <= status_code < 300):
            logger.warning(
                "openmetadata dispatch returned non-2xx: status=%s url=%s",
                status_code,
                url,
            )
            return OpenMetadataPushResult(success=False)
        return OpenMetadataPushResult(success=True)


__all__ = [
    "CONTAINERS_PATH",
    "HttpPoster",
    "InvalidServiceNameError",
    "MAX_PAYLOAD_BYTES",
    "OpenMetadataPushResult",
    "OpenMetadataPusher",
    "build_container_body",
    "container_fqn",
]
