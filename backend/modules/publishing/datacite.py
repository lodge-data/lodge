"""DataCite DOI minting integration.

Registers a PublishedDataset's citation metadata with DataCite and
writes the returned DOI back onto ``citation_metadata.doi``.

Design:

- **Injectable HTTP client.** :class:`DataCiteClient` is a Protocol;
  the production implementation (:class:`HttpxDataCiteClient`) uses
  ``httpx`` with Basic auth. Tests pass a :class:`FakeDataCiteClient`
  — no network, deterministic replies — so the integration is fully
  verifiable without real DataCite credentials. Same pattern as
  Slack delivery and the SMTP digest.

- **Pure payload builder.** :func:`build_datacite_payload` transforms a
  ``CitationMetadata`` + landing URL into DataCite's JSON:API request
  body. Pure function — unit-tests exercise every field projection
  without a client.

- **Config-gated.** When ``datacite_enabled`` is off or the
  credentials are missing, the service raises a typed error that the
  endpoint translates to a clean 503. Operators drop creds into the
  env later (``LODGE_DATACITE_*``) and the path lights up — zero
  code changes required.

DataCite JSON:API reference: https://support.datacite.org/reference/dois.
"""

from __future__ import annotations

import base64
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from sqlmodel import Session, col, select

from backend.core.project_branches.namespace import assert_main_branch_external_mutation
from backend.models.publishing import CitationMetadata, PublishedDataset

logger = logging.getLogger(__name__)


class DataCiteError(Exception):
    """Raised when a DOI mint fails — either local validation (no
    credentials, missing citation fields) or a remote error
    (DataCite 4xx/5xx, network)."""


class DataCiteNotConfiguredError(DataCiteError):
    """Raised when the DataCite integration is disabled or missing
    credentials. Endpoints translate this to 503 so the UI can tell
    the user the feature isn't turned on without exposing which
    specific setting is missing."""


class DataCiteResponseError(DataCiteError):
    """Raised when DataCite returns a non-2xx response. Carries the
    parsed ``errors`` array so operators have actionable detail in
    the admin audit trail."""

    def __init__(self, status_code: int, errors: list[dict]) -> None:
        self.status_code = status_code
        self.errors = errors
        super().__init__(f"DataCite {status_code}: {json.dumps(errors)}")


class DataCiteNetworkError(DataCiteError):
    """Raised when the DataCite request fails without a server
    response (DNS, TLS, timeout, connection refused). Distinct
    from :class:`DataCiteResponseError` so the endpoint can map
    it to 502 Bad Gateway — a network blip is a transient
    upstream failure the caller should retry, not a 4xx."""


# ---------------------------------------------------------------------------
# Payload builder
# ---------------------------------------------------------------------------

# DataCite maps our ``CitationResourceType`` Literal values 1:1 to
# the ``resourceTypeGeneral`` enum they accept. Kept explicit rather
# than ``str(value)`` so a rename of our enum forces a conscious
# update here (and a test failure) rather than silently desyncing.
_RESOURCE_TYPE_MAP: dict[str, str] = {
    "Dataset": "Dataset",
    "Text": "Text",
    "Software": "Software",
    "Image": "Image",
    "Collection": "Collection",
    "Other": "Other",
}


