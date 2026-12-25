"""Regulated/public-source tabular ontology proposal templates."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.ontology.tabular_mapping.common import (
    _NAME_TEMPLATE_TOKEN_RE,
    _identity_resolution_config_from_template,
    _is_lodge_metadata_column,
    _ontology_source_column_names,
    _property_slug,
    _slug,
)
from backend.modules.ontology.tabular_mapping.profile import _profile_property_type

_OPENFDA_PREFIX = "openfda:"
_OPENFDA_TABLE_TEMPLATES: dict[str, dict[str, Any]] = {
    "faers_count_facts": {
        "entity_type": "drug_safety_signal",
        "display_name": "Drug Safety Signal",
        "identity_columns": ["drug_query", "facet_key", "term"],
        "identity_resolution": {"composite_from_identity_columns": True},
        "name_template": "{drug_query}: {facet_label} = {term}",
        "recency_columns": ["openfda_last_updated", "fetched_at"],
        "property_columns": [
            "search_query",
            "endpoint",
            "facet_field",
            "facet_label",
            "ontology_hint",
            "term_number",
            "rank",
            "count",
            "openfda_last_updated",
            "fetched_at",
            "source_url",
        ],
    },
    "faers_event_samples": {
        "entity_type": "adverse_event_report",
        "display_name": "Adverse Event Report",
        "identity_columns": ["drug_query", "safety_report_id"],
        "identity_resolution": {"composite_from_identity_columns": True},
        "name_template": "{drug_query} FAERS {safety_report_id}",
        "recency_columns": ["received_date", "receipt_date", "fetched_at"],
        "property_aliases": {
            # The OpenFDA FAERS JSON field is spelled ``seriousnesscongenitalanomali``.
            # Preserve the source column but expose the canonical English property name.
            "seriousness_congenital_anomali": "seriousness_congenital_anomaly",
        },
        "property_columns": [
            "search_query",
            "safety_report_version",
            "received_date",
            "receipt_date",
            "serious",
            "seriousness_death",
            "seriousness_lifethreatening",
            "seriousness_hospitalization",
            "seriousness_disabling",
            "seriousness_congenital_anomali",
            "seriousness_other",
            "occur_country",
            "company_number",
            "patient_sex",
            "patient_onset_age",
            "patient_onset_age_unit",
            "patient_weight",
            "reaction_terms",
            "reaction_outcomes",
            "suspect_drugs",
            "all_reported_drugs",
            "drug_indications",
            "administration_routes",
            "reporter_country",
            "reporter_qualification",
            "fetched_at",
            "source_url",
        ],
    },
    "label_snapshots": {
        "entity_type": "regulatory_label",
        "display_name": "Regulatory Label",
        "identity_columns": ["drug_query", "label_id"],
        "identity_resolution": {"composite_from_identity_columns": True},
        "name_template": "{drug_query} label {effective_time}",
        "recency_columns": ["effective_time", "fetched_at"],
        "property_columns": [
            "search_query",
            "set_id",
            "effective_time",
            "version",
            "application_numbers",
            "brand_names",
            "generic_names",
            "substance_names",
            "manufacturer_names",
            "product_types",
            "routes",
            "pharm_class_epc",
            "boxed_warning",
            "warnings",
            "warnings_and_cautions",
            "indications_and_usage",
            "dosage_and_administration",
            "contraindications",
            "adverse_reactions",
            "fetched_at",
            "source_url",
        ],
    },
    "drugsfda_submissions": {
        "entity_type": "regulatory_submission",
        "display_name": "Regulatory Submission",
        "identity_columns": [
            "drug_query",
            "application_number",
            "submission_type",
            "submission_number",
            "document_key",
        ],
        "identity_resolution": {
            "identifier_claims": [
                {
                    "namespace": "fda_application_number",
                    "column": "application_number",
                    "role": "composite_component",
                }
            ],
            "composite_from_identity_columns": True,
        },
        "name_template": (
            "{application_number} {submission_type} {submission_number} {document_title}"
        ),
        "recency_columns": ["submission_status_date", "document_date", "fetched_at"],
        "property_columns": [
            "search_query",
            "sponsor_name",
            "brand_names",
            "active_ingredients",
            "dosage_routes",
            "submission_status",
            "submission_status_date",
            "review_priority",
            "submission_class_code",
            "submission_class_description",
            "document_id",
            "document_url",
            "document_title",
            "document_date",
            "fetched_at",
            "source_url",
        ],
    },
}


def _openfda_table_key(datatable: DataTable) -> str | None:
    source = datatable.source_path or datatable.source_filename or ""
    if source.startswith(_OPENFDA_PREFIX) and ":" in source:
        key = source.rsplit(":", 1)[-1].strip().lower()
        if key in _OPENFDA_TABLE_TEMPLATES:
            return key
    display = _slug(datatable.display_name or "")
    for key in _OPENFDA_TABLE_TEMPLATES:
        if display.endswith(f"_{key}") or display == key:
            return key
    return None


def _first_available_column(columns: set[str], candidates: Iterable[str]) -> str | None:
    for candidate in candidates:
        if candidate in columns:
            return candidate
    return None


def _openfda_mapping_config(
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
) -> dict[str, Any] | None:
    table_key = _openfda_table_key(datatable)
    if not table_key:
        return None
    template = _OPENFDA_TABLE_TEMPLATES[table_key]
    source_columns = _ontology_source_column_names(datatable)
    source_column_set = set(source_columns)
    identity_columns = [
        column for column in template["identity_columns"] if column in source_column_set
    ]
    if identity_columns != template["identity_columns"]:
        return None
    name_template = str(template.get("name_template") or "")
    if name_template:
        template_tokens = set(_NAME_TEMPLATE_TOKEN_RE.findall(name_template))
        if not template_tokens.issubset(source_column_set):
            name_template = ""
    property_columns = [
        column
        for column in template.get("property_columns", [])
        if column in source_column_set
        and column not in identity_columns
        and not _is_lodge_metadata_column(column)
    ]
    property_aliases = template.get("property_aliases") or {}
    property_mappings = [
        {
            "property": str(property_aliases.get(column) or _property_slug(column)),
            "column": column,
            "type": _profile_property_type(profile, column),
        }
        for column in property_columns
    ]
    config: dict[str, Any] = {
        "entity_type": template["entity_type"],
        "display_name": template["display_name"],
        "identity_columns": identity_columns,
        "name_column": None,
        "property_mappings": property_mappings,
        "relationship_mappings": [],
        "aggregation": "latest_per_identity",
    }
    recency_column = _first_available_column(
        source_column_set,
        [str(column) for column in template.get("recency_columns", [])],
    )
    if recency_column is not None:
        config["latest_recency_column"] = recency_column
    if name_template:
        config["name_template"] = name_template
    identity_resolution = _identity_resolution_config_from_template(template, source_column_set)
    if identity_resolution:
        config["identity_resolution"] = identity_resolution
    return config


_WIKIDATA_PREFIX = "wikidata:"
_WIKIDATA_PROPERTY_COLUMNS: tuple[str, ...] = (
    "item",
    "searchlabel",
    "itemlabel",
    "itemdescription",
    "type",
    "typelabel",
    "subclassof",
    "subclassoflabel",
    "country",
    "countrylabel",
    "inception",
    "synced_at",
)
_WIKIDATA_PROPERTY_ALIASES: dict[str, str] = {
    "item": "wikidata_qid",
}


def _wikidata_mapping_config(
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
) -> dict[str, Any] | None:
    source = datatable.source_path or datatable.source_filename or ""
    if not source.startswith(_WIKIDATA_PREFIX):
        return None
    source_columns = _ontology_source_column_names(datatable)
    source_column_set = set(source_columns)
    if not {"item", "itemlabel"}.issubset(source_column_set):
        return None
    property_mappings = [
        {
            "property": _WIKIDATA_PROPERTY_ALIASES.get(column, _property_slug(column)),
            "column": column,
            "type": _profile_property_type(profile, column),
        }
        for column in _WIKIDATA_PROPERTY_COLUMNS
        if column in source_column_set and not _is_lodge_metadata_column(column)
    ]
    config: dict[str, Any] = {
        "entity_type": "wikidata_entity",
        "display_name": "Wikidata Entity",
        "identity_columns": ["item"],
        "name_column": "itemlabel",
        "property_mappings": property_mappings,
        "relationship_mappings": [],
        "aggregation": "latest_per_identity",
    }
    if "synced_at" in source_column_set:
        config["latest_recency_column"] = "synced_at"
    return config


_SEC_EDGAR_PREFIX = "sec_edgar:"
_SEC_EDGAR_PROPERTY_COLUMNS: tuple[str, ...] = (
    "ticker",
    "company_name",
    "filing_type",
    "filing_date",
    "report_date",
    "acceptance_datetime",
    "act",
    "file_number",
    "film_number",
    "primary_doc",
    "primary_doc_description",
    "primary_doc_url",
    "is_xbrl",
    "is_inline_xbrl",
    "size_bytes",
    "synced_at",
)


def _sec_edgar_mapping_config(
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
) -> dict[str, Any] | None:
    source = datatable.source_path or datatable.source_filename or ""
    if not source.startswith(_SEC_EDGAR_PREFIX):
        return None
    source_columns = _ontology_source_column_names(datatable)
    source_column_set = set(source_columns)
    identity_columns = ["cik", "accession_number"]
    if not set(identity_columns).issubset(source_column_set):
        return None
    property_mappings = [
        {
            "property": _property_slug(column),
            "column": column,
            "type": _profile_property_type(profile, column),
        }
        for column in _SEC_EDGAR_PROPERTY_COLUMNS
        if column in source_column_set
        and column not in identity_columns
        and not _is_lodge_metadata_column(column)
    ]
    name_template = ""
    for candidate in (
        "{company_name} {filing_type} {filing_date}",
        "{ticker} {filing_type} {filing_date}",
        "{company_name} {accession_number}",
    ):
        tokens = set(_NAME_TEMPLATE_TOKEN_RE.findall(candidate))
        if tokens.issubset(source_column_set):
            name_template = candidate
            break
    config: dict[str, Any] = {
        "entity_type": "sec_filing",
        "display_name": "SEC Filing",
        "identity_columns": identity_columns,
        "name_column": None,
        "property_mappings": property_mappings,
        "relationship_mappings": [],
        "aggregation": "latest_per_identity",
    }
    recency_column = _first_available_column(
        source_column_set,
        ["acceptance_datetime", "filing_date", "report_date", "synced_at"],
    )
    if recency_column is not None:
        config["latest_recency_column"] = recency_column
    if name_template:
        config["name_template"] = name_template
    return config


_YAHOO_FINANCE_PREFIX = "yahoo_finance:"
_YAHOO_FINANCE_TIME_SERIES_COLUMNS: tuple[tuple[str, str], ...] = (
    ("open_price", "open"),
    ("high_price", "high"),
    ("low_price", "low"),
    ("close_price", "close"),
    ("volume", "volume"),
)


def _yahoo_finance_mapping_config(
    *,
    datatable: DataTable,
    profile: TabularOntologyProfile,
) -> dict[str, Any] | None:
    source = datatable.source_path or datatable.source_filename or ""
    if not source.startswith(_YAHOO_FINANCE_PREFIX):
        return None
    source_columns = _ontology_source_column_names(datatable)
    source_column_set = set(source_columns)
    if "ticker" not in source_column_set:
        return None
    timestamp_column = _first_available_column(
        source_column_set,
        ("datetime", "timestamp", "date"),
    )
    if timestamp_column is None:
        return None
    time_series_properties = [
        {
            "property": property_name,
            "timestamp_column": timestamp_column,
            "value_column": value_column,
            "value_type": "number",
        }
        for property_name, value_column in _YAHOO_FINANCE_TIME_SERIES_COLUMNS
        if value_column in source_column_set
    ]
    if not time_series_properties:
        return None

    property_mappings = [
        {
            "property": _property_slug(column),
            "column": column,
            "type": _profile_property_type(profile, column),
        }
        for column in ("interval",)
        if column in source_column_set and column not in {"ticker", timestamp_column}
    ]
    return {
        "entity_type": "financial_security",
        "display_name": "Financial Security",
        "identity_columns": ["ticker"],
        "name_column": None,
        "name_template": "{ticker}",
        "property_mappings": property_mappings,
        "relationship_mappings": [],
        "aggregation": "time_series",
        "time_series_properties": time_series_properties,
    }
