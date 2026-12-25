"""ClinicalTrials.gov API v2 connector source facade."""

from __future__ import annotations

from backend.core.connectors.sources.clinicaltrials_gov.config import (
    _CTG_STUDIES_API,
    _CTG_STUDY_URL_BASE,
    _DEFAULT_MAX_STUDIES,
    _DEFAULT_OUTPUT_PREFIX,
    _DEFAULT_PAGE_SIZE,
    _DEFAULT_QUERY_TERM,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_STUDIES,
    _MAX_OUTPUT_PREFIX_LENGTH,
    _MAX_PAGE_SIZE,
    _MAX_QUERY_LENGTH,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_STUDIES,
    _MIN_PAGE_SIZE,
    _MIN_TIMEOUT_SECONDS,
    _TABLE_DEFS,
    ClinicalTrialsGovConfigError,
    _output_prefix,
    _query_term,
)
from backend.core.connectors.sources.clinicaltrials_gov.records import (
    _date_struct_date,
    _date_struct_type,
    _join,
    _json_string,
    _stringify,
    _study_to_rows,
)
from backend.core.connectors.sources.clinicaltrials_gov.source import (
    ClinicalTrialsGovSource,
)
from backend.core.connectors.sources.clinicaltrials_gov.stream import (
    ClinicalTrialsGovStudiesStream,
)

__all__ = [
    "ClinicalTrialsGovConfigError",
    "ClinicalTrialsGovSource",
    "ClinicalTrialsGovStudiesStream",
    "_CTG_STUDIES_API",
    "_CTG_STUDY_URL_BASE",
    "_DEFAULT_MAX_STUDIES",
    "_DEFAULT_OUTPUT_PREFIX",
    "_DEFAULT_PAGE_SIZE",
    "_DEFAULT_QUERY_TERM",
    "_DEFAULT_TIMEOUT_SECONDS",
    "_DEFAULT_USER_AGENT",
    "_MAX_MAX_STUDIES",
    "_MAX_OUTPUT_PREFIX_LENGTH",
    "_MAX_PAGE_SIZE",
    "_MAX_QUERY_LENGTH",
    "_MAX_TIMEOUT_SECONDS",
    "_MIN_MAX_STUDIES",
    "_MIN_PAGE_SIZE",
    "_MIN_TIMEOUT_SECONDS",
    "_TABLE_DEFS",
    "_date_struct_date",
    "_date_struct_type",
    "_join",
    "_json_string",
    "_output_prefix",
    "_query_term",
    "_stringify",
    "_study_to_rows",
]
