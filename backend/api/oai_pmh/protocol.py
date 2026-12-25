"""Protocol validation for the OAI-PMH route."""

from __future__ import annotations

from typing import Optional

from backend.modules.interop.oai_pmh import ERROR_BAD_ARGUMENT, OaiError

VALID_VERBS = frozenset(
    {
        "Identify",
        "ListMetadataFormats",
        "ListSets",
        "ListIdentifiers",
        "ListRecords",
        "GetRecord",
    }
)

ARGS_BY_VERB: dict[str, set[str]] = {
    "Identify": set(),
    "ListMetadataFormats": {"identifier"},
    "ListSets": {"resumptionToken"},
    "ListIdentifiers": {
        "from",
        "until",
        "metadataPrefix",
        "set",
        "resumptionToken",
    },
    "ListRecords": {
        "from",
        "until",
        "metadataPrefix",
        "set",
        "resumptionToken",
    },
    "GetRecord": {"identifier", "metadataPrefix"},
}


def validate_args(
    verb: str,
    raw_query: dict[str, Optional[str]],
) -> Optional[OaiError]:
    """Reject unknown args and invalid resumptionToken combinations."""
    valid = ARGS_BY_VERB.get(verb, set()) | {"verb"}
    supplied = {key for key, value in raw_query.items() if value is not None}
    unknown = supplied - valid
    if unknown:
        return OaiError(
            ERROR_BAD_ARGUMENT,
            f"unknown argument(s) for {verb}: {sorted(unknown)!r}",
        )
    if "resumptionToken" in supplied and supplied - {"verb", "resumptionToken"}:
        return OaiError(
            ERROR_BAD_ARGUMENT,
            "resumptionToken is exclusive of other arguments",
        )
    return None


__all__ = ["ARGS_BY_VERB", "VALID_VERBS", "validate_args"]
