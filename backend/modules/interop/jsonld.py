"""Schema.org Dataset JSON-LD builder for publications.

schema.org/Dataset is the structured-data shape Google Dataset
Search and other discovery indexers expect when crawling
research outputs. Embedding it on a publication page (or
serving it via the dedicated endpoint) lets institutional
publications surface in dataset search the same way DataCite
records do — without operators wiring a separate
catalog-export step.

The builder is a pure function over an existing
``PublishedDataset`` + its ``CitationMetadata`` JSONB blob. No
new storage; it is purely an export adapter.

Conformance:
  - ``@context`` = ``https://schema.org`` (Google + Microsoft
    Bing both accept this; the trailing slash variant is also
    valid but the bare form has wider parser support)
  - ``@type`` = ``Dataset``
  - Required fields per Google Dataset Search guidelines:
    ``name``, ``description``, ``url``. The builder always
    populates ``name`` (falls back to publication label when
    citation title is absent), and ``description`` (falls
    back to publication description, then a generic).
  - ``identifier`` set to the canonical DOI URL when available;
    schema.org accepts either a string or a URL value, but
    Google specifically prefers a full https://doi.org/ URL.
  - ``creator`` is a list of ``Person`` objects; ``sameAs``
    points at the ORCID URL when present.
  - ``license`` MUST be a URL when possible (Google requires
    URL form); short SPDX identifiers like ``CC-BY-4.0`` get
    expanded to ``https://creativecommons.org/...`` for the
    most common subset. Free-text license strings round-trip
    as plain text — Google will warn but won't reject.
  - ``datePublished`` is ISO 8601 from
    ``CitationMetadata.publication_year`` if present, else
    the publication's ``created_at`` year.

Non-goals: ``Distribution`` (per-file MIME + URL) requires the
object storage routes to expose per-file download URLs and is
deferred until those exist. ``includedInDataCatalog`` belongs on a
tenant catalog page that doesn't exist yet.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)


SCHEMA_ORG_CONTEXT = "https://schema.org"
DATASET_TYPE = "Dataset"

# Common license short-ids → canonical URL. Conservative subset
# — the licenses that 95% of research data uses. Free-text
# values fall through to plain-string ``license`` per
# schema.org's flexibility, which Google warns but accepts.
_LICENSE_SHORT_TO_URL = {
    "CC-BY-4.0": "https://creativecommons.org/licenses/by/4.0/",
    "CC-BY-SA-4.0": "https://creativecommons.org/licenses/by-sa/4.0/",
    "CC-BY-NC-4.0": "https://creativecommons.org/licenses/by-nc/4.0/",
    "CC-BY-ND-4.0": "https://creativecommons.org/licenses/by-nd/4.0/",
    "CC-BY-NC-SA-4.0": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    "CC-BY-NC-ND-4.0": "https://creativecommons.org/licenses/by-nc-nd/4.0/",
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "MIT": "https://opensource.org/licenses/MIT",
    "Apache-2.0": "https://www.apache.org/licenses/LICENSE-2.0",
}

# Permissive scheme allowlist for license strings: anything
# starting with http(s) is accepted as-is. Reject other schemes
# at the boundary so a ``javascript:`` value can't reach an
# embedded JSON-LD ``<script>`` tag.
_HTTP_SCHEME_RE = re.compile(r"^https?://", re.IGNORECASE)


def _expand_license(value: Optional[str]) -> Optional[str]:
    """Map a short license id to a canonical URL. Free-text
    values that don't match the table return as-is. ``None`` /
    empty becomes ``None``.

    Non-http(s) schemes (``javascript:``, ``data:``,
    ``vbscript:``, ``file:``, etc.) are DROPPED. A discovery
    indexer that renders the ``license`` field as a clickable
    anchor would turn a ``javascript:alert(1)`` value into a
    live XSS vector on the embedding page. The detection covers
    BOTH ``foo://...`` authority-form URLs AND bare scheme
    forms like ``javascript:...`` (which have a colon but no
    ``//``).
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    from urllib.parse import urlparse

    parsed = urlparse(cleaned)
    if parsed.scheme:
        # Has an explicit URI scheme. Allow only http(s).
        if parsed.scheme.lower() in {"http", "https"}:
            return cleaned
        logger.warning(
            "license value %r has non-http(s) scheme %r; dropping",
            cleaned,
            parsed.scheme,
        )
        return None
    # No scheme — treat as a short identifier.
    return _LICENSE_SHORT_TO_URL.get(cleaned, cleaned)


def _doi_identifier(doi: Optional[str]) -> Optional[str]:
    """Return the canonical https://doi.org/ URL form. Storage
    normally keeps the bare ``10.xxx/yyy`` (the DOI
    normalizer), but defend against JSONB drift / hand-edits by
    detecting an existing ``https://doi.org/`` prefix instead of
    blindly concatenating (which would produce
    ``https://doi.org/https://doi.org/10.xxx``)."""
    if doi is None:
        return None
    cleaned = doi.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if lower.startswith("https://doi.org/") or lower.startswith("http://doi.org/"):
        return cleaned
    return f"https://doi.org/{cleaned}"


def _orcid_url(orcid: Optional[str]) -> Optional[str]:
    if not orcid:
        return None
    return f"https://orcid.org/{orcid}"


def _resource_type_to_schema(resource_type: Optional[str]) -> str:
    """Map ``CitationResourceType`` (Dataset, Software, ...)
    onto schema.org ``@type``. Anything that's not a recognized
    schema.org Dataset variant degrades to ``Dataset`` so the
    JSON-LD stays valid."""
    # Schema.org ``Dataset`` is the canonical type. The DataCite
    # resource_type vocabulary has finer-grained values
    # (Collection, Image, Service, etc.) that don't all have
    # schema.org equivalents — degrade to Dataset.
    return DATASET_TYPE


def build_dataset_jsonld(
    *,
    publication_id: str,
    publication_label: str,
    publication_description: Optional[str],
    publication_created_at: datetime,
    citation_metadata: Optional[dict[str, Any]] = None,
    base_url: Optional[str] = None,
) -> dict[str, Any]:
    """Build a schema.org/Dataset JSON-LD object for one
    publication.

    ``base_url`` is the public-facing host (e.g.
    ``https://lodge.example.org``) used to mint the
    publication's ``url`` + ``identifier`` fallback. Empty/None
    omits the URL field — the resulting JSON-LD is still
    schema.org-valid but Google Dataset Search prefers a URL.

    Defensive on ``citation_metadata`` shape: if the JSONB drift
    or hand-edits leave it malformed, fields fall back to the
    publication-level columns. The JSON-LD comes back with what
    we COULD extract; broken fields warn-and-omit rather than
    crash the export.
    """
    cm = citation_metadata or {}

    # Title prefers explicit citation title; falls back to the
    # publication's user-visible label.
    name = _coerce_str(cm.get("title")) or publication_label
    description = (
        _coerce_str(cm.get("abstract"))
        or _coerce_str(publication_description)
        or f"Published dataset: {name}"
    )

    out: dict[str, Any] = {
        "@context": SCHEMA_ORG_CONTEXT,
        "@type": _resource_type_to_schema(cm.get("resource_type")),
        "name": name,
        "description": description,
    }

    if base_url:
        clean_base = base_url.rstrip("/")
        out["url"] = f"{clean_base}/publications/{publication_id}"

    doi_url = _doi_identifier(cm.get("doi"))
    if doi_url:
        out["identifier"] = doi_url

    creators = _build_creators(cm.get("creators"))
    if creators:
        out["creator"] = creators

    publisher = _coerce_str(cm.get("publisher"))
    if publisher:
        out["publisher"] = {"@type": "Organization", "name": publisher}

    license_value = _expand_license(cm.get("license"))
    if license_value:
        out["license"] = license_value

    keywords = _build_keywords(cm.get("subjects"))
    if keywords:
        out["keywords"] = keywords

    date_published = _build_date_published(cm.get("publication_year"), publication_created_at)
    if date_published:
        out["datePublished"] = date_published

    version = _coerce_str(cm.get("version"))
    if version:
        out["version"] = version

    return out


def _coerce_str(value: Any) -> Optional[str]:
    """Defensive: a JSONB drift could land a non-string here.
    Coerce to ``Optional[str]`` without crashing the export."""
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _build_creators(creators: Any) -> list[dict[str, Any]]:
    if not isinstance(creators, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in creators:
        if not isinstance(entry, dict):
            continue
        name = _coerce_str(entry.get("name"))
        if not name:
            continue
        creator: dict[str, Any] = {"@type": "Person", "name": name}
        orcid = _orcid_url(_coerce_str(entry.get("orcid")))
        if orcid:
            creator["sameAs"] = orcid
        out.append(creator)
    return out


def _build_keywords(subjects: Any) -> list[str]:
    """Build the ``keywords`` array. Accepts both plain string
    subjects (Lodge's own shape) AND DataCite-style dict
    subjects (``{"subject": "...", "schemeURI": "..."}``).
    The latter shows up when an admin pastes from a foreign
    citation export — keep the value, drop the metadata."""
    if not isinstance(subjects, list):
        return []
    out: list[str] = []
    for s in subjects:
        if isinstance(s, dict):
            cleaned = _coerce_str(s.get("subject"))
        else:
            cleaned = _coerce_str(s)
        if cleaned:
            out.append(cleaned)
    return out


def _build_date_published(year: Any, created_at: datetime) -> Optional[str]:
    """Return ``datePublished`` per schema.org. The spec accepts
    ISO 8601 — we emit either ``YYYY`` (year-only when only the
    citation publication_year is known) or full ISO when we
    fall back to the row's created_at timestamp.

    Year-only is allowed by both schema.org and Google Dataset
    Search; degrading is preferable to fabricating a fake
    month/day for a publication that only declared a year.
    """
    if isinstance(year, int) and 1600 <= year <= 9999:
        return str(year)
    if isinstance(created_at, datetime):
        when = created_at
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return None


def dumps_jsonld_safe_for_embed(jsonld: dict[str, Any]) -> str:
    """Serialize a JSON-LD dict to a string suitable for
    embedding directly inside a ``<script type="application/ld+json">``
    HTML tag.

    The risk: a citation field containing the literal substring
    ``</script>`` would otherwise close the tag early, letting
    arbitrary markup that follows the JSON-LD execute as HTML.
    Escape the offending pattern by replacing ``</`` with
    ``<\\/``. The result is still valid JSON (forward slash
    escape is permitted by RFC 8259) AND no longer terminates
    the script tag.

    Defense-in-depth: the embedding template SHOULD also escape
    appropriately, but the builder cannot trust that. Surfacing
    a single helper that produces a guaranteed-safe string lets
    callers do the right thing without thinking about it.
    """
    import json

    # Use ensure_ascii=False to keep non-ASCII names readable;
    # the </ escape is the only XSS-relevant transformation.
    return json.dumps(jsonld, ensure_ascii=False).replace("</", "<\\/")


__all__ = [
    "DATASET_TYPE",
    "SCHEMA_ORG_CONTEXT",
    "build_dataset_jsonld",
    "dumps_jsonld_safe_for_embed",
]
