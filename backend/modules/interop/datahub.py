"""DataHub-compatible metadata export.

DataHub (LinkedIn open-source / Acryl Cloud) is the de-facto
data catalog that institutional research platforms increasingly
deploy alongside Lodge. Pushing publication metadata into
DataHub lets dataset search hit both stores from one query.

This module is the **adapter at the boundary**: pure builders
turn ``PublishedDataset`` + ``CitationMetadata`` into DataHub
``MetadataChangeProposal`` (MCP) JSON, and the ``DataHubPusher``
class POSTs them to a configured GMS endpoint with an
injected ``HttpPoster`` (matches the alert / webhook / Slack /
OpenLineage pattern).

URN scheme: per DataHub convention,
``urn:li:dataset:(urn:li:dataPlatform:<platform>,<name>,<env>)``
where ``platform`` is the deployment's
``datahub_platform_name`` setting (default ``lodge``),
``env`` is ``datahub_env`` (default ``PROD``), and ``name`` is
the publication's UUID. Using the UUID rather than a label
avoids collisions when two publications share a label and
gives DataHub a stable identifier across renames.

Aspects emitted per push (per DataHub's MCP schema):
  - ``datasetProperties``: name, description, customProperties
  - ``ownership``: publisher email when known

Cross-system asset mapping (linking DataHub URNs back to
Lodge publications via DataHub's "Sources" page) is handled
on the DataHub side — admins point at
``LODGE_FRONTEND_URL/publications/<id>`` for the externalUrl
field on each entity.

Disabled mode: ``DataHubPusher.push`` short-circuits when
``settings.datahub_enabled`` is False or the GMS URL is empty.
The admin preview endpoint always builds the JSON regardless of
the flag — operators inspect what WOULD be sent before they
enable.

Fail-open: every dispatch path logs at WARNING and returns
without raising. DataHub push is auxiliary — a catalog outage
must not block the underlying publication workflow.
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


# DataHub MCP REST endpoint path. The pusher composes this onto
# ``settings.datahub_gms_url``. Pinned because changing the
# DataHub API path requires a coordinated upgrade between
# Lodge + DataHub server.
INGEST_PATH = "/aspects?action=ingestProposal"

# Aspect names recognized by DataHub's MetadataChangeProposal
# schema. We emit two per publication.
ASPECT_DATASET_PROPERTIES = "datasetProperties"
ASPECT_OWNERSHIP = "ownership"

# Cap on the JSON payload body. DataHub accepts much larger
# events; the cap protects Lodge's outbound bandwidth +
# matches the inbound OpenLineage ingest cap (1 MB).
MAX_PAYLOAD_BYTES = 1 * 1024 * 1024

# Platform-name allowlist regex. DataHub uses platform names in
# URNs which are then URL-encoded; restricting here to a tame
# allowlist avoids feeding control characters / ``)`` chars
# into URN-parsing code on the receiver side.
_PLATFORM_NAME_RE = re.compile(r"^[a-z0-9_-]{1,64}$")
_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")


class InvalidPlatformError(ValueError):
    """Raised when ``datahub_platform_name`` doesn't match the
    allowlist. Endpoint maps this to 422."""


class InvalidEnvError(ValueError):
    """Raised when ``datahub_env`` isn't an uppercase identifier."""


class HttpPoster(Protocol):
    """Same shape as the OpenLineage emitter's poster — tests
    pass a fake. The contract: NO raises, return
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
        short string ONLY on transport failure (DNS / TCP / TLS /
        timeout). Implementations MUST NOT raise."""
        ...


def _validate_config(*, platform_name: str, env: str) -> None:
    if not _PLATFORM_NAME_RE.match(platform_name):
        raise InvalidPlatformError(
            f"datahub_platform_name {platform_name!r} must match {_PLATFORM_NAME_RE.pattern}"
        )
    if not _ENV_RE.match(env):
        raise InvalidEnvError(
            f"datahub_env {env!r} must match {_ENV_RE.pattern} (uppercase identifier)"
        )


def dataset_urn(*, platform_name: str, env: str, publication_id: str) -> str:
    """Compose the DataHub URN for one publication.

    Per DataHub spec: ``urn:li:dataset:(urn:li:dataPlatform:<P>,<N>,<E>)``.
    The publication UUID is the name; using a UUID dodges
    collisions on label renames and gives DataHub a stable id
    that survives admin edits.
    """
    _validate_config(platform_name=platform_name, env=env)
    return f"urn:li:dataset:(urn:li:dataPlatform:{platform_name},{publication_id},{env})"


