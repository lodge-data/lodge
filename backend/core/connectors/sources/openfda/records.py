"""Row shaping helpers for openFDA payloads."""

# mypy: ignore-errors

from __future__ import annotations

import datetime as dt
from typing import Any, Optional

_MAX_TEXT_LENGTH = 8000


def _now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat()


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _join_strings(value: Any, *, limit: int = _MAX_TEXT_LENGTH) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, list):
        parts = [_stringify(item) for item in value]
        text = "\n\n".join(part for part in parts if part)
    else:
        text = _stringify(value) or ""
    text = text.strip()
    if not text:
        return None
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + " [truncated]"


def _openfda_join(record: dict[str, Any], key: str) -> Optional[str]:
    openfda = record.get("openfda")
    if not isinstance(openfda, dict):
        return None
    return _join_strings(openfda.get(key), limit=2000)


def _rows_from_count_response(
    *,
    drug: str,
    field_key: str,
    field: str,
    label: str,
    ontology_hint: str,
    query: str,
    payload: dict[str, Any],
    fetched_at: str,
    source_url: str,
) -> list[dict[str, Any]]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return []
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    rows: list[dict[str, Any]] = []
    for rank, item in enumerate(raw_results, start=1):
        if not isinstance(item, dict):
            continue
        count = item.get("count")
        try:
            count_int = int(count)
        except (TypeError, ValueError):
            continue
        term = item.get("term")
        rows.append(
            {
                "drug_query": drug,
                "search_query": query,
                "endpoint": "drug/event",
                "facet_key": field_key,
                "facet_field": field,
                "facet_label": label,
                "ontology_hint": ontology_hint,
                "term": _stringify(term),
                "term_number": term if isinstance(term, int | float) else None,
                "rank": rank,
                "count": count_int,
                "openfda_last_updated": _stringify(meta.get("last_updated")),
                "fetched_at": fetched_at,
                "source_url": source_url,
            }
        )
    return rows


def _flatten_event_sample(
    *,
    drug: str,
    query: str,
    event: dict[str, Any],
    fetched_at: str,
    source_url: str,
) -> Optional[dict[str, Any]]:
    safety_report_id = _stringify(event.get("safetyreportid"))
    if not safety_report_id:
        return None
    patient = event.get("patient") if isinstance(event.get("patient"), dict) else {}
    primary_source = (
        event.get("primarysource") if isinstance(event.get("primarysource"), dict) else {}
    )
    reactions = patient.get("reaction") if isinstance(patient.get("reaction"), list) else []
    drugs = patient.get("drug") if isinstance(patient.get("drug"), list) else []

    reaction_terms: list[str] = []
    reaction_outcomes: list[str] = []
    for reaction in reactions:
        if not isinstance(reaction, dict):
            continue
        term = _stringify(reaction.get("reactionmeddrapt"))
        if term:
            reaction_terms.append(term)
        outcome = _stringify(reaction.get("reactionoutcome"))
        if outcome:
            reaction_outcomes.append(outcome)

    suspect_drugs: list[str] = []
    all_drugs: list[str] = []
    indications: list[str] = []
    routes: list[str] = []
    for drug_row in drugs:
        if not isinstance(drug_row, dict):
            continue
        names = [
            _stringify(drug_row.get("medicinalproduct")),
            _openfda_join(drug_row, "brand_name"),
            _openfda_join(drug_row, "generic_name"),
            _openfda_join(drug_row, "substance_name"),
        ]
        name = next((entry for entry in names if entry), None)
        if name:
            all_drugs.append(name)
            if _stringify(drug_row.get("drugcharacterization")) == "1":
                suspect_drugs.append(name)
        indication = _stringify(drug_row.get("drugindication"))
        if indication:
            indications.append(indication)
        route = _stringify(drug_row.get("drugadministrationroute"))
        if route:
            routes.append(route)

    return {
        "drug_query": drug,
        "search_query": query,
        "safety_report_id": safety_report_id,
        "safety_report_version": _stringify(event.get("safetyreportversion")),
        "received_date": _stringify(event.get("receivedate")),
        "receipt_date": _stringify(event.get("receiptdate")),
        "serious": _stringify(event.get("serious")),
        "seriousness_death": _stringify(event.get("seriousnessdeath")),
        "seriousness_lifethreatening": _stringify(event.get("seriousnesslifethreatening")),
        "seriousness_hospitalization": _stringify(event.get("seriousnesshospitalization")),
        "seriousness_disabling": _stringify(event.get("seriousnessdisabling")),
        "seriousness_congenital_anomali": _stringify(event.get("seriousnesscongenitalanomali")),
        "seriousness_other": _stringify(event.get("seriousnessother")),
        "occur_country": _stringify(event.get("occurcountry")),
        "company_number": _stringify(event.get("companynumb")),
        "patient_sex": _stringify(patient.get("patientsex")),
        "patient_onset_age": _stringify(patient.get("patientonsetage")),
        "patient_onset_age_unit": _stringify(patient.get("patientonsetageunit")),
        "patient_weight": _stringify(patient.get("patientweight")),
        "reaction_terms": "; ".join(dict.fromkeys(reaction_terms)),
        "reaction_outcomes": "; ".join(dict.fromkeys(reaction_outcomes)),
        "suspect_drugs": "; ".join(dict.fromkeys(suspect_drugs)),
        "all_reported_drugs": "; ".join(dict.fromkeys(all_drugs)),
        "drug_indications": "; ".join(dict.fromkeys(indications)),
        "administration_routes": "; ".join(dict.fromkeys(routes)),
        "reporter_country": _stringify(primary_source.get("reportercountry")),
        "reporter_qualification": _stringify(primary_source.get("qualification")),
        "fetched_at": fetched_at,
        "source_url": source_url,
    }


