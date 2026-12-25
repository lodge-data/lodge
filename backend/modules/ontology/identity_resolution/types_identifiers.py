"""Namespace name resolution and per-namespace identifier value normalization."""

from __future__ import annotations

import re
import uuid
from typing import Any, Iterable
from urllib.parse import urlsplit, urlunsplit

from backend.modules.ontology.identity_resolution.types_constants import (
    DEFAULT_IDENTITY_NAMESPACES,
    InvalidIdentityNamespaceError,
    _normalize_key,
)

_NAMESPACE_ALIAS_TO_NAME: dict[str, str] = {
    alias: namespace["name"]
    for namespace in DEFAULT_IDENTITY_NAMESPACES
    for alias in namespace["aliases"]
}
_WS_RE = re.compile(r"\s+")
_DOI_PREFIX_RE = re.compile(r"^(?:doi:|https?://(?:dx\.)?doi\.org/)", re.I)
_ORCID_PREFIX_RE = re.compile(r"^https?://orcid\.org/", re.I)
_ORCID_RE = re.compile(r"^(\d{4})-?(\d{4})-?(\d{4})-?(\d{3}[\dXx])$")
_NCT_RE = re.compile(r"^NCT\d{8}$", re.I)
_WIKIDATA_RE = re.compile(r"^Q\d+$", re.I)
_NON_DIGIT_RE = re.compile(r"\D+")
_PHONE_EXTENSION_RE = re.compile(r"\s*(?:ext(?:ension)?\.?|x|#)\s*:?\s*\d+\s*$", re.I)
_PHONE_URI_PREFIX_RE = re.compile(r"^tel:", re.I)
_PHONE_MIN_DIGITS = 7
_PHONE_MAX_DIGITS = 15  # E.164 caps a number at 15 digits including the country code.
# Longer than any written phone number with an extension. Checked before the
# extension pattern runs, whose backtracking grows with the square of the length.
_PHONE_MAX_CHARS = 64

#: Namespaces whose values ``normalize_identifier_value`` canonicalizes beyond
#: the generic trim, lowercase and whitespace collapse. SQL fast paths that
#: reproduce only the generic form must defer these to the Python normalizer.
CUSTOM_NORMALIZED_NAMESPACES: frozenset[str] = frozenset(
    {
        "doi",
        "orcid",
        "nct_id",
        "ror_id",
        "wikidata_qid",
        "pmid",
        "openalex_work_id",
        "openalex_author_id",
        "openalex_institution_id",
        "fda_application_number",
        "fda_set_id",
        "url",
        "phone",
    }
)


def normalize_namespace_name(value: str) -> str:
    normalized = _normalize_key(value)
    if not normalized or len(normalized) > 80:
        raise InvalidIdentityNamespaceError(f"unknown identity namespace: {value!r}")
    return _NAMESPACE_ALIAS_TO_NAME.get(normalized, normalized)


def normalize_identifier_value(namespace_name: str, raw_value: Any) -> str:
    namespace = normalize_namespace_name(namespace_name)
    if raw_value is None:
        raise InvalidIdentityNamespaceError("identifier value is required")
    value = str(raw_value).strip()
    if not value:
        raise InvalidIdentityNamespaceError("identifier value cannot be blank")

    if namespace == "doi":
        value = _DOI_PREFIX_RE.sub("", value).strip().lower()
        return value
    if namespace == "orcid":
        compact = _ORCID_PREFIX_RE.sub("", value).replace(" ", "").replace("-", "").upper()
        match = _ORCID_RE.match(compact)
        if not match:
            raise InvalidIdentityNamespaceError(f"invalid ORCID value: {raw_value!r}")
        return "-".join(match.groups())
    if namespace == "nct_id":
        normalized = value.upper()
        if not _NCT_RE.match(normalized):
            raise InvalidIdentityNamespaceError(f"invalid NCT ID value: {raw_value!r}")
        return normalized
    if namespace == "ror_id":
        return value.removeprefix("https://ror.org/").removeprefix("http://ror.org/").lower()
    if namespace == "wikidata_qid":
        normalized = value.rsplit("/", 1)[-1].upper()
        if not _WIKIDATA_RE.match(normalized):
            raise InvalidIdentityNamespaceError(f"invalid Wikidata QID value: {raw_value!r}")
        return normalized
    if namespace == "pmid":
        digits = _NON_DIGIT_RE.sub("", value)
        if not digits:
            raise InvalidIdentityNamespaceError(f"invalid PMID value: {raw_value!r}")
        return digits
    if namespace in {"openalex_work_id", "openalex_author_id", "openalex_institution_id"}:
        return value.rsplit("/", 1)[-1].upper()
    if namespace in {"fda_application_number", "fda_set_id"}:
        return _WS_RE.sub("", value.upper())
    if namespace == "url":
        parts = urlsplit(value)
        if not parts.scheme or not parts.netloc:
            raise InvalidIdentityNamespaceError(f"invalid URL value: {raw_value!r}")
        scheme = parts.scheme.lower()
        netloc = parts.netloc.lower()
        path = parts.path or "/"
        return urlunsplit((scheme, netloc, path, parts.query, ""))
    if namespace == "phone":
        return _normalize_phone(raw_value, value)
    return _WS_RE.sub(" ", value.lower())


def _normalize_phone(raw_value: Any, value: str) -> str:
    """E.164 form of a phone number: ``+`` and the digits, extension removed.

    Ten digits, or eleven starting with 1, are North American numbers and gain
    the ``+1`` country code. A value written with a leading ``+`` already
    carries its country code and keeps its digits. Any other digit string has
    no country code to infer, so it stays bare digits rather than gaining an
    invented one. The result normalizes to itself.
    """

    if isinstance(raw_value, float) and raw_value.is_integer():
        # Spreadsheet readers hand a numeric phone cell over as 6085550101.0.
        value = str(int(raw_value))
    if len(value) > _PHONE_MAX_CHARS:
        raise InvalidIdentityNamespaceError(
            f"phone number value is longer than {_PHONE_MAX_CHARS} characters"
        )
    number = _PHONE_URI_PREFIX_RE.sub("", _PHONE_EXTENSION_RE.sub("", value)).strip()
    digits = _NON_DIGIT_RE.sub("", number)
    if not _PHONE_MIN_DIGITS <= len(digits) <= _PHONE_MAX_DIGITS:
        raise InvalidIdentityNamespaceError(f"invalid phone number value: {raw_value!r}")
    if number.startswith("+"):
        return f"+{digits}"
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    return digits


def pair_key(left_id: uuid.UUID, right_id: uuid.UUID) -> str:
    left, right = sorted((str(left_id), str(right_id)))
    return f"{left}:{right}"


def _dedupe_namespace_list(values: Iterable[str]) -> list[str]:
    deduped: list[str] = []
    seen: set[str] = set()
    for value in values:
        try:
            normalized = normalize_namespace_name(value)
        except InvalidIdentityNamespaceError:
            normalized = _normalize_key(value)
            if not normalized:
                raise
        if normalized in seen:
            continue
        deduped.append(normalized)
        seen.add(normalized)
    return deduped


def _name_block(value: str | None) -> str:
    if not value:
        return ""
    return _WS_RE.sub(" ", re.sub(r"[^a-z0-9]+", " ", value.lower())).strip()
