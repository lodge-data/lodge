"""OAI-PMH 2.0 endpoint for research-repository harvesters.

OAI-PMH (Open Archives Initiative Protocol for Metadata
Harvesting) is the standard XML protocol that institutional
repositories — DSpace, BASE, OAIster, CORE, OpenAIRE — use to
discover and ingest publication metadata. Exposing it lets
Lodge publications surface in those discovery services with
zero per-repository custom integration.

Spec: http://www.openarchives.org/OAI/openarchivesprotocol.html

This module implements the six standard verbs:

  Identify           — describe the repository (one response)
  ListMetadataFormats — what formats we can serve (oai_dc only)
  ListSets           — taxonomies (we return ``noSetHierarchy``;
                        publications cross-cut projects)
  ListIdentifiers    — list record identifiers, paged
  ListRecords        — list full records, paged
  GetRecord          — fetch one record by identifier

Mapping: PublishedDataset → Dublin Core (oai_dc). The mapping
mirrors the schema.org/Dataset adapter, just in DC's
flatter shape:

  CitationMetadata.title (or .label)        → dc:title
  CitationMetadata.abstract (or .description) → dc:description
  CitationCreator.name                      → dc:creator
  CitationMetadata.publisher                → dc:publisher
  CitationMetadata.subjects                 → dc:subject (per)
  CitationMetadata.publication_year         → dc:date (year)
  CitationMetadata.doi                      → dc:identifier
                                               (https://doi.org/...)
  CitationMetadata.license                  → dc:rights
  source_type                               → dc:type

Visibility: only ``visibility=='org'`` and non-archived rows
surface. Personal publications are private — surfacing them
would expose draft research to public crawlers.

Tenant scope: legacy single-tenant deployments share one
harvester namespace (NULL tenant). Once tenant scoping is in
effect, the OAI-PMH repository identifier embeds the tenant id
and only that tenant's publications surface — registries treat
each tenant as a distinct repository.

Resumption tokens: paged responses carry an opaque base64-
encoded JSON cursor: ``{"o": <offset>, "f": "<from>", "u":
"<until>"}``. Tampered tokens yield ``badResumptionToken``.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional
from xml.sax.saxutils import escape as _xml_escape

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.publishing import PublishedDataset
from backend.modules.interop.oai_pmh_protocol import (
    ABSTRACT_RENDER_CAP,
    DC_METADATA_PREFIX,
    DC_NAMESPACE,
    ERROR_BAD_ARGUMENT,
    ERROR_BAD_RESUMPTION_TOKEN,
    ERROR_BAD_VERB,
    ERROR_CANNOT_DISSEMINATE_FORMAT,
    ERROR_ID_DOES_NOT_EXIST,
    ERROR_NO_RECORDS_MATCH,
    ERROR_NO_SET_HIERARCHY,
    OAI_DC_NAMESPACE,
    OAI_DC_SCHEMA,
    OAI_NAMESPACE,
    OAI_PMH_VERSION,
    OAI_SCHEMA,
    PAGE_SIZE,
    PROTOCOL_GRANULARITY,
    OaiError,
    decode_resumption_token,
    encode_resumption_token,
    format_oai_datetime,
    make_identifier,
    parse_identifier,
    parse_oai_datetime,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Database query for paged + filtered results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PagedResult:
    rows: list[PublishedDataset]
    total: int


def fetch_publications(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    from_dt: Optional[datetime] = None,
    until_dt: Optional[datetime] = None,
    offset: int = 0,
    limit: int = PAGE_SIZE,
) -> PagedResult:
    """Fetch a page of harvestable publications.

    Filters:
      - ``visibility == 'org'`` (personal stays private)
      - ``archived_at IS NULL``
      - tenant scope (NULL tenant matches NULL rows only)
      - ``created_at`` ∈ [from_dt, until_dt] when supplied

    Order: ``created_at`` ascending so resumption tokens stay
    stable across requests — newest-last means a record added
    mid-harvest reliably appears at the END of the next page.
    Reverse order would let new records skip the cursor.
    """
    base = (
        select(PublishedDataset)
        .where(PublishedDataset.visibility == "org")
        .where(col(PublishedDataset.archived_at).is_(None))
    )
    if tenant_id is None:
        base = base.where(col(PublishedDataset.tenant_id).is_(None))
    else:
        base = base.where(col(PublishedDataset.tenant_id) == tenant_id)
    if from_dt is not None:
        base = base.where(col(PublishedDataset.created_at) >= from_dt)
    if until_dt is not None:
        base = base.where(col(PublishedDataset.created_at) <= until_dt)

    # Two-query paging: SELECT COUNT(*) for completeListSize +
    # a LIMIT/OFFSET-bounded SELECT for the page rows. Loading
    # every matching row into Python — even for the `total`
    # count — would let an unauth crawler hit a tenant with
    # 10k+ publications and force a full table-scan-into-memory
    # per page request, with the JSONB ``payload`` blobs
    # blowing up RAM. Endpoint is unauth so this is a real DoS
    # vector; the SQL-side cap is the right defense.
    count_stmt = select(func.count()).select_from(base.subquery())
    total_raw = session.scalar(count_stmt)
    total = int(total_raw) if total_raw is not None else 0
    paged_stmt = base.order_by(col(PublishedDataset.created_at).asc()).offset(offset).limit(limit)
    paged = list(session.scalars(paged_stmt))
    return PagedResult(rows=paged, total=total)


# ---------------------------------------------------------------------------
# XML builders
# ---------------------------------------------------------------------------


def _xml_text(value: Any) -> str:
    """Defensive escape for any string that lands inside an
    XML element's text content. Numeric / non-string values
    are coerced to string first."""
    return _xml_escape(str(value), {'"': "&quot;", "'": "&apos;"})


def _request_attrs(args: dict[str, str]) -> str:
    """Build the XML attribute string for the ``<request>``
    element. The spec says every argument the harvester sent
    (other than the request URL itself) MUST be echoed."""
    if not args:
        return ""
    return " " + " ".join(f'{_xml_text(k)}="{_xml_text(v)}"' for k, v in sorted(args.items()))


def build_envelope(
    *,
    response_date: datetime,
    request_url: str,
    request_args: dict[str, str],
    body: str,
) -> str:
    """Wrap a verb's response body in the OAI-PMH envelope.

    All five non-error verb responses share this shell:
    ``<OAI-PMH>``, ``<responseDate>``, ``<request>``, then the
    verb-specific element. Errors share the same shell but with
    an ``<error>`` instead of the verb element.

    Per spec §3.2: when the verb is illegal (``badVerb`` /
    ``badArgument`` for missing verb), the ``<request>`` element
    MUST omit verb-related attributes. Empty-string attribute is
    not the same as omission and trips strict harvester
    validators, so we conditionally emit ``verb=`` only when
    it's set and non-empty.
    """
    verb_value = request_args.get("verb", "")
    other_args = {k: v for k, v in request_args.items() if k != "verb"}
    if verb_value:
        request_attrs = f'verb="{_xml_text(verb_value)}"' + _request_attrs(other_args)
        request_open = f"<request {request_attrs}>"
    else:
        # No verb attribute when verb is illegal/missing.
        request_open = "<request>"
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<OAI-PMH xmlns="{OAI_NAMESPACE}" '
        f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'xsi:schemaLocation="{OAI_NAMESPACE} {OAI_SCHEMA}">\n'
        f"  <responseDate>{format_oai_datetime(response_date)}</responseDate>\n"
        f"  {request_open}{_xml_text(request_url)}</request>\n"
        f"  {body}\n"
        f"</OAI-PMH>\n"
    )


def build_error(error: OaiError) -> str:
    """Render an OAI-PMH error element. Only ``code`` is
    required by the schema; ``message`` is optional but
    standard registries use it for diagnostics so we always
    include it."""
    return f'<error code="{_xml_text(error.code)}">{_xml_text(error.message)}</error>'


def build_identify(
    *,
    repository_name: str,
    base_url: str,
    admin_email: str,
    earliest_datestamp: datetime,
) -> str:
    """The ``Identify`` verb response. Reports the four
    required fields per spec + admin contact when set.

    ``earliest_datestamp`` is the oldest harvestable record's
    ``created_at`` — registries use it to size their initial
    backfill window. We compute it on demand at request time
    rather than caching, since it's one indexed MIN query per
    Identify call (an extreme low-traffic verb)."""
    body_parts = [
        "<Identify>",
        f"<repositoryName>{_xml_text(repository_name)}</repositoryName>",
        f"<baseURL>{_xml_text(base_url)}</baseURL>",
        f"<protocolVersion>{OAI_PMH_VERSION}</protocolVersion>",
    ]
    if admin_email:
        body_parts.append(f"<adminEmail>{_xml_text(admin_email)}</adminEmail>")
    body_parts.extend(
        [
            f"<earliestDatestamp>{format_oai_datetime(earliest_datestamp)}</earliestDatestamp>",
            # ``transient`` = no permanence guarantee on deletes.
            # The spec's other options (``persistent``, ``no``)
            # both make stronger promises than we can keep:
            # publications can be unpublished, archived, or
            # deleted.
            "<deletedRecord>transient</deletedRecord>",
            f"<granularity>{PROTOCOL_GRANULARITY}</granularity>",
            "</Identify>",
        ]
    )
    return "".join(body_parts)


def build_list_metadata_formats(*, identifier: Optional[str] = None) -> str:
    """Per spec: a single ``<metadataFormat>`` for ``oai_dc``,
    the only mandatory format. ``identifier`` argument is
    accepted but ignored for our case (every record supports
    the same format)."""
    _ = identifier  # signature compat
    return (
        "<ListMetadataFormats>"
        "<metadataFormat>"
        f"<metadataPrefix>{DC_METADATA_PREFIX}</metadataPrefix>"
        f"<schema>{OAI_DC_SCHEMA}</schema>"
        f"<metadataNamespace>{OAI_DC_NAMESPACE}</metadataNamespace>"
        "</metadataFormat>"
        "</ListMetadataFormats>"
    )


def build_list_sets() -> str:
    """We don't expose set hierarchies — publications crosscut
    projects + tenants, and forcing harvesters to enumerate
    sets adds friction without discovery value."""
    return build_error(OaiError(ERROR_NO_SET_HIERARCHY, "this repository does not expose sets"))


def build_record_header(
    *,
    identifier: str,
    datestamp: datetime,
) -> str:
    """The ``<header>`` element wraps every record's metadata."""
    return (
        "<header>"
        f"<identifier>{_xml_text(identifier)}</identifier>"
        f"<datestamp>{format_oai_datetime(datestamp)}</datestamp>"
        "</header>"
    )