def _flatten_label(
    *,
    drug: str,
    query: str,
    label: dict[str, Any],
    fetched_at: str,
    source_url: str,
) -> Optional[dict[str, Any]]:
    label_id = _stringify(label.get("id")) or _stringify(label.get("set_id"))
    if not label_id:
        return None
    return {
        "drug_query": drug,
        "search_query": query,
        "label_id": label_id,
        "set_id": _stringify(label.get("set_id")),
        "effective_time": _stringify(label.get("effective_time")),
        "version": _stringify(label.get("version")),
        "application_numbers": _openfda_join(label, "application_number"),
        "brand_names": _openfda_join(label, "brand_name"),
        "generic_names": _openfda_join(label, "generic_name"),
        "substance_names": _openfda_join(label, "substance_name"),
        "manufacturer_names": _openfda_join(label, "manufacturer_name"),
        "product_types": _openfda_join(label, "product_type"),
        "routes": _openfda_join(label, "route"),
        "pharm_class_epc": _openfda_join(label, "pharm_class_epc"),
        "boxed_warning": _join_strings(label.get("boxed_warning")),
        "warnings": _join_strings(label.get("warnings")),
        "warnings_and_cautions": _join_strings(label.get("warnings_and_cautions")),
        "indications_and_usage": _join_strings(label.get("indications_and_usage")),
        "dosage_and_administration": _join_strings(label.get("dosage_and_administration")),
        "contraindications": _join_strings(label.get("contraindications")),
        "adverse_reactions": _join_strings(label.get("adverse_reactions")),
        "fetched_at": fetched_at,
        "source_url": source_url,
    }


def _product_summary(record: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    products = record.get("products") if isinstance(record.get("products"), list) else []
    brand_names: list[str] = []
    active_ingredients: list[str] = []
    dosage_routes: list[str] = []
    for product in products:
        if not isinstance(product, dict):
            continue
        brand = _stringify(product.get("brand_name"))
        if brand:
            brand_names.append(brand)
        ingredients = (
            product.get("active_ingredients")
            if isinstance(product.get("active_ingredients"), list)
            else []
        )
        for ingredient in ingredients:
            if isinstance(ingredient, dict):
                name = _stringify(ingredient.get("name"))
                if name:
                    active_ingredients.append(name)
        dosage = _stringify(product.get("dosage_form"))
        route = _stringify(product.get("route"))
        if dosage or route:
            dosage_routes.append(" / ".join(part for part in [dosage, route] if part))
    return (
        "; ".join(dict.fromkeys(brand_names)) or None,
        "; ".join(dict.fromkeys(active_ingredients)) or None,
        "; ".join(dict.fromkeys(dosage_routes)) or None,
    )


def _flatten_drugsfda(
    *,
    drug: str,
    query: str,
    record: dict[str, Any],
    fetched_at: str,
    source_url: str,
) -> list[dict[str, Any]]:
    application_number = _stringify(record.get("application_number"))
    if not application_number:
        return []
    brand_names, active_ingredients, dosage_routes = _product_summary(record)
    submissions = record.get("submissions") if isinstance(record.get("submissions"), list) else []
    if not submissions:
        submissions = [{}]

    rows: list[dict[str, Any]] = []
    for submission in submissions:
        if not isinstance(submission, dict):
            continue
        docs = (
            submission.get("application_docs")
            if isinstance(submission.get("application_docs"), list)
            else []
        )
        if not docs:
            docs = [{}]
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            document_id = _stringify(doc.get("id"))
            document_url = _stringify(doc.get("url"))
            rows.append(
                {
                    "drug_query": drug,
                    "search_query": query,
                    "application_number": application_number,
                    "sponsor_name": _stringify(record.get("sponsor_name")),
                    "brand_names": brand_names,
                    "active_ingredients": active_ingredients,
                    "dosage_routes": dosage_routes,
                    "submission_type": _stringify(submission.get("submission_type")),
                    "submission_number": _stringify(submission.get("submission_number")),
                    "submission_status": _stringify(submission.get("submission_status")),
                    "submission_status_date": _stringify(submission.get("submission_status_date")),
                    "review_priority": _stringify(submission.get("review_priority")),
                    "submission_class_code": _stringify(submission.get("submission_class_code")),
                    "submission_class_description": _stringify(
                        submission.get("submission_class_code_description")
                    ),
                    "document_id": document_id,
                    "document_url": document_url,
                    "document_title": _stringify(doc.get("title")),
                    "document_date": _stringify(doc.get("date")),
                    "document_key": (
                        document_id
                        or document_url
                        or "-".join(
                            part
                            for part in [
                                _stringify(submission.get("submission_type")),
                                _stringify(submission.get("submission_number")),
                                "no_doc",
                            ]
                            if part
                        )
                    ),
                    "fetched_at": fetched_at,
                    "source_url": source_url,
                }
            )
    return rows