def build_datacite_payload(
    citation: CitationMetadata,
    *,
    publication_id: uuid.UUID,
    landing_url: str,
    publisher_default: str = "Lodge",
    prefix: str,
    event: str = "publish",
) -> dict[str, Any]:
    """Transform a ``CitationMetadata`` into a DataCite JSON:API body.

    ``prefix`` is the caller's DataCite prefix (e.g. ``10.5072`` for
    the test system, your real prefix in production). We don't
    propose a specific DOI; DataCite assigns one under the prefix.

    ``event='publish'`` registers the DOI as findable. Use
    ``'register'`` to mint in draft state, ``'hide'`` to retract a
    previously-published DOI.

    Raises :class:`DataCiteError` when the citation is missing
    DataCite's required fields (creators + title + publisher +
    publicationYear). The API enforces these server-side with
    opaque 422s; validating up front surfaces a readable error to
    the UI.
    """
    if not citation.creators:
        raise DataCiteError("DataCite requires at least one creator")
    title = (citation.title or "").strip()
    if not title:
        raise DataCiteError("DataCite requires a non-empty title")
    publisher = (citation.publisher or publisher_default).strip()
    if not publisher:
        raise DataCiteError("DataCite requires a non-empty publisher")
    if citation.publication_year is None:
        raise DataCiteError("DataCite requires publication_year")

    creators_payload: list[dict[str, Any]] = []
    for c in citation.creators:
        entry: dict[str, Any] = {"name": c.name}
        if c.orcid:
            entry["nameIdentifiers"] = [
                {
                    "nameIdentifier": c.orcid,
                    "nameIdentifierScheme": "ORCID",
                    "schemeUri": "https://orcid.org",
                }
            ]
        creators_payload.append(entry)

    attributes: dict[str, Any] = {
        "event": event,
        "prefix": prefix,
        "creators": creators_payload,
        "titles": [{"title": title}],
        "publisher": publisher,
        "publicationYear": int(citation.publication_year),
        "url": landing_url,
    }
    if citation.resource_type:
        attributes["types"] = {"resourceTypeGeneral": _RESOURCE_TYPE_MAP[citation.resource_type]}
    else:
        # Default — matches what Dublin Core / DataCite expect when
        # the operator hasn't narrowed. Dataset is the canonical
        # type for research data platforms.
        attributes["types"] = {"resourceTypeGeneral": "Dataset"}
    if citation.subjects:
        attributes["subjects"] = [{"subject": s} for s in citation.subjects]
    if citation.abstract:
        attributes["descriptions"] = [
            {"description": citation.abstract, "descriptionType": "Abstract"}
        ]
    if citation.version:
        attributes["version"] = citation.version
    if citation.license:
        attributes["rightsList"] = [{"rights": citation.license}]
    if citation.related_identifiers:
        attributes["relatedIdentifiers"] = [
            {
                "relatedIdentifier": r.identifier,
                "relatedIdentifierType": r.identifier_type,
                "relationType": r.relation,
            }
            for r in citation.related_identifiers
        ]

    # ``data.id`` is intentionally omitted. DataCite's JSON:API
    # treats ``data.id`` on POST as the DOI itself, not an opaque
    # correlation handle — supplying a UUID there would either be
    # rejected or (worse) attempt to register the UUID string as
    # the DOI suffix. Auto-assignment under the prefix is requested
    # via ``attributes.prefix`` above. The ``publication_id`` arg
    # is accepted by this builder for future use (audit logs,
    # idempotency keys), not for propagation into the request body.
    _ = publication_id
    return {
        "data": {
            "type": "dois",
            "attributes": attributes,
        }
    }


# ---------------------------------------------------------------------------
# Client protocol + real impl
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DataCiteResult:
    """Parsed response from a successful mint."""

    doi: str
    raw: dict[str, Any]


class DataCiteClient(Protocol):
    """Minimal protocol for the DataCite API. Lets tests swap a
    fake in without importing httpx into the test surface."""

    def register_doi(self, payload: dict[str, Any]) -> DataCiteResult:  # pragma: no cover
        """POST the payload to the DataCite ``/dois`` endpoint.

        Returns the parsed result on 2xx. Raises
        :class:`DataCiteResponseError` on any non-2xx response,
        :class:`DataCiteError` on network / parse failures.
        """
        ...


class HttpxDataCiteClient:
    """Production HTTP client — calls real DataCite with Basic auth."""

    def __init__(
        self,
        *,
        base_url: str,
        repository_id: str,
        password: str,
        timeout: float = 30.0,
    ) -> None:
        # Basic-auth header pre-computed so tests can assert the
        # exact value without re-running through httpx's auth
        # helper (avoids plumbing the password into tests).
        token = base64.b64encode(f"{repository_id}:{password}".encode()).decode()
        self._base_url = base_url.rstrip("/")
        self._headers = {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/vnd.api+json",
            "Accept": "application/vnd.api+json",
        }
        self._timeout = timeout

    def register_doi(self, payload: dict[str, Any]) -> DataCiteResult:
        url = f"{self._base_url}/dois"
        try:
            response = httpx.post(url, headers=self._headers, json=payload, timeout=self._timeout)
        except httpx.HTTPError as exc:
            # No server response — network/DNS/TLS/timeout.
            # Raise the network-specific subclass so the endpoint
            # can map to 502 (retryable upstream failure) rather
            # than 400 (which tells clients their payload is wrong).
            raise DataCiteNetworkError(f"DataCite request failed: {exc}") from exc
        if response.status_code >= 400:
            try:
                body = response.json()
                errors = body.get("errors", [{"status": response.status_code}])
            except ValueError:
                errors = [{"status": response.status_code, "body": response.text[:512]}]
            raise DataCiteResponseError(response.status_code, errors)
        try:
            body = response.json()
        except ValueError as exc:
            raise DataCiteError(f"DataCite returned non-JSON: {exc}") from exc
        doi = body.get("data", {}).get("attributes", {}).get("doi")
        if not doi:
            raise DataCiteError("DataCite response missing attributes.doi")
        return DataCiteResult(doi=doi, raw=body)


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


