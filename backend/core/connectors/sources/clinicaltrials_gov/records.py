"""Study row projection helpers for ClinicalTrials.gov API responses."""

from __future__ import annotations

import json
from typing import Any, Optional

from backend.core.connectors.sources.clinicaltrials_gov.config import (
    _CTG_STUDY_URL_BASE,
    _TABLE_DEFS,
)


def _stringify(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return str(value)


def _join(values: Any) -> Optional[str]:
    if not isinstance(values, list):
        return _stringify(values)
    cleaned = [_stringify(value) for value in values]
    return "; ".join(value for value in cleaned if value) or None


def _json_string(value: Any) -> Optional[str]:
    if value in (None, [], {}):
        return None
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _date_struct_date(module: dict[str, Any], key: str) -> Optional[str]:
    value = module.get(key)
    if isinstance(value, dict):
        return _stringify(value.get("date"))
    return _stringify(value)


def _date_struct_type(module: dict[str, Any], key: str) -> Optional[str]:
    value = module.get(key)
    if not isinstance(value, dict):
        return None
    return _stringify(value.get("type"))


def _dict_field(parent: dict[str, Any], key: str) -> dict[str, Any]:
    value = parent.get(key)
    return value if isinstance(value, dict) else {}


def _study_to_rows(
    *,
    query_term: str,
    study: dict[str, Any],
    synced_at: str,
) -> Optional[dict[str, list[dict[str, Any]]]]:
    protocol = study.get("protocolSection")
    if not isinstance(protocol, dict):
        return None
    identification = protocol.get("identificationModule")
    if not isinstance(identification, dict):
        return None
    nct_id = _stringify(identification.get("nctId"))
    if not nct_id:
        return None

    status = _dict_field(protocol, "statusModule")
    sponsor_module = _dict_field(protocol, "sponsorCollaboratorsModule")
    conditions_module = _dict_field(protocol, "conditionsModule")
    design = _dict_field(protocol, "designModule")
    design_info = _dict_field(design, "designInfo")
    eligibility = _dict_field(protocol, "eligibilityModule")
    descriptions = _dict_field(protocol, "descriptionModule")
    arms = _dict_field(protocol, "armsInterventionsModule")
    outcomes = _dict_field(protocol, "outcomesModule")
    locations_module = _dict_field(protocol, "contactsLocationsModule")
    lead_sponsor = _dict_field(sponsor_module, "leadSponsor")
    enrollment = _dict_field(design, "enrollmentInfo")
    brief_title = _stringify(identification.get("briefTitle"))
    official_title = _stringify(identification.get("officialTitle"))
    title = brief_title or official_title or nct_id

    rows: dict[str, list[dict[str, Any]]] = {key: [] for key, _, _ in _TABLE_DEFS}
    rows["studies"].append(
        {
            "nct_id": nct_id,
            "study_url": f"{_CTG_STUDY_URL_BASE}/{nct_id}",
            "query_term": query_term,
            "brief_title": brief_title,
            "official_title": official_title,
            "overall_status": _stringify(status.get("overallStatus")),
            "why_stopped": _stringify(status.get("whyStopped")),
            "has_results": bool(status.get("hasResults")) if "hasResults" in status else None,
            "study_type": _stringify(design.get("studyType")),
            "phases": _join(design.get("phases")),
            "allocation": _stringify(design_info.get("allocation")),
            "intervention_model": _stringify(design_info.get("interventionModel")),
            "primary_purpose": _stringify(design_info.get("primaryPurpose")),
            "masking": _stringify(_dict_field(design_info, "maskingInfo").get("masking")),
            "enrollment_count": enrollment.get("count"),
            "enrollment_type": _stringify(enrollment.get("type")),
            "lead_sponsor_name": _stringify(lead_sponsor.get("name")),
            "lead_sponsor_class": _stringify(lead_sponsor.get("class")),
            "brief_summary": _stringify(descriptions.get("briefSummary")),
            "detailed_description": _stringify(descriptions.get("detailedDescription")),
            "eligibility_criteria": _stringify(eligibility.get("eligibilityCriteria")),
            "sex": _stringify(eligibility.get("sex")),
            "minimum_age": _stringify(eligibility.get("minimumAge")),
            "maximum_age": _stringify(eligibility.get("maximumAge")),
            "std_ages": _join(eligibility.get("stdAges")),
            "healthy_volunteers": (
                bool(eligibility.get("healthyVolunteers"))
                if "healthyVolunteers" in eligibility
                else None
            ),
            "conditions": _join(conditions_module.get("conditions")),
            "keywords": _join(conditions_module.get("keywords")),
            "start_date": _date_struct_date(status, "startDateStruct"),
            "start_date_type": _date_struct_type(status, "startDateStruct"),
            "primary_completion_date": _date_struct_date(status, "primaryCompletionDateStruct"),
            "primary_completion_date_type": _date_struct_type(
                status, "primaryCompletionDateStruct"
            ),
            "completion_date": _date_struct_date(status, "completionDateStruct"),
            "completion_date_type": _date_struct_type(status, "completionDateStruct"),
            "study_first_post_date": _date_struct_date(status, "studyFirstPostDateStruct"),
            "results_first_post_date": _date_struct_date(status, "resultsFirstPostDateStruct"),
            "last_update_post_date": _date_struct_date(status, "lastUpdatePostDateStruct"),
            "status_verified_date": _stringify(status.get("statusVerifiedDate")),
            "synced_at": synced_at,
        }
    )

    if lead_sponsor:
        rows["sponsors"].append(
            {
                "nct_id": nct_id,
                "study_title": title,
                "sponsor_role": "lead",
                "sponsor_name": _stringify(lead_sponsor.get("name")),
                "sponsor_class": _stringify(lead_sponsor.get("class")),
                "synced_at": synced_at,
            }
        )
    collaborators = sponsor_module.get("collaborators")
    if isinstance(collaborators, list):
        for collaborator in collaborators:
            if not isinstance(collaborator, dict):
                continue
            rows["sponsors"].append(
                {
                    "nct_id": nct_id,
                    "study_title": title,
                    "sponsor_role": "collaborator",
                    "sponsor_name": _stringify(collaborator.get("name")),
                    "sponsor_class": _stringify(collaborator.get("class")),
                    "synced_at": synced_at,
                }
            )

    conditions = conditions_module.get("conditions")
    if isinstance(conditions, list):
        for condition in conditions:
            value = _stringify(condition)
            if value:
                rows["conditions"].append(
                    {
                        "nct_id": nct_id,
                        "study_title": title,
                        "condition": value,
                        "synced_at": synced_at,
                    }
                )

    interventions = arms.get("interventions")
    if isinstance(interventions, list):
        for index, intervention in enumerate(interventions):
            if not isinstance(intervention, dict):
                continue
            rows["interventions"].append(
                {
                    "nct_id": nct_id,
                    "study_title": title,
                    "intervention_index": index,
                    "intervention_type": _stringify(intervention.get("type")),
                    "intervention_name": _stringify(intervention.get("name")),
                    "description": _stringify(intervention.get("description")),
                    "arm_group_labels": _join(intervention.get("armGroupLabels")),
                    "other_names": _join(intervention.get("otherNames")),
                    "synced_at": synced_at,
                }
            )

    for outcome_type, key in (
        ("primary", "primaryOutcomes"),
        ("secondary", "secondaryOutcomes"),
        ("other", "otherOutcomes"),
    ):
        values = outcomes.get(key)
        if not isinstance(values, list):
            continue
        for index, outcome in enumerate(values):
            if not isinstance(outcome, dict):
                continue
            rows["outcomes"].append(
                {
                    "nct_id": nct_id,
                    "study_title": title,
                    "outcome_type": outcome_type,
                    "outcome_index": index,
                    "measure": _stringify(outcome.get("measure")),
                    "time_frame": _stringify(outcome.get("timeFrame")),
                    "description": _stringify(outcome.get("description")),
                    "synced_at": synced_at,
                }
            )

    locations = locations_module.get("locations")
    if isinstance(locations, list):
        for index, location in enumerate(locations):
            if not isinstance(location, dict):
                continue
            point = _dict_field(location, "geoPoint")
            rows["locations"].append(
                {
                    "nct_id": nct_id,
                    "study_title": title,
                    "location_index": index,
                    "facility": _stringify(location.get("facility")),
                    "status": _stringify(location.get("status")),
                    "city": _stringify(location.get("city")),
                    "state": _stringify(location.get("state")),
                    "zip": _stringify(location.get("zip")),
                    "country": _stringify(location.get("country")),
                    "latitude": point.get("lat"),
                    "longitude": point.get("lon"),
                    "contacts_json": _json_string(location.get("contacts")),
                    "synced_at": synced_at,
                }
            )
    return rows