def build_dc_metadata(*, publication: PublishedDataset) -> str:
    """Render one publication as ``oai_dc:dc`` metadata.

    Mirrors the schema.org adapter — same fallback chain
    on ``citation_metadata`` JSONB drift (publication-level
    columns when the citation row is malformed)."""
    cm = publication.citation_metadata or {}

    def _safe_str(v: Any) -> Optional[str]:
        if not isinstance(v, str):
            return None
        cleaned = v.strip()
        return cleaned or None

    title = _safe_str(cm.get("title")) or publication.label
    description = _safe_str(cm.get("abstract")) or _safe_str(publication.description) or None
    if description is not None and len(description) > ABSTRACT_RENDER_CAP:
        # Truncate with an ellipsis marker so consumers can
        # detect the cut.
        description = description[: ABSTRACT_RENDER_CAP - 1] + "…"

    parts = [
        f'<oai_dc:dc xmlns:oai_dc="{OAI_DC_NAMESPACE}" '
        f'xmlns:dc="{DC_NAMESPACE}" '
        f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'xsi:schemaLocation="{OAI_DC_NAMESPACE} {OAI_DC_SCHEMA}">',
        f"<dc:title>{_xml_text(title)}</dc:title>",
    ]
    if description:
        parts.append(f"<dc:description>{_xml_text(description)}</dc:description>")

    creators = cm.get("creators")
    if isinstance(creators, list):
        for c in creators:
            if isinstance(c, dict):
                name = _safe_str(c.get("name"))
                if name:
                    parts.append(f"<dc:creator>{_xml_text(name)}</dc:creator>")

    publisher = _safe_str(cm.get("publisher"))
    if publisher:
        parts.append(f"<dc:publisher>{_xml_text(publisher)}</dc:publisher>")

    subjects = cm.get("subjects")
    if isinstance(subjects, list):
        for s in subjects:
            value: Optional[str] = None
            if isinstance(s, dict):
                value = _safe_str(s.get("subject"))
            else:
                value = _safe_str(s)
            if value:
                parts.append(f"<dc:subject>{_xml_text(value)}</dc:subject>")

    year = cm.get("publication_year")
    if isinstance(year, int) and 1600 <= year <= 9999:
        parts.append(f"<dc:date>{year}</dc:date>")
    else:
        parts.append(f"<dc:date>{format_oai_datetime(publication.created_at)}</dc:date>")

    doi = _safe_str(cm.get("doi"))
    if doi:
        # Same canonicalization as JSON-LD: bare → URL form.
        if not doi.lower().startswith(("https://doi.org/", "http://doi.org/")):
            doi = f"https://doi.org/{doi}"
        parts.append(f"<dc:identifier>{_xml_text(doi)}</dc:identifier>")

    license_value = _safe_str(cm.get("license"))
    if license_value:
        parts.append(f"<dc:rights>{_xml_text(license_value)}</dc:rights>")

    if publication.source_type:
        parts.append(f"<dc:type>{_xml_text(publication.source_type)}</dc:type>")

    parts.append("</oai_dc:dc>")
    return "".join(parts)


