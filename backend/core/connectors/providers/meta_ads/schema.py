"""Declarative record types and validation rules for Meta Ads writebacks."""

from __future__ import annotations

import json
from typing import Any

from backend.core.connectors.providers.meta_ads.client import validate_meta_id
from backend.core.connectors.providers.rest_api import refuse
from backend.core.connectors.writers import WriteField, WriteRecordType

ALLOWED_STATUSES = {"ACTIVE", "PAUSED", "ARCHIVED"}
ALLOWED_OBJECTIVES = {
    "OUTCOME_AWARENESS",
    "OUTCOME_ENGAGEMENT",
    "OUTCOME_LEADS",
    "OUTCOME_SALES",
    "OUTCOME_TRAFFIC",
    "OUTCOME_APP_PROMOTION",
}

CAMPAIGN_CREATE_FIELDS = {
    "name",
    "objective",
    "status",
    "special_ad_categories",
    "daily_budget",
    "lifetime_budget",
    "bid_strategy",
}
CAMPAIGN_UPDATE_FIELDS = {
    "id",
    "updated_time",
    "name",
    "status",
    "daily_budget",
    "lifetime_budget",
    "bid_strategy",
}
AD_SET_CREATE_FIELDS = {
    "name",
    "campaign_id",
    "optimization_goal",
    "billing_event",
    "targeting",
    "status",
    "daily_budget",
    "lifetime_budget",
    "bid_amount",
    "bid_strategy",
    "start_time",
    "end_time",
    "promoted_object",
}
AD_SET_UPDATE_FIELDS = {
    "id",
    "updated_time",
    "name",
    "status",
    "daily_budget",
    "lifetime_budget",
    "bid_amount",
    "bid_strategy",
    "end_time",
    "targeting",
}
AD_CREATE_FIELDS = {"name", "adset_id", "creative_id", "status", "tracking_specs"}
AD_UPDATE_FIELDS = {"id", "updated_time", "name", "status", "creative_id"}
CREATIVE_CREATE_FIELDS = {"name", "object_story_id", "object_story_spec"}