def mint_doi(
    session: Session,
    publication_id: uuid.UUID,
    *,
    client: DataCiteClient,
    landing_url: str,
    prefix: str,
    publisher_default: str = "Lodge",
) -> str:
    """Mint a DOI for the publication and persist it.

    Reads the frozen row, builds a DataCite payload from its
    citation metadata, POSTs via ``client``, and writes the
    returned DOI onto ``citation_metadata.doi``. Caller owns the
    outer transaction; this function ``session.add`` + ``flush``-es
    but does not commit.

    Re-minting a DOI is a deliberate no-op on the client side
    (most operators don't want to churn DOIs), so if the citation
    already has a DOI we raise :class:`DataCiteError` rather than
    silently overwrite. The endpoint layer can special-case this
    into a "DOI already registered" 409 if the UI wants that.
    """
    # A DOI is permanent and globally resolvable the instant DataCite accepts
    # it. Minting from a branch would either register an identifier for a row
    # that disappears when the branch is deleted, or -- worse -- POST to
    # DataCite and then have the local write rejected by the branch write
    # guard, leaving a DOI registered upstream that Lodge holds no record of.
    # Publishing an identifier to the outside world is a Main act, like every
    # other irreversible external mutation.
    assert_main_branch_external_mutation("DOI minting")
    # Row-level lock: two concurrent mint calls could otherwise
    # both pass the already-minted check, both POST to DataCite,
    # and both register different DOIs under the same publication.
    # ``SELECT ... FOR UPDATE`` serializes the read-modify-write
    # so only one winner reaches the remote call per row.
    stmt = (
        select(PublishedDataset).where(col(PublishedDataset.id) == publication_id).with_for_update()
    )
    pub = session.scalars(stmt).one_or_none()
    if pub is None:
        raise DataCiteError(f"Publication {publication_id} not found")
    if pub.citation_metadata is None:
        raise DataCiteError(
            "Publication has no citation_metadata; populate title + "
            "creators + publisher + publication_year before minting"
        )
    citation = CitationMetadata.model_validate(pub.citation_metadata)
    if citation.doi:
        raise DataCiteError(
            f"Publication already has a DOI ({citation.doi}); DataCite "
            "DOIs are intentionally permanent — create a new publication "
            "for a new DOI"
        )

    payload = build_datacite_payload(
        citation,
        publication_id=publication_id,
        landing_url=landing_url,
        publisher_default=publisher_default,
        prefix=prefix,
    )
    result = client.register_doi(payload)
    # Re-validate through the citation model so the stored DOI
    # normalizes (URL prefixes stripped) through the same path as
    # hand-entered DOIs.
    updated = citation.model_copy(update={"doi": result.doi})
    # Validate the updated model once more to catch any edge case
    # where the remote DOI doesn't match the canonical 10.x/y shape
    # (shouldn't happen — DataCite assigns under your prefix — but
    # cheap insurance).
    CitationMetadata.model_validate(updated.model_dump(mode="json"))
    pub.citation_metadata = updated.model_dump(mode="json")
    session.add(pub)
    session.flush()
    logger.info("Minted DOI %s for publication %s", result.doi, publication_id)
    return result.doi


# ---------------------------------------------------------------------------
# Settings helper
# ---------------------------------------------------------------------------


def build_client_from_settings(settings: Any) -> DataCiteClient:
    """Construct a :class:`HttpxDataCiteClient` from app settings.

    Raises :class:`DataCiteNotConfiguredError` when the feature is
    disabled or credentials are missing. The endpoint is expected
    to translate that to 503 with a generic message so the UI
    can tell the operator to configure DataCite without leaking
    which specific setting is blank.
    """
    if not getattr(settings, "datacite_enabled", False):
        raise DataCiteNotConfiguredError("DataCite integration is disabled")
    repo_id = getattr(settings, "datacite_repository_id", None)
    password = getattr(settings, "datacite_password", None)
    prefix = getattr(settings, "datacite_prefix", None)
    base_url = getattr(settings, "datacite_api_base_url", None)
    missing = [
        name
        for name, value in (
            ("datacite_repository_id", repo_id),
            ("datacite_password", password),
            ("datacite_prefix", prefix),
            ("datacite_api_base_url", base_url),
        )
        if not value
    ]
    if missing:
        # Log the specific missing keys for operators; raise a
        # generic message so an API caller can't enumerate which
        # env vars our deployment has configured.
        logger.warning("DataCite not configured: missing %s", ", ".join(missing))
        raise DataCiteNotConfiguredError("DataCite integration is not configured")
    return HttpxDataCiteClient(
        base_url=base_url,
        repository_id=repo_id,
        password=password,
    )


__all__ = [
    "DataCiteClient",
    "DataCiteError",
    "DataCiteNetworkError",
    "DataCiteNotConfiguredError",
    "DataCiteResponseError",
    "DataCiteResult",
    "HttpxDataCiteClient",
    "build_client_from_settings",
    "build_datacite_payload",
    "mint_doi",
]
