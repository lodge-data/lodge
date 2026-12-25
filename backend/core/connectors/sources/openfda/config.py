"""Config constants and normalization for the openFDA connector."""

# mypy: ignore-errors

from __future__ import annotations

from typing import Any

import httpx

from backend.core.connectors.sources.config_coerce import coerce_string_list

_OPENFDA_API_BASE = "https://api.fda.gov"
_DEFAULT_OUTPUT_TABLE_PREFIX = "OpenFDA Drug Safety"
_DEFAULT_USER_AGENT = "LodgeOpenFDAConnector/1.0 (+https://joinlodge.com)"
_DEFAULT_DRUGS: list[str] = []
_MAX_DRUGS = 12
_MAX_DRUG_LENGTH = 80
_DEFAULT_TIMEOUT_SECONDS = 45
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_COUNT_LIMIT = 500
_UNAUTHENTICATED_COUNT_LIMIT = 500
_MAX_OPENFDA_LIMIT = 1000
_DEFAULT_EVENT_SAMPLE_LIMIT = 100
_DEFAULT_LABEL_LIMIT = 25
_DEFAULT_DRUGSFDA_LIMIT = 25
_DEFAULT_REQUEST_DELAY_MS = 250

_EVENT_ENDPOINT = "/drug/event.json"
_LABEL_ENDPOINT = "/drug/label.json"
_DRUGSFDA_ENDPOINT = "/drug/drugsfda.json"

_COUNT_FIELDS: dict[str, dict[str, str]] = {
    "reaction": {
        "field": "patient.reaction.reactionmeddrapt.exact",
        "label": "Patient reactions",
        "ontology_hint": "adverse_event_reaction",
    },
    "serious": {
        "field": "serious",
        "label": "Seriousness flag",
        "ontology_hint": "adverse_event_seriousness",
    },
    "sex": {
        "field": "patient.patientsex",
        "label": "Patient sex",
        "ontology_hint": "patient_demographic",
    },
    "indication": {
        "field": "patient.drug.drugindication.exact",
        "label": "Reported drug indications",
        "ontology_hint": "drug_indication",
    },
    "drug_role": {
        "field": "patient.drug.drugcharacterization",
        "label": "Drug characterization role",
        "ontology_hint": "drug_role",
    },
    "reporter_country": {
        "field": "primarysource.reportercountry.exact",
        "label": "Reporter country",
        "ontology_hint": "reporter_country",
    },
    "brand": {
        "field": "patient.drug.openfda.brand_name.exact",
        "label": "openFDA brand names",
        "ontology_hint": "drug_product",
    },
    "manufacturer": {
        "field": "patient.drug.openfda.manufacturer_name.exact",
        "label": "openFDA manufacturers",
        "ontology_hint": "manufacturer",
    },
}


class OpenFDAConfigError(ValueError):
    """Operator-supplied openFDA config is missing or invalid."""


def _coerce_drugs(value: Any) -> list[str]:
    raw = [] if value is None else value
    drugs = coerce_string_list(raw, field="drugs", error_class=OpenFDAConfigError)
    cleaned: list[str] = []
    seen: set[str] = set()
    for drug in drugs:
        normalized = " ".join(drug.split()).lower()
        if not normalized:
            continue
        if len(normalized) > _MAX_DRUG_LENGTH:
            raise OpenFDAConfigError(f"config.drugs entry exceeds {_MAX_DRUG_LENGTH} characters.")
        if '"' in normalized:
            raise OpenFDAConfigError("config.drugs entries cannot contain double quotes.")
        if normalized not in seen:
            seen.add(normalized)
            cleaned.append(normalized)
    if not cleaned:
        raise OpenFDAConfigError("config.drugs must contain at least one drug name.")
    if len(cleaned) > _MAX_DRUGS:
        raise OpenFDAConfigError(f"config.drugs has {len(cleaned)} entries; max {_MAX_DRUGS}.")
    return cleaned


def _coerce_count_fields(value: Any) -> list[str]:
    raw = list(_COUNT_FIELDS) if value is None else value
    fields = coerce_string_list(raw, field="count_fields", error_class=OpenFDAConfigError)
    unknown = [field for field in fields if field not in _COUNT_FIELDS]
    if unknown:
        raise OpenFDAConfigError(f"config.count_fields contains unsupported values: {unknown!r}.")
    return fields


def _coerce_table_prefix(value: Any) -> str:
    if value is None:
        return _DEFAULT_OUTPUT_TABLE_PREFIX
    if not isinstance(value, str):
        raise OpenFDAConfigError("config.output_table_prefix must be a string.")
    stripped = value.strip()
    if not stripped:
        return _DEFAULT_OUTPUT_TABLE_PREFIX
    if len(stripped) > 120:
        raise OpenFDAConfigError("config.output_table_prefix must be 120 characters or fewer.")
    return stripped


def _search_for_drug(drug: str) -> str:
    return f'patient.drug.openfda.substance_name:"{drug.upper()}"'


def _label_search_for_drug(drug: str) -> str:
    return f'openfda.substance_name:"{drug.upper()}"'


def _query_source_url(endpoint: str, params: dict[str, Any]) -> str:
    request = httpx.Request("GET", f"{_OPENFDA_API_BASE}{endpoint}", params=params)
    return str(request.url)


def _table_display_name(prefix: str, label: str) -> str:
    return f"{label} - {prefix}"