@dataclass(frozen=True)
class DataHubPushResult:
    success: bool
    aspects_pushed: int


def build_dataset_properties_aspect(
    *,
    publication: PublishedDataset,
    citation_metadata: Optional[dict],
    frontend_url: Optional[str] = None,
) -> dict[str, Any]:
    """Build the ``datasetProperties`` aspect — DataHub's
    canonical dataset-level metadata blob. Maps the Lodge
    publication + citation onto DataHub's expected fields.

    External URL: ``<frontend_url>/publications/<id>`` so a
    DataHub user clicking through lands on the Lodge
    publication page. Empty when ``frontend_url`` isn't
    configured — DataHub tolerates the absence.

    ``frontend_url`` is injected to keep the function purely
    functional. Falls back to ``settings.frontend_url`` when
    not supplied so existing callers don't need to thread it.
    """
    cm = citation_metadata or {}
    base_url = frontend_url if frontend_url is not None else (default_settings.frontend_url or "")

    name = _safe_str(cm.get("title")) or publication.label
    description = _safe_str(cm.get("abstract")) or _safe_str(publication.description) or None

    custom_properties: dict[str, str] = {}
    if publication.source_type:
        custom_properties["sourceType"] = publication.source_type
    if publication.visibility:
        custom_properties["visibility"] = publication.visibility
    publisher = _safe_str(cm.get("publisher"))
    if publisher:
        custom_properties["publisher"] = publisher
    license_value = _safe_str(cm.get("license"))
    if license_value:
        custom_properties["license"] = license_value
    doi = _safe_str(cm.get("doi"))
    if doi:
        # DataHub treats customProperties as opaque strings; we
        # store the canonical bare DOI form and let consumers
        # build URLs.
        custom_properties["doi"] = doi
    year = cm.get("publication_year")
    if isinstance(year, int) and 1600 <= year <= 9999:
        custom_properties["publicationYear"] = str(year)

    aspect: dict[str, Any] = {
        "name": name,
        "customProperties": custom_properties,
    }
    if description:
        aspect["description"] = description

    clean_base = (base_url or "").rstrip("/")
    if clean_base:
        aspect["externalUrl"] = f"{clean_base}/publications/{publication.id}"

    return aspect


_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def build_ownership_aspect(
    *, publication: PublishedDataset, owner_email: Optional[str]
) -> Optional[dict[str, Any]]:
    """Build the ``ownership`` aspect — publisher's contact info.

    Returns ``None`` when no owner email is known so we don't
    push a half-populated aspect.

    DataHub's ownership URN format:
    ``urn:li:corpuser:<email>``. We strip ALL ASCII control
    characters (``\\x00`` through ``\\x1f`` + ``\\x7f``) so a
    hand-edited User.email containing nulls / vertical tabs /
    DEL bytes can't produce a malformed URN that confuses
    DataHub's URN parser. The ``@`` check provides a minimal
    sanity gate.
    """
    if not owner_email:
        return None
    cleaned = _CONTROL_CHAR_RE.sub("", owner_email).strip()[:256]
    if not cleaned or "@" not in cleaned:
        return None
    return {
        "owners": [
            {
                "owner": f"urn:li:corpuser:{cleaned}",
                "type": "DATAOWNER",
            }
        ],
        "lastModified": {
            "time": int(publication.created_at.timestamp() * 1000),
            "actor": "urn:li:corpuser:lodge",
        },
    }


def build_mcp(
    *,
    urn: str,
    aspect_name: str,
    aspect_value: dict[str, Any],
) -> dict[str, Any]:
    """Wrap an aspect in the DataHub MCP envelope.

    Per DataHub spec, the aspect VALUE goes in the request as a
    JSON-encoded STRING (``contentType: application/json``).
    DataHub's REST shim parses it back. This is a quirk of
    DataHub's GMS API — not a wire-level optimization but a
    historical artifact.
    """
    return {
        "proposal": {
            "entityType": "dataset",
            "entityUrn": urn,
            "changeType": "UPSERT",
            "aspectName": aspect_name,
            "aspect": {
                "value": json.dumps(aspect_value, separators=(",", ":")),
                "contentType": "application/json",
            },
        }
    }