META_ADS_RECORD_TYPES: tuple[WriteRecordType, ...] = (
    WriteRecordType(
        name="Campaign",
        label="Ad campaign",
        operations=("create", "update"),
        output_fields=("id", "status"),
        action_labels=(
            ("create", "Create ad campaign"),
            ("update", "Update campaign budget, name, or status"),
        ),
        fields=(
            WriteField("id", "Meta campaign ID.", required_for=("update",), operations=("update",)),
            WriteField("name", "Campaign name.", required_for=("create",)),
            WriteField(
                "objective",
                "Meta campaign objective (e.g. OUTCOME_SALES, OUTCOME_TRAFFIC).",
                required_for=("create",),
                operations=("create",),
            ),
            WriteField("status", "ACTIVE, PAUSED, or ARCHIVED (defaults to PAUSED on create)."),
            WriteField("daily_budget", "Daily budget in minor currency units (cents)."),
            WriteField("lifetime_budget", "Lifetime budget in minor currency units (cents)."),
            WriteField("bid_strategy", "Optional Meta bid strategy."),
            WriteField(
                "special_ad_categories",
                "Special ad categories list (defaults to empty).",
                kind="list",
                operations=("create",),
            ),
            WriteField(
                "updated_time",
                "Optional reviewed updated_time for optimistic concurrency check.",
                operations=("update",),
            ),
        ),
    ),
    WriteRecordType(
        name="AdSet",
        label="Ad set",
        operations=("create", "update"),
        output_fields=("id", "status"),
        action_labels=(
            ("create", "Create ad set"),
            ("update", "Update ad set budget, targeting, or status"),
        ),
        fields=(
            WriteField("id", "Meta ad set ID.", required_for=("update",), operations=("update",)),
            WriteField("name", "Ad set name.", required_for=("create",)),
            WriteField(
                "campaign_id",
                "Parent Meta campaign ID.",
                required_for=("create",),
                operations=("create",),
            ),
            WriteField(
                "optimization_goal",
                "Optimization goal (e.g. OFFSITE_CONVERSIONS, LINK_CLICKS).",
                required_for=("create",),
                operations=("create",),
            ),
            WriteField(
                "billing_event",
                "Billing event (e.g. IMPRESSIONS, LINK_CLICKS).",
                required_for=("create",),
                operations=("create",),
            ),
            WriteField(
                "targeting",
                "Targeting JSON object.",
                kind="mapping",
                required_for=("create",),
            ),
            WriteField("status", "ACTIVE, PAUSED, or ARCHIVED (defaults to PAUSED on create)."),
            WriteField("daily_budget", "Daily budget in minor currency units (cents)."),
            WriteField("lifetime_budget", "Lifetime budget in minor currency units (cents)."),
            WriteField("bid_amount", "Optional bid cap in minor currency units (cents)."),
            WriteField("end_time", "Optional ISO-8601 end timestamp."),
            WriteField(
                "updated_time",
                "Optional reviewed updated_time for optimistic concurrency check.",
                operations=("update",),
            ),
        ),
    ),
    WriteRecordType(
        name="Ad",
        label="Ad",
        operations=("create", "update"),
        output_fields=("id", "status"),
        action_labels=(
            ("create", "Create ad"),
            ("update", "Pause, activate, or edit ad"),
        ),
        fields=(
            WriteField("id", "Meta ad ID.", required_for=("update",), operations=("update",)),
            WriteField("name", "Ad name.", required_for=("create",)),
            WriteField(
                "adset_id",
                "Parent Meta ad set ID.",
                required_for=("create",),
                operations=("create",),
            ),
            WriteField("creative_id", "Meta ad creative ID.", required_for=("create",)),
            WriteField("status", "ACTIVE, PAUSED, or ARCHIVED (defaults to PAUSED on create)."),
            WriteField(
                "updated_time",
                "Optional reviewed updated_time for optimistic concurrency check.",
                operations=("update",),
            ),
        ),
    ),
    WriteRecordType(
        name="AdCreative",
        label="Ad creative",
        operations=("create",),
        output_fields=("id",),
        action_labels=(("create", "Create ad creative"),),
        fields=(
            WriteField("name", "Creative name.", required_for=("create",)),
            WriteField(
                "object_story_id",
                "Existing Page/Instagram post ID (<page_id>_<post_id>) to promote.",
                operations=("create",),
            ),
            WriteField(
                "object_story_spec",
                "Custom Meta object_story_spec JSON object.",
                kind="mapping",
                operations=("create",),
            ),
        ),
    ),
)


def nonempty_text(record: dict[str, Any], field: str, *, required: bool = False) -> str | None:
    value = record.get(field)
    if value is None:
        if required:
            raise refuse(f"{field} is required.")
        return None
    if not isinstance(value, str) or not value.strip():
        raise refuse(f"{field} must be non-empty text.")
    return value.strip()


def meta_id(value: Any, field: str) -> str:
    try:
        return validate_meta_id(value, field)
    except ValueError as exc:
        raise refuse(str(exc)) from exc


