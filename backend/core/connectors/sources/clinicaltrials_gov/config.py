"""Configuration constants and validation helpers for ClinicalTrials.gov."""

from __future__ import annotations

from typing import Any

_CTG_STUDIES_API = "https://clinicaltrials.gov/api/v2/studies"
_CTG_STUDY_URL_BASE = "https://clinicaltrials.gov/study"
_DEFAULT_QUERY_TERM = ""
_DEFAULT_OUTPUT_PREFIX = "ClinicalTrials"
_DEFAULT_USER_AGENT = "Lodge ClinicalTrials.gov connector (mailto:admin@lodge.local)"
_DEFAULT_MAX_STUDIES = 1000
_MIN_MAX_STUDIES = 1
_MAX_MAX_STUDIES = 5000
_DEFAULT_PAGE_SIZE = 1000
_MIN_PAGE_SIZE = 1
_MAX_PAGE_SIZE = 1000
_DEFAULT_TIMEOUT_SECONDS = 60
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 180
_MAX_QUERY_LENGTH = 2048
_MAX_OUTPUT_PREFIX_LENGTH = 120
_TABLE_DEFS: tuple[tuple[str, str, list[str]], ...] = (
    ("studies", "Studies", ["nct_id"]),
    ("sponsors", "Sponsors", ["nct_id", "sponsor_role", "sponsor_name"]),
    ("conditions", "Conditions", ["nct_id", "condition"]),
    ("interventions", "Interventions", ["nct_id", "intervention_index"]),
    ("outcomes", "Outcomes", ["nct_id", "outcome_type", "outcome_index"]),
    ("locations", "Locations", ["nct_id", "location_index"]),
)


class ClinicalTrialsGovConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _query_term(value: Any) -> str:
    query = str(value or "").strip()
    if not query:
        raise ClinicalTrialsGovConfigError("query_term is required")
    if len(query) > _MAX_QUERY_LENGTH:
        raise ClinicalTrialsGovConfigError(f"query_term exceeds {_MAX_QUERY_LENGTH} characters")
    return query


def _output_prefix(value: Any) -> str:
    prefix = str(value or _DEFAULT_OUTPUT_PREFIX).strip()
    if not prefix:
        raise ClinicalTrialsGovConfigError("output_prefix is required")
    if len(prefix) > _MAX_OUTPUT_PREFIX_LENGTH:
        raise ClinicalTrialsGovConfigError(
            f"output_prefix exceeds {_MAX_OUTPUT_PREFIX_LENGTH} characters"
        )
    return prefix