def build_record(
    *,
    publication: PublishedDataset,
    repo_id: str,
) -> str:
    """One ``<record>`` element with header + metadata."""
    identifier = make_identifier(repo_id, publication.id)
    return (
        "<record>"
        + build_record_header(
            identifier=identifier,
            datestamp=publication.created_at,
        )
        + "<metadata>"
        + build_dc_metadata(publication=publication)
        + "</metadata>"
        + "</record>"
    )


def build_resumption_token_element(
    *,
    token: Optional[str],
    cursor: int,
    complete_list_size: int,
) -> str:
    """Per spec: ``resumptionToken`` element MUST appear in the
    last response of an incomplete list (with empty content)
    AND in every preceding response (with the next cursor).
    ``cursor`` and ``completeListSize`` are optional but
    registries surface them in UI."""
    if token is None:
        # Final page — emit the empty terminator element.
        return (
            f'<resumptionToken cursor="{cursor}" '
            f'completeListSize="{complete_list_size}"></resumptionToken>'
        )
    return (
        f'<resumptionToken cursor="{cursor}" '
        f'completeListSize="{complete_list_size}">{_xml_text(token)}</resumptionToken>'
    )


__all__ = [
    "ABSTRACT_RENDER_CAP",
    "DC_METADATA_PREFIX",
    "DC_NAMESPACE",
    "ERROR_BAD_ARGUMENT",
    "ERROR_BAD_RESUMPTION_TOKEN",
    "ERROR_BAD_VERB",
    "ERROR_CANNOT_DISSEMINATE_FORMAT",
    "ERROR_ID_DOES_NOT_EXIST",
    "ERROR_NO_RECORDS_MATCH",
    "ERROR_NO_SET_HIERARCHY",
    "OAI_DC_NAMESPACE",
    "OAI_DC_SCHEMA",
    "OAI_NAMESPACE",
    "OAI_PMH_VERSION",
    "OAI_SCHEMA",
    "PAGE_SIZE",
    "PROTOCOL_GRANULARITY",
    "OaiError",
    "PagedResult",
    "build_dc_metadata",
    "build_envelope",
    "build_error",
    "build_identify",
    "build_list_metadata_formats",
    "build_list_sets",
    "build_record",
    "build_record_header",
    "build_resumption_token_element",
    "decode_resumption_token",
    "encode_resumption_token",
    "fetch_publications",
    "format_oai_datetime",
    "make_identifier",
    "parse_identifier",
    "parse_oai_datetime",
]