def budget(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise refuse(f"{field} must be a positive whole number in minor currency units (cents).")
    text = str(value).strip()
    if not text.isdigit() or int(text) < 1:
        raise refuse(f"{field} must be a positive whole number in minor currency units (cents).")
    return int(text)


def status_value(value: Any, *, default: str | None = None) -> str | None:
    if value is None:
        return default
    if not isinstance(value, str) or value.upper() not in ALLOWED_STATUSES:
        raise refuse(f"status must be one of {', '.join(sorted(ALLOWED_STATUSES))}.")
    return value.upper()


def parse_json_or_obj(value: Any, field: str, expected_type: type) -> Any:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise refuse(f"{field} must be valid JSON.") from exc
    if not isinstance(value, expected_type):
        kind = "object" if expected_type is dict else "list"
        raise refuse(f"{field} must be a JSON {kind}.")
    return value


def _check_allowed(record: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(record) - allowed)
    if unknown:
        raise refuse(
            f"{label} accepts only {', '.join(sorted(allowed))}; remove {', '.join(unknown)}."
        )


def validate_meta_record(record_type: str, operation: str, record: dict[str, Any]) -> None:
    if record_type == "Campaign":
        _validate_campaign(operation, record)
    elif record_type == "AdSet":
        _validate_ad_set(operation, record)
    elif record_type == "Ad":
        _validate_ad(operation, record)
    elif record_type == "AdCreative":
        _validate_creative(record)
    else:
        raise refuse(f"Meta Ads does not support record type {record_type}.")


def _validate_campaign(operation: str, record: dict[str, Any]) -> None:
    allowed = CAMPAIGN_CREATE_FIELDS if operation == "create" else CAMPAIGN_UPDATE_FIELDS
    _check_allowed(record, allowed, f"Campaign {operation}")
    if operation == "create":
        nonempty_text(record, "name", required=True)
        objective = nonempty_text(record, "objective", required=True)
        if objective not in ALLOWED_OBJECTIVES:
            raise refuse(f"objective must be one of {', '.join(sorted(ALLOWED_OBJECTIVES))}.")
        status_value(record.get("status"), default="PAUSED")
        if record.get("special_ad_categories") is not None:
            parse_json_or_obj(record["special_ad_categories"], "special_ad_categories", list)
    else:
        meta_id(record.get("id"), "id")
        if not ({k for k in record if k not in {"id", "updated_time"}}):
            raise refuse("Campaign update requires at least one field to change.")
        if "name" in record:
            nonempty_text(record, "name", required=True)
        if "status" in record:
            status_value(record["status"])
    for field in ("daily_budget", "lifetime_budget"):
        if record.get(field) is not None:
            budget(record[field], field)


def _validate_ad_set(operation: str, record: dict[str, Any]) -> None:
    allowed = AD_SET_CREATE_FIELDS if operation == "create" else AD_SET_UPDATE_FIELDS
    _check_allowed(record, allowed, f"AdSet {operation}")
    if operation == "create":
        nonempty_text(record, "name", required=True)
        meta_id(record.get("campaign_id"), "campaign_id")
        nonempty_text(record, "optimization_goal", required=True)
        nonempty_text(record, "billing_event", required=True)
        parse_json_or_obj(record.get("targeting"), "targeting", dict)
        status_value(record.get("status"), default="PAUSED")
        if record.get("promoted_object") is not None:
            parse_json_or_obj(record["promoted_object"], "promoted_object", dict)
    else:
        meta_id(record.get("id"), "id")
        if not ({k for k in record if k not in {"id", "updated_time"}}):
            raise refuse("AdSet update requires at least one field to change.")
        if "name" in record:
            nonempty_text(record, "name", required=True)
        if "status" in record:
            status_value(record["status"])
        if "targeting" in record:
            parse_json_or_obj(record["targeting"], "targeting", dict)
    for field in ("daily_budget", "lifetime_budget", "bid_amount"):
        if record.get(field) is not None:
            budget(record[field], field)


def _validate_ad(operation: str, record: dict[str, Any]) -> None:
    allowed = AD_CREATE_FIELDS if operation == "create" else AD_UPDATE_FIELDS
    _check_allowed(record, allowed, f"Ad {operation}")
    if operation == "create":
        nonempty_text(record, "name", required=True)
        meta_id(record.get("adset_id"), "adset_id")
        meta_id(record.get("creative_id"), "creative_id")
        status_value(record.get("status"), default="PAUSED")
        if record.get("tracking_specs") is not None:
            parse_json_or_obj(record["tracking_specs"], "tracking_specs", list)
    else:
        meta_id(record.get("id"), "id")
        if not ({k for k in record if k not in {"id", "updated_time"}}):
            raise refuse("Ad update requires at least one field to change.")
        if "name" in record:
            nonempty_text(record, "name", required=True)
        if "status" in record:
            status_value(record["status"])
        if "creative_id" in record:
            meta_id(record["creative_id"], "creative_id")


def _validate_creative(record: dict[str, Any]) -> None:
    _check_allowed(record, CREATIVE_CREATE_FIELDS, "AdCreative create")
    nonempty_text(record, "name", required=True)
    has_story_id = record.get("object_story_id") is not None
    has_story_spec = record.get("object_story_spec") is not None
    if not has_story_id and not has_story_spec:
        raise refuse("AdCreative create requires object_story_id or object_story_spec.")
    if has_story_id:
        nonempty_text(record, "object_story_id", required=True)
    if has_story_spec:
        parse_json_or_obj(record["object_story_spec"], "object_story_spec", dict)