class DataHubPusher:
    """Façade over the MCP builders + injected HTTP poster.

    Construction is cheap. ``push`` short-circuits when the
    feature flag is off, so callers wire the pusher in
    unconditionally and let operators flip the flag.
    """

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
    ) -> DataHubPushResult:
        """Push one publication's aspects to DataHub. Returns
        ``DataHubPushResult.success=False`` on any failure
        (disabled / no endpoint / non-2xx / transport).
        Never raises — catalog outages must not block the
        publish workflow."""
        if not self._settings.datahub_enabled:
            return DataHubPushResult(success=False, aspects_pushed=0)
        gms = (self._settings.datahub_gms_url or "").strip()
        if not gms:
            logger.warning("datahub push skipped: enabled=true but GMS URL is empty")
            return DataHubPushResult(success=False, aspects_pushed=0)
        try:
            urn = dataset_urn(
                platform_name=self._settings.datahub_platform_name,
                env=self._settings.datahub_env,
                publication_id=str(publication.id),
            )
        except (InvalidPlatformError, InvalidEnvError):
            logger.exception("datahub URN build failed")
            return DataHubPushResult(success=False, aspects_pushed=0)

        aspects: list[tuple[str, dict[str, Any]]] = []
        props = build_dataset_properties_aspect(
            publication=publication,
            citation_metadata=publication.citation_metadata,
        )
        aspects.append((ASPECT_DATASET_PROPERTIES, props))
        ownership = build_ownership_aspect(publication=publication, owner_email=owner_email)
        if ownership is not None:
            aspects.append((ASPECT_OWNERSHIP, ownership))

        url = f"{gms.rstrip('/')}{INGEST_PATH}"
        headers = {"Content-Type": "application/json"}
        token = (self._settings.datahub_token or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"

        pushed = 0
        for aspect_name, aspect_value in aspects:
            mcp = build_mcp(urn=urn, aspect_name=aspect_name, aspect_value=aspect_value)
            # Bound per-aspect payload size — defensive against
            # a citation row with megabytes of customProperties.
            encoded = json.dumps(mcp, separators=(",", ":")).encode("utf-8")
            if len(encoded) > MAX_PAYLOAD_BYTES:
                logger.warning(
                    "datahub aspect %s for urn %s exceeds %d bytes; skipping",
                    aspect_name,
                    urn,
                    MAX_PAYLOAD_BYTES,
                )
                continue
            try:
                status_code, error = self._poster.post(
                    url,
                    json_body=mcp,
                    headers=headers,
                    timeout=self._timeout,
                )
            except Exception:
                # Defense-in-depth: poster contract forbids
                # raises but a buggy impl shouldn't take down
                # the publish workflow. Per the docstring
                # contract, ANY failure → success=False
                # (even after a partial push); aspects_pushed
                # stays as a diagnostic counter.
                logger.exception("datahub poster raised; treating as transport failure")
                return DataHubPushResult(success=False, aspects_pushed=pushed)
            if error is not None:
                logger.warning(
                    "datahub dispatch failed: aspect=%s status=%s err=%s url=%s",
                    aspect_name,
                    status_code,
                    error,
                    url,
                )
                return DataHubPushResult(success=False, aspects_pushed=pushed)
            if status_code is None or not (200 <= status_code < 300):
                logger.warning(
                    "datahub dispatch returned non-2xx: aspect=%s status=%s url=%s",
                    aspect_name,
                    status_code,
                    url,
                )
                return DataHubPushResult(success=False, aspects_pushed=pushed)
            pushed += 1

        return DataHubPushResult(success=pushed == len(aspects), aspects_pushed=pushed)


def _safe_str(value: Any) -> Optional[str]:
    """Coerce defensively against JSONB drift (the same helper
    used in the JSON-LD adapter)."""
    if value is None or not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


__all__ = [
    "ASPECT_DATASET_PROPERTIES",
    "ASPECT_OWNERSHIP",
    "DataHubPushResult",
    "DataHubPusher",
    "HttpPoster",
    "INGEST_PATH",
    "InvalidEnvError",
    "InvalidPlatformError",
    "MAX_PAYLOAD_BYTES",
    "build_dataset_properties_aspect",
    "build_mcp",
    "build_ownership_aspect",
    "dataset_urn",
]
